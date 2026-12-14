"""Paired real HTTP CPU/CUDA comparison on Linux with cgroup v2 and NVIDIA SMI."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import cv2
from photo_set import photo
import numpy as np
import requests

from image_acceptance import serial_reference
from tile_layout import adaptive_side, tile_count

SOURCE = Path(__file__).resolve().parents[1]


def cpu_seconds(group):
    fields = dict(line.split() for line in (group / "cpu.stat").read_text().splitlines())
    return int(fields["usage_usec"]) / 1e6


@contextmanager
def gpu_monitor(backend):
    smi = shutil.which("nvidia-smi") or "/usr/lib/wsl/lib/nvidia-smi"
    if not Path(smi).is_file():
        if backend == "cuda":
            raise RuntimeError("nvidia-smi is required to measure CUDA device memory")
        yield []
        return
    command = [smi, "-i", "0", "--query-gpu=memory.used", "--format=csv,noheader,nounits", "-lms", "100"]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as proc:
        try:
            values = [int(proc.stdout.readline())]

            def collect():
                for line in proc.stdout:
                    if line.strip().isdigit():
                        values.append(int(line))

            thread = threading.Thread(target=collect)
            thread.start()
            try:
                yield values
            finally:
                proc.terminate()
                thread.join()
        finally:
            proc.terminate()


@contextmanager
def benchmark_cluster(args, backend, low, *, memory_limit=None, storage_metrics=False, launcher_args=(), restart=False, profile=False, image_blocks=None):
    unit = "image-filter-" + secrets.token_hex(5)
    url = f"http://127.0.0.1:{args.port}/api/"
    live_root=getattr(args,"live_root",None)
    with tempfile.TemporaryDirectory(dir=live_root) as folder, requests.Session() as session:
        root = Path(folder)
        if hasattr(args, "test_settings"):
            (root / "resources.json").write_text(json.dumps(args.test_settings))
        if image_blocks:
            from image_store import fs
            fs("init",image_blocks,root=root)
        session.trust_env = False
        settings = dict(
            IMAGE_LAB_ROOT=folder,
            IMAGE_LAB_BACKEND=backend,
            IMAGE_LAB_TILE_SIDE=str(args.side),
            IMAGE_LAB_DEMO_DELAY_MS="0",
            IMAGE_LAB_STORAGE_METRICS="1" if storage_metrics else "0",
            IMAGE_LAB_CACHE_BLOCKS="64",
            IMAGE_LAB_SCHEDULER="priority",
            PYTHONDONTWRITEBYTECODE="1",
            PATH=os.environ["PATH"],
        )
        # A transient user service does not inherit the launcher's Python installation.
        for name in ("PYTHONUSERBASE", "LD_LIBRARY_PATH"):
            if os.environ.get(name):
                settings[name] = os.environ[name]
        if live_root:
            settings["IMAGE_LAB_PRESET_ROOT"]=str(live_root)
        if getattr(args,"checkpoint",None):
            settings.update(IMAGE_LAB_TEST_CRASH_POINT=args.checkpoint,
                            IMAGE_LAB_TEST_CRASH_MARKER=str(root/"crash-point"))
        if profile:
            settings["TILEFLOW_PROFILE"] = "1"
            settings["TILEFLOW_STUDY"] = os.getenv("TILEFLOW_STUDY","full")
            if "--legacy-heartbeat" in launcher_args:
                settings["TILEFLOW_REFERENCE_PNG"] = "1"
        if getattr(args,"unit_memory",None):
            settings["TILEFLOW_UNIT_MEMORY_MIB"]=str(args.unit_memory)
        if getattr(args,"active_jobs",None):
            settings["IMAGE_LAB_MAX_ACTIVE"]=str(args.active_jobs)
        cap = memory_limit or ("384M" if low else None)
        limits = ["-p", f"MemoryMax={cap}", "-p", "MemorySwapMax=0"] if cap else []
        if restart:
            limits.extend(["-p","Restart=on-failure","-p","RestartSec=1s","-p","OOMPolicy=continue"])
        cpus = sorted(os.sched_getaffinity(0))
        requested=getattr(args,"cores",1 if low else 2)
        if requested<1 or requested>len(cpus):
            raise ValueError("requested CPUs outside current affinity")
        selected = getattr(args, "test_cpus", cpus[:requested])
        if len(selected) != requested or not set(selected).issubset(cpus):
            raise ValueError("invalid CPU binding")
        mask = ",".join(map(str, selected))
        if hasattr(args, "test_timeout"):
            limits += ["-p", f"RuntimeMaxSec={args.test_timeout + 30}", "-p", "TimeoutStopSec=10"]
        subprocess.run(
            [
                "systemd-run",
                "--user",
                "--quiet",
                "--collect",
                "--unit",
                unit,
                *limits,
                *[f"--setenv={k}={v}" for k, v in settings.items()],
                "/usr/bin/taskset",
                "-c",
                mask,
                sys.executable,
                str(SOURCE / "course/console_cluster.py"),
                "--port",
                str(args.port),
                "--native-port",
                str(args.native_port),
                "--workers",
                str(args.workers),
                "--image-mib",
                "128",
                *launcher_args,
            ],
            check=True,
        )
        try:
            cg = Path(
                "/sys/fs/cgroup"
                + subprocess.check_output(
                    ["systemctl", "--user", "show", unit, "-p", "ControlGroup", "--value"], text=True
                ).strip()
            )
            guard = getattr(args, "test_guard", lambda: None)
            for _ in range(150):
                guard()
                if (root / "setup-code").exists():
                    try:
                        if session.get(url + "setup", timeout=1).json()["pending"]:
                            break
                    except requests.RequestException:
                        pass
                time.sleep(0.1)
            else:
                raise RuntimeError(f"isolated service {unit} did not become ready on {args.port}")
            guard()
            pw = secrets.token_urlsafe(20)
            session.headers["X-Image-Lab"] = "1"
            session.post(
                url + "setup",
                json=dict(code=(root / "setup-code").read_text().strip(), manager=pw, user=pw), timeout=10,
            ).raise_for_status()
            session.post(url + "login", json=dict(name="manager", password=pw), timeout=10).raise_for_status()
            for _ in range(60):
                guard()
                expected=args.workers
                if expected=="auto":
                    expected=session.get(url+"memory",timeout=5).json().get("hardware",{}).get("configured_workers")
                if expected and len(session.get(url + "workers",timeout=5).json()) == expected:
                    break
                time.sleep(0.2)
            else:
                raise RuntimeError("configured workers did not register")

            yield root, session, cg, mask, url, unit
        finally:
            subprocess.run(["systemctl", "--user", "stop", unit], check=False)
            if live_root:
                # A live baseline has a separate temporary image per worker count.
                # Retire only its transient viewer indexes, keeping the raw report.
                for entry in (live_root/"jobs").glob("*.json"):
                    if json.loads(entry.read_bytes()).get("root")==root.name:
                        entry.unlink(missing_ok=True)


def trial(args, op, backend, width, height, batch, low):
    images = [
        photo(i, width, height) for i in range(batch)
    ]
    uploads = [cv2.imencode(".png", image)[1].tobytes() for image in images]
    expected = [serial_reference(image, op) for image in images]
    with benchmark_cluster(args, backend, low) as (root, session, cg, mask, url, unit):
        try:

            def upload(i):
                response = requests.post(
                    url + "jobs",
                    cookies=session.cookies.get_dict(),
                    headers={"X-Image-Lab": "1"},
                    files={"image": ("sample.png", uploads[i])},
                    data={"operation": op},
                    timeout=60,
                )
                response.raise_for_status()
                return response.json()["key"]

            with gpu_monitor(backend) as vram:
                cpu0 = cpu_seconds(cg)
                start = time.monotonic()
                with ThreadPoolExecutor(batch) as pool:
                    keys = list(pool.map(upload, range(batch)))
                deadline = start + 180
                while time.monotonic() < deadline:
                    response = session.get(url + "jobs", timeout=10)
                    response.raise_for_status()
                    jobs = response.json()
                    if any("ERR" in j["state"].split() for j in jobs):
                        raise RuntimeError(f"worker failure: {jobs}")
                    if len(jobs) == batch and all("DON" in j["state"].split() for j in jobs):
                        break
                    time.sleep(0.15)
                else:
                    raise RuntimeError("batch timeout")
                pngs = []
                for key in keys:
                    response = session.get(url + "jobs/" + key + "/download", timeout=30)
                    response.raise_for_status()
                    pngs.append(response.content)
                elapsed = time.monotonic() - start
                cpu = cpu_seconds(cg) - cpu0
            for png, target in zip(pngs, expected):
                result = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
                np.testing.assert_array_equal(result, target)
            states = [
                line.split("\t")[3]
                for key in keys
                for line in (root / key / "events.tsv").read_text().splitlines()
            ]
            tiles = tile_count(width, height, adaptive_side(width, height, args.side)) * batch
            assert states.count("committed") == tiles
            assert states.count("cuda-computed") == (tiles if backend == "cuda" else 0)
            return dict(
                op=op,
                backend=backend,
                width=width,
                height=height,
                batch=batch,
                side=args.side,
                cpu_affinity=mask,
                low=low,
                tiles=tiles,
                wall_s=elapsed,
                cpu_s=cpu,
                cpu_cores=cpu / elapsed,
                ram_peak_mib=int((cg / "memory.peak").read_text()) / 2**20,
                vram_idle_mib=vram[0] if vram else None,
                vram_peak_mib=max(vram, default=None),
                vram_samples=len(vram),
                pixel_differences=0,
            )
        except (RuntimeError, requests.RequestException) as exc:
            diagnostics = {}
            if (cg / "memory.events").is_file():
                diagnostics["memory_events"] = (cg / "memory.events").read_text().splitlines()
                diagnostics["ram_peak_mib"] = int((cg / "memory.peak").read_text()) / 2**20
            oom = subprocess.run(
                [
                    "journalctl",
                    "--user",
                    "-u",
                    unit,
                    "-g",
                    "OOM killer|oom-kill",
                    "--no-pager",
                    "-o",
                    "cat",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            return dict(
                op=op,
                backend=backend,
                width=width,
                height=height,
                batch=batch,
                side=args.side,
                low=low,
                service_unit=unit,
                oom_observed="oom-kill" in oom.stdout or "OOM killer" in oom.stdout,
                error=str(exc),
                **diagnostics,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--side", type=int, default=512)
    parser.add_argument(
        "--large-single", action="store_true", help="test a 2048x2048 image without a RAM cap"
    )
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--low-only", action="store_true")
    parser.add_argument("--operation", choices=["gaussian", "sobel", "both"], default="both")
    parser.add_argument("--backend", choices=["cpu", "cuda", "both"], default="both")
    parser.add_argument("--resume", action="store_true", help="skip completed cases in the output file")
    parser.add_argument("--port", type=int, default=18417)
    parser.add_argument("--native-port", type=int, default=51417)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("workers must be positive")
    if args.low_only and args.large_single:
        parser.error("choose one workload selector")
    if not 1 <= args.side <= 1024 or args.rounds < 1:
        parser.error("side must be 1..1024 and rounds must be positive")
    rows = json.loads(args.output.read_text()) if args.resume and args.output.exists() else []
    cases = (
        [(2048, 2048, 1, False)]
        if args.large_single
        else [
            (129, 97, 1, False),
            (1025, 769, 1, False),
            (129, 97, 4, False),
            (1025, 769, 4, False),
            (1025, 769, 4, True),
        ]
    )
    if args.low_only:
        cases = [(1025, 769, 4, True)]
    for run in range(args.rounds):
        for w, h, n, low in cases:
            operations = ("gaussian", "sobel") if args.operation == "both" else (args.operation,)
            for op in operations:
                for backend in ("cuda", "cpu") if run % 2 else ("cpu", "cuda"):
                    if args.backend != "both" and backend != args.backend:
                        continue
                    fields = dict(
                        op=op,
                        backend=backend,
                        width=w,
                        height=h,
                        batch=n,
                        low=low,
                        side=args.side,
                        round=run + 1,
                    )
                    if any(
                        row.get("workers", 4) == args.workers
                        and all(row.get(k) == v for k, v in fields.items())
                        for row in rows
                    ):
                        continue
                    try:
                        row = trial(args, op, backend, w, h, n, low)
                    except (
                        RuntimeError,
                        requests.RequestException,
                        subprocess.CalledProcessError,
                    ) as exc:
                        row = dict(fields, error=str(exc))

                    row["workers"] = args.workers
                    row["round"] = run + 1
                    rows.append(row)
                    with tempfile.NamedTemporaryFile(
                        mode="w", dir=args.output.parent, delete=False
                    ) as tmp:
                        json.dump(rows, tmp, indent=2)
                    os.replace(tmp.name, args.output)
                    print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
