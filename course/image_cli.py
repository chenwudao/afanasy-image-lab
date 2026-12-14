"""TileFlow authenticated HTTP client."""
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
from cluster_driver import POLICIES


COOKIE = "image_lab_session"


def job_key(value):
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise argparse.ArgumentTypeError("请输入提交时返回的 32 位作业键")
    return value


def arguments():
    parser = argparse.ArgumentParser(description="TileFlow 用户终端")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--profile", default="default", type=profile_name,
                        help="为不同账号选择独立的本机会话")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("login").add_argument("name")
    commands.add_parser("password",help="修改密码并退出所有会话")
    commands.add_parser("recovery-code",help="生成一次性恢复码")
    commands.add_parser("reset-password",help="使用一次性恢复码重置密码").add_argument("name")
    commands.add_parser("close-account",help="注销当前账号")
    for name in ("logout", "me", "history", "workers", "memory","storage","urgent"):
        commands.add_parser(name)
    request_quota=commands.add_parser("request-urgent",help="申请提高本账号的在途急件总上限")
    request_quota.add_argument("requested", type=int)
    request_quota.add_argument("--reason",default="")
    manage=commands.add_parser("manage-urgent",help="管理员查看额度、设置上限或审批")
    manage.add_argument("action",choices=("list","default","set","inherit","approve","reject","share"),nargs="?",default="list")
    manage.add_argument("--percent",help="1 到 99 或 auto")
    manage.add_argument("--owner")
    manage.add_argument("--limit",type=int)
    manage.add_argument("--id",type=int)
    settings=commands.add_parser("settings")
    settings.add_argument("--system",action="store_true",help="管理员服务设置")
    settings.add_argument("--apply",type=Path,help="个人仅可修改 display_name。管理员用 --system 应用服务器配置")
    commands.add_parser("queue").add_argument("--offset", type=int, default=0)
    commands.add_parser("scheduler").add_argument("policy", choices=POLICIES, nargs="?")
    commands.add_parser("slots").add_argument("count",type=lambda s: s if s=="auto" else int(s))
    submit = commands.add_parser("submit")
    submit.add_argument("image", type=Path)
    submit.add_argument("--request-id", help="重试时使用上次提交的请求号")
    submit.add_argument("--operation", choices=("gray", "invert", "gaussian", "sobel", "median"), default="gray")
    submit.add_argument("--priority", choices=("normal", "high"), default="normal")
    for action in ("pause", "resume", "cancel", "delete"):
        commands.add_parser(action).add_argument("key", type=job_key)
    watch = commands.add_parser("watch")
    watch.add_argument("key", type=job_key)
    watch.add_argument("--once", action="store_true")
    watch.add_argument("--preview", action="store_true",help="显示已提交块的真彩色预览，需要 Pillow")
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


def draw_preview(api, path, job, previews):
    from io import BytesIO
    try:
        from PIL import Image
    except ImportError:
        raise ValueError("请安装 Pillow 后使用 --preview") from None
    w,h,side = job["width"],job["height"],job["side"]
    cols = (w+side-1)//side
    scale = min(72/w, 40/h, 1)
    canvas = Image.new("RGB",(max(1,round(w*scale)),max(1,round(h*scale))))
    for tile in job["committed"]:
        if job.get("grid_x"):
            from hardware_plan import bounds
            x,y,_,_=bounds(w,h,job["grid_x"],job["grid_y"],tile)
        else:
            x, y = tile%cols*side, tile//cols*side
        if tile not in previews:
            with Image.open(BytesIO(api(f"{path}/tiles/{tile}").content)) as image:
                previews[tile] = image.convert("RGB").resize((max(1,round(image.width*scale)),max(1,round(image.height*scale))))
        canvas.paste(previews[tile],(round(x*scale),round(y*scale)))
    for y in range(0,canvas.height,2):
        line=[]
        for x in range(canvas.width):
            top = ";".join(map(str,canvas.getpixel((x,y))))
            bottom = ";".join(map(str,canvas.getpixel((x,min(y+1,canvas.height-1)))))
            line.append(f"\033[38;2;{top};48;2;{bottom}m▀")
        print("".join(line)+"\033[0m")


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
                if response.status_code in (413,429):
                    try:
                        problem = response.json().get("error")
                    except ValueError:
                        problem = None
                    reasons = {"memory_budget":"超出内存预算，请稍后重试或缩小图片",
                               "urgent_limit":"在途急件已满，可用 request-urgent 申请提额或等急件结束",
                               "owner_queue_full":"本账号在途作业已达上限",
                               "class_reserved":"空位暂为另一类作业保留，请稍后重试",
                               "queue_full":"队列已满，请稍后重试", "upload_quota":"原图存储额度不足"}
                    if problem in reasons:
                        raise ValueError(f"HTTP {response.status_code} {reasons[problem]}")
                raise ValueError(f"HTTP {response.status_code} {hints.get(response.status_code, '请求失败')}")
            return response

        command = args.command
        if command == "login":
            response = api("login", "POST", json={"name": args.name, "password": getpass.getpass("密码: ")})
            save(token_file, response.cookies[COOKIE].encode("ascii"))
            show(response.json())
        elif command in ("password","reset-password","close-account","recovery-code"):
            path={"password":"settings/password","reset-password":"reset-password",
                  "close-account":"settings/close","recovery-code":"settings/recovery"}[command]
            data=({"name":args.name,"code":getpass.getpass("恢复码 ")} if command=="reset-password"
                  else {"current_password":getpass.getpass("当前密码 ")})
            if command in ("password","reset-password"):
                data["new_password"]=getpass.getpass("新密码 ")
                if data["new_password"]!=getpass.getpass("确认新密码 "):
                    raise ValueError("两次密码不一致")
            if command=="close-account":
                data["confirm"]=input("注销后账号不可恢复，输入登录用户名确认 ")
            result=api(path,"POST",json=data)
            if command!="recovery-code":
                token_file.unlink(missing_ok=True)
            show(result.json())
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
        elif command in ("pause", "resume", "cancel", "delete"):
            show(api(f"jobs/{args.key}/{command}", "POST", json={}).json())
        elif command == "terminate":
            show(api(f"jobs/{args.key}/terminate", "POST", json={
                "tile": args.tile, "attempt": args.attempt, "pid": args.pid}).json())
        elif command == "watch":
            cursor = 0
            previews = {}
            path = f"jobs/{args.key}"
            while True:
                job = api(path).json()
                delta = api(path + "/events", params={"cursor": cursor}).json()
                cursor = delta["cursor"]
                for event in delta["events"]:
                    show(event)
                show({"committed": len(job["committed"]), "complete": job["complete"]})
                if args.preview and job["committed"]:
                    draw_preview(api, path, job, previews)
                if job["complete"] or args.once:
                    break
                current = next((j for j in api("jobs").json() if j["key"] == args.key), None)
                if current and current.get("paused"):
                    show({"paused":True})
                    break
                if current is None or {"ERR", "OFF"}.intersection(current.get("state", "").split()):
                    raise ValueError("作业已取消、移除或执行失败")
                time.sleep(1)
        elif command == "scheduler":
            response = api("scheduler","POST",json={"policy":args.policy}) if args.policy else api("scheduler")
            show(response.json())
        elif command == "request-urgent":
            show(api("urgent/apply","POST",json=dict(requested=args.requested,reason=args.reason)).json())
        elif command == "manage-urgent":
            path="urgent/manage"
            body=dict(action=args.action,id=args.id,owner=args.owner,limit=args.limit)
            if args.action=="share":
                if not args.percent:
                    raise ValueError("请用 --percent 指定百分比或 auto")
                body["percent"]=None if args.percent=="auto" else int(args.percent)
            show((api(path) if args.action=="list" else api(path,"POST",json=body)).json())
        elif command == "settings":
            route = "settings/system" if args.system else "settings/me"
            show((api(route,"POST",json=json.loads(args.apply.read_text())) if args.apply else api(route)).json())
        elif command == "slots":
            show(api("slots","POST",json={"count":args.count}).json())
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
