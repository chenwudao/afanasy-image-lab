"""Demonstrate a ImageNexus job using two logged-in CLI profiles."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import uuid


def main():
    parser = argparse.ArgumentParser(description="普通用户提交，管理员观察，普通用户复算和下载")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--user", default="alice", help="已登录的普通用户 profile")
    parser.add_argument("--admin", default="admin", help="已登录的管理员 profile")
    parser.add_argument("--image", type=Path, default=Path(__file__).resolve().parents[1]/"dataset/kodim23.png")
    parser.add_argument("--output-dir", type=Path, default=Path.cwd())
    parser.add_argument("--request-id", default=uuid.uuid4().hex)
    args = parser.parse_args()

    def cli(profile, *command):
        print(f"[{profile}]", *command, flush=True)
        result = subprocess.run([sys.executable, Path(__file__).with_name("image_cli.py"),
                                 "--port", str(args.port), "--profile", profile, *command],
                                stdout=subprocess.PIPE, text=True)
        if result.returncode:
            raise SystemExit(result.returncode)
        value = json.loads(result.stdout)
        print(json.dumps(value, ensure_ascii=False), flush=True)
        return value

    for profile, role in ((args.user, "user"), (args.admin, "admin")):
        if cli(profile, "me")["role"] != role:
            raise SystemExit(f"{profile} 需要 {role} 权限")
    cli(args.admin, "scheduler")
    cli(args.admin, "workers")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    job = cli(args.user, "submit", args.image, "--operation", "gaussian", "--request-id", args.request_id)
    key = job["key"]
    cli(args.admin, "detail", key)
    cli(args.user, "wait", key, "--timeout", "120")
    if not cli(args.user, "verify", key)["verified"]:
        raise SystemExit("像素校验未通过")
    cli(args.user, "download", key, args.output_dir / (key + ".png"))


if __name__ == "__main__":
    main()
