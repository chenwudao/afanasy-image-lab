"""Local gateway to native admission and access control; send secrets only over stdin."""
import json
import subprocess


class AccessError(Exception):
    def __init__(self, status):
        super().__init__(status)
        self.status = status


def native_request(action, token, *, payload=b"", **parameters):
    header = json.dumps(dict(parameters, token=token)).encode("ascii") + b"\n"
    result = subprocess.run(["af-image-fs", "web", action], input=header + payload,
                            stdout=subprocess.PIPE)
    errors = {40: 400, 41: 401, 43: 403, 44: 404, 45: 413, 46: 409}
    if result.returncode in errors:
        raise AccessError(errors[result.returncode])
    result.check_returncode()
    return result.stdout
