"""Fill only an isolated test image and retry the same HTTP upload after cleanup."""

import json
import re
import sqlite3

import cv2
from photo_set import photo
import numpy as np

from filter_benchmark import benchmark_cluster
from image_store import fs
from integration import until
from memory_acceptance import ports


def check():
    args = ports()
    with benchmark_cluster(args, "cpu", False, image_blocks=4096, launcher_args=["--route", "auto"]) as (
        root,
        admin,
        _,
        _,
        url,
        _,
    ):
        assert not fs("list", "/", root=root)
        free = int(fs("free", root=root))
        fs("put", "/filler", data=bytes((free - 1) * 4092), root=root)
        image = photo(8, 113, 97)
        encoded = cv2.imencode(".png", image)[1].tobytes()

        def submit(payload):
            return admin.post(
                url + "jobs",
                files={"image": ("sample.png", payload)},
                headers={"Idempotency-Key": "same-upload"},
                data={"operation": "invert"},
                timeout=15,
            )

        assert submit(b"not-an-image").status_code == 400
        answer = submit(encoded)
        assert answer.status_code == 507 and answer.json()["error"] == "capacity_requested", answer.text
        assert fs("list", "/", root=root).splitlines() == [b"filler"]
        assert not any(re.fullmatch("[a-f0-9]{32}", p.name) for p in root.iterdir())
        with sqlite3.connect(root / "web.sqlite") as db:
            for table in ("submissions", "job_routes", "upload_budget"):
                assert db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == 0
        fs("rm", "/filler", root=root)
        assert int(fs("free", root=root)) == free
        retry = submit(encoded)
        assert retry.status_code == 201, retry.text
        endpoint = url + "jobs/" + retry.json()["key"]
        until(
            "download after freeing space", lambda: admin.get(endpoint, timeout=5).json()["complete"], 30
        )
        result = admin.get(endpoint + "/download", timeout=10)
        np.testing.assert_array_equal(
            cv2.imdecode(np.frombuffer(result.content, np.uint8), 1), 255 - image
        )
        assert len(fs("list", "/", root=root).splitlines()) == 1
        fs("verify", root=root)
        return dict(invalid=400, full=507, orphan_dirs=0, stale_records=0, retry=201, pixel_errors=0)


if __name__ == "__main__":
    print(json.dumps(check()))
