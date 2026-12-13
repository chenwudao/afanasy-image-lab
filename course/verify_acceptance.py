"""Check a correct-CRC but wrong pixel and access control on a disposable cluster."""

import json
import secrets
import cv2
import numpy as np
import requests
from filter_benchmark import benchmark_cluster
from integration import until
from image_store import fs
from memory_acceptance import ports
from submit import OPERATIONS


def exercise():
    args = ports()
    flags = ["--route", "auto", "--compute", "resident"]
    verified = []
    with benchmark_cluster(args, "cpu", False, launcher_args=flags) as (root, admin, _, _, url, _):

        def user():
            client = requests.Session()
            client.trust_env = False
            client.headers["X-Image-Lab"] = "1"
            login = dict(name=secrets.token_hex(6), password=secrets.token_hex(10))
            client.post(url + "register", json=dict(login, role="user"), timeout=8).raise_for_status()
            client.post(url + "login", json=login, timeout=8).raise_for_status()
            return client

        owner, other = user(), user()
        assert owner.post(url + "route-goal", json={"goal": "eco"}, timeout=5).status_code == 403
        assert admin.post(url + "route-goal", json={"goal": "other"}, timeout=5).status_code == 400
        for goal in ("eco", "performance", "balanced"):
            admin.post(url + "route-goal", json={"goal": goal}, timeout=5).raise_for_status()
            assert admin.get(url + "memory", timeout=5).json()["goal"] == goal
        for ext in ("png", "jpg"):
            for op in OPERATIONS:
                image = np.random.default_rng(123).integers(0, 256, (257, 385, 3), np.uint8)
                payload = cv2.imencode("." + ext, image)[1].tobytes()
                reply = owner.post(
                    url + "jobs",
                    files={"image": ("sample." + ext, payload)},
                    data={"operation": op},
                    timeout=12,
                )
                reply.raise_for_status()
                key = reply.json()["key"]
                path = url + "jobs/" + key
                until(op, lambda: owner.get(path, timeout=5).json()["complete"], 30)
                result = owner.post(path + "/verify", timeout=10)
                assert result.ok and result.json()["verified"], result.text
                verified.append(ext + "-" + op)
        assert other.post(path + "/verify", timeout=5).status_code == 404
        assert admin.post(path + "/verify", timeout=5).json()["verified"]
        # Store syntactically valid PNG data through the real filesystem (fresh CRC).
        pixels = cv2.imdecode(
            np.frombuffer(owner.get(path + "/download", timeout=10).content, np.uint8), 1
        )
        pixels[128, 128, 0] ^= 1
        fs("put", "/" + key + "/result.png", data=cv2.imencode(".png", pixels)[1].tobytes(), root=root)
        fs("verify", root=root)
        result = owner.post(path + "/verify", timeout=10).json()
        assert not result["verified"] and result["wrong_pixels"] == 1, result
        return dict(valid=verified, other_user=404, tampered=result, valid_crc=True, goal_access=403)


if __name__ == "__main__":
    print(json.dumps(exercise(), indent=2))
