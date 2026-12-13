"""Prove that an isolated test cgroup can lose a process without losing the service."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import secrets
import requests
import cv2
import numpy as np
from integration import until
from memory_acceptance import ports


def check(whole=False):
    args = ports()
    url = f"http://127.0.0.1:{args.port}/api/"
    unit = "tileflow-oom-test-" + secrets.token_hex(5)
    with tempfile.TemporaryDirectory() as path:
        root = Path(path)
        helper = root / "bounded.py"
        helper.write_text(
            """
from pathlib import Path
import time
root=Path(__file__).parent
while not (root/"go").exists(): time.sleep(.1)
# Refuse to run outside a verified, private 320 MiB test group.
group=Path("/sys/fs/cgroup")/Path("/proc/self/cgroup").read_text().strip().split("::")[-1].lstrip("/")
if not group.name.startswith("tileflow-oom-test-") or int((group/"memory.max").read_text())!=320*1024**2:
    raise SystemExit(2)
Path("/proc/self/oom_score_adj").write_text("1000")
blocks=[]
for _ in range(21):
    blocks.append(bytearray(16*1024**2))
"""
        )
        script = root / "run.sh"
        script.write_text(
            'if [ ! -e "$IMAGE_LAB_ROOT/go" ]; then python3 "$IMAGE_LAB_ROOT/bounded.py" & fi\nexec python3 -u "$@"\n'
        )
        unit_options = ["-p", "OOMPolicy=continue"]
        if whole:
            unit_options = [
                "-p",
                "OOMPolicy=kill",
                "-p",
                "Restart=on-failure",
                "-p",
                "RestartSec=1",
                "--setenv=TILEFLOW_GUARD_RESTART=1",
            ]
        subprocess.run(
            [
                "systemd-run",
                "--user",
                "--quiet",
                "--collect",
                "--unit",
                unit,
                "-p",
                "MemoryMax=320M",
                "-p",
                "MemorySwapMax=0",
                *unit_options,
                "--setenv=IMAGE_LAB_ROOT=" + path,
                "--setenv=PATH=" + os.environ["PATH"],
                "--setenv=PYTHONDONTWRITEBYTECODE=1",
                "bash",
                str(script),
                str(Path(__file__).with_name("console_cluster.py").resolve()),
                "--port",
                str(args.port),
                "--native-port",
                str(args.native_port),
                "--workers",
                "2",
            ],
            check=True,
        )
        try:
            s = requests.Session()
            s.trust_env = False
            s.headers["X-Image-Lab"] = "1"
            until("bootstrap", lambda: (root / "setup-code").is_file(), 20)
            pw = secrets.token_urlsafe(18)
            time.sleep(0.6)
            s.post(
                url + "setup",
                json=dict(code=(root / "setup-code").read_text().strip(), manager=pw, user=pw),
                timeout=4,
            ).raise_for_status()
            s.post(url + "login", json=dict(name="manager", password=pw), timeout=4).raise_for_status()

            def transform():
                im = np.random.default_rng(1).integers(0, 256, (40, 48, 3), np.uint8)
                response = s.post(
                    url + "jobs",
                    files={"image": ("oom.png", cv2.imencode(".png", im)[1].tobytes())},
                    data={"operation": "invert"},
                    timeout=8,
                )
                response.raise_for_status()
                endpoint = url + "jobs/" + response.json()["key"]
                until("result", lambda: s.get(endpoint, timeout=4).json()["complete"], 40)
                return endpoint + "/download", 255 - im

            first, img = transform()

            def launcher():
                return int(
                    subprocess.check_output(
                        ["systemctl", "--user", "show", unit, "-p", "MainPID", "--value"]
                    )
                )

            initial = launcher()
            assert initial > 1
            (root / "go").touch()
            until("OOM fallback", lambda: (root / "cpu-fallback").exists(), 25)

            def recovered():
                try:
                    data = s.get(url + "memory", timeout=3).json()
                    return data.get("active_limit") == 1 and data.get("degraded")
                except (ValueError, requests.RequestException):
                    return False

            until("one slot", recovered, 35)
            assert (launcher() != initial) == whole
            if whole:
                assert '"unclean_restart"' in (root / "service-events.jsonl").read_text()
            second, _ = transform()
            for endpoint in (first, second):
                r = s.get(endpoint, timeout=5)
                r.raise_for_status()
                np.testing.assert_array_equal(
                    cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR), img
                )
            print(
                json.dumps(
                    dict(
                        current_group_kills=s.get(url + "memory").json()["oom_kills"],
                        slots=1,
                        downloads_verified=2,
                        limit_mib=320,
                        launcher_restarted=whole,
                        victim="service cgroup" if whole else "test helper",
                    )
                )
            )
        finally:
            subprocess.run(["systemctl", "--user", "stop", unit], check=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--whole", action="store_true")
    check(parser.parse_args().whole)
