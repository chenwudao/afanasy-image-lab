"""Image Lab authenticated HTTP client."""
import argparse
import getpass
import uuid
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

import requests


COOKIE = "image_lab_session"


def job_key(value):
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise argparse.ArgumentTypeError("请输入提交时返回的 32 位作业键")
    return value


def arguments():
    parser = argparse.ArgumentParser(description="Image Lab 用户终端")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--profile", default="default", type=profile_name,
                        help="为不同账号选择独立的本机会话")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("login").add_argument("name")
    for name in ("logout", "me", "history", "workers"):
        commands.add_parser(name)
    commands.add_parser("queue").add_argument("--offset", type=int, default=0)
    submit = commands.add_parser("submit")
    submit.add_argument("image", type=Path)
    submit.add_argument("--request-id", help="重试时使用上次提交的请求号")
    submit.add_argument("--operation", choices=("gray", "invert", "gaussian", "sobel", "median"), default="gray")
    submit.add_argument("--priority", choices=("normal", "high"), default="normal")
    watch = commands.add_parser("watch")
    watch.add_argument("key", type=job_key)
    watch.add_argument("--once", action="store_true")
    download = commands.add_parser("download")
    download.add_argument("key", type=job_key)
    download.add_argument("output", type=Path)
    stop = commands.add_parser("terminate", help="终止一次计算尝试，可触发自动重派")
    stop.add_argument("key", type=job_key)
    for name in ("tile", "attempt", "pid"):
        stop.add_argument(name, type=int)
    return parser.parse_args()


def profile_name(value):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", value):
        raise argparse.ArgumentTypeError("profile 仅支持字母、数字、下划线和连字符")
    return value


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temporary = Path(tmp.name)
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def show(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


def run(args):
    if not 1 <= args.port <= 65535:
        raise ValueError("端口范围为 1–65535")
    base = f"http://127.0.0.1:{args.port}"
    folder = Path.home() / ".image-lab"
    folder.mkdir(mode=0o700, exist_ok=True)
    token_file = folder / f"{args.port}-{args.profile}.session"
    with requests.Session() as http:
        http.trust_env = False
        if args.command != "login" and token_file.exists():
            http.cookies.set(COOKIE, token_file.read_text(encoding="ascii"), domain="127.0.0.1", path="/")

        def api(path, method="GET", **kwargs):
            response = http.request(method, base + "/api/" + path, timeout=60,
                                    headers={"X-Image-Lab": "1", "Origin": base},
                                    allow_redirects=False, **kwargs)
            if not 200 <= response.status_code < 300:
                hints = {400:"参数或图片无效", 401:"请重新登录或检查密码", 403:"权限不足",
                         404:"作业不可见或不存在", 409:"尝试已结束或成品尚未就绪",
                         413:"文件过大", 429:"急件额度已用完，可改为普通或稍后重试"}
                raise ValueError(f"HTTP {response.status_code} {hints.get(response.status_code, '请求失败')}")
            return response

        command = args.command
        if command == "login":
            response = api("login", "POST", json={"name": args.name, "password": getpass.getpass("密码: ")})
            save(token_file, response.cookies[COOKIE].encode("ascii"))
            show(response.json())
        elif command == "logout":
            api("logout", "POST")
            token_file.unlink(missing_ok=True)
            show({"logged_out": True})
        elif command == "submit":
            request_id = args.request_id or uuid.uuid4().hex
            with args.image.open("rb") as image:
                print(f"重试时使用 --request-id {request_id}", file=sys.stderr)
                show(api("jobs", "POST", files={"image": (args.image.name, image)},
                         data={"operation": args.operation, "priority": args.priority,
                               "request_id": request_id}).json())
        elif command == "download":
            data = api(f"jobs/{args.key}/download").content
            save(args.output, data)
            show({"file": str(args.output), "bytes": len(data)})
        elif command == "terminate":
            show(api(f"jobs/{args.key}/terminate", "POST", json={
                "tile": args.tile, "attempt": args.attempt, "pid": args.pid}).json())
        elif command == "watch":
            cursor = 0
            path = f"jobs/{args.key}"
            while True:
                job = api(path).json()
                delta = api(path + "/events", params={"cursor": cursor}).json()
                cursor = delta["cursor"]
                for event in delta["events"]:
                    show(event)
                show({"committed": len(job["committed"]), "complete": job["complete"]})
                if job["complete"] or args.once:
                    break
                current = next((j for j in api("jobs").json() if j["key"] == args.key), None)
                if current is None or "ERR" in current.get("state", "").split():
                    raise ValueError("作业已移除或执行失败")
                time.sleep(1)
        elif command == "queue":
            show(api("queue", params={"offset": args.offset}).json())
        else:
            show(api("jobs" if command == "history" else command).json())


if __name__ == "__main__":
    try:
        run(arguments())
    except (ValueError, OSError, requests.RequestException) as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        sys.exit(130)
