"""Local gateway to native admission and access control; send secrets only over stdin."""
import json
import subprocess


class AccessError(Exception):
    def __init__(self, status):
        super().__init__(status)
        self.status = status


def native_request(action, token, *, payload=b"", **parameters):
    header = json.dumps(dict(parameters, token=token)).encode("ascii") + b"\n"
    command = ["af-image-fs", "web", action]
    if isinstance(payload,tuple):
        # Admission consumes its entire request before replying with a small JSON record.
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            try:
                with proc.stdin:
                    for segment in (header, *payload):
                        proc.stdin.write(segment)
            except BrokenPipeError:
                pass  # Native validation may reject the header before reading RGB.
            data = proc.stdout.read()
            result = subprocess.CompletedProcess(command, proc.wait(), data)
    else:
        result = subprocess.run(command, input=header + payload, stdout=subprocess.PIPE)
    errors = {40: 400, 41: 401, 43: 403, 44: 404, 45: 413, 46: 409, 47: 507}
    if result.returncode in errors:
        raise AccessError(errors[result.returncode])
    result.check_returncode()
    return result.stdout
