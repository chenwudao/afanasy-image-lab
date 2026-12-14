"""ImageNexus authenticated HTTP client."""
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
from command_access import PUBLIC, SESSION, ADMIN


COOKIE = "image_lab_session"


def job_key(value):
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise argparse.ArgumentTypeError("请输入提交时返回的 32 位作业键")
    return value


def segment(value):
    if not re.fullmatch(r"[\w.-]+", value) or value in (".", ".."):
        raise argparse.ArgumentTypeError("无效的资源标识")
    return value


def add_operations(commands):
    # Simple commands bind positional arguments directly to Flask rule variables.
    for operation, name in {**PUBLIC, **SESSION, **ADMIN}.items():
        if name in commands.choices or " " in name:
            continue
        method, path = operation.split()
        parser = commands.add_parser(name, help=operation)
        parser.set_defaults(method=method, route=path)
        if name in ("storage","file-put","file-remove","file-verify","folder-create","folder-remove","gallery-put","gallery-remove","album-create","album-remove"):
            parser.add_argument("--owner")
        if name in ("album-create","album-remove"):
            parser.add_argument("--public", action="store_const", const="1")
        if name in ("file-put","gallery-put","gallery-public-put"):
            parser.add_argument("--folder",type=segment)
        if name in ("folder-create","album-create"):
            parser.add_argument("name")
        if name == "pcb":
            parser.add_argument("--started", type=int, required=True, help="memory 进程行中的 started 启动时钟值")
        if name == "allocation":
            parser.add_argument("--generation",type=int)
        for kind, field in re.findall(r"<(int:)?(\w+)>", path):
            parser.add_argument(field, type=int if kind else segment)
        if name in ("gallery-get", "file-get", "photo", "tile"):
            parser.add_argument("output", type=Path)
        elif name in ("gallery-put", "gallery-public-put", "file-put"):
            parser.add_argument("source", type=Path)
        elif name == "rename":
            parser.add_argument("name")
        elif name == "events":
            parser.add_argument("--cursor", type=int, default=0)
        elif name == "resize-workers":
            parser.add_argument("count", type=int)
        elif name == "hold":
            parser.add_argument("state", choices=("on", "off"))
        elif name == "goal":
            parser.add_argument("goal", choices=("balanced", "performance", "eco"))
        elif name == "capacity":
            parser.add_argument("action", choices=("recommend", "approve", "decline"), nargs="?")
            parser.add_argument("--target", type=int)
        elif name in ("test-preview", "test-run"):
            parser.add_argument("plan", type=Path)
        elif name == "performance":
            parser.add_argument("--scope", choices=("load", "performance"))
        elif name == "replay":
            mode = parser.add_mutually_exclusive_group()
            mode.add_argument("--detail", action="store_true")
            mode.add_argument("--download", choices=("summary", "trials"))
            parser.add_argument("--output", type=Path)


def build_parser():
    parser = argparse.ArgumentParser(description="ImageNexus 命令行 · 登录后用 capabilities 查询权限")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--profile", default="default", type=profile_name,
                        help="为不同账号选择独立的本机会话")
    commands = parser.add_subparsers(dest="command", required=True)
    parser.add_argument("--password-stdin", action="store_true", help="每行一个凭据，按提示顺序读取")
    login = commands.add_parser("login")
    login.add_argument("name")
    login.add_argument("--password-stdin", action="store_true", default=argparse.SUPPRESS)
    commands.add_parser("setup", help="首次设置管理员与用户密码")
    register = commands.add_parser("register")
    register.add_argument("name")
    register.add_argument("--role", choices=("user", "admin"), default="user")
    commands.add_parser("password",help="修改密码并退出所有会话")
    commands.add_parser("recovery-code",help="生成一次性恢复码")
    commands.add_parser("reset-password",help="使用一次性恢复码重置密码").add_argument("name")
    commands.add_parser("close-account",help="注销当前账号")
    history = commands.add_parser("history")
    history.add_argument("--scope", choices=("regular",))
    history.add_argument("--follow", type=segment, help="main 或验收运行 ID")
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
    queue = commands.add_parser("queue")
    queue.add_argument("--offset", type=int, default=0)
    queue.add_argument("--scope", type=job_key)
    queue.add_argument("--job", type=job_key)
    commands.add_parser("scheduler").add_argument("policy", choices=POLICIES, nargs="?")
    commands.add_parser("slots").add_argument("count",type=lambda s: s if s=="auto" else int(s))
    submit = commands.add_parser("submit")
    source = submit.add_mutually_exclusive_group(required=True)
    source.add_argument("image", type=Path, nargs="?")
    source.add_argument("--library-id", type=segment)
    submit.add_argument("--request-id", help="重试时使用上次提交的请求号")
    submit.add_argument("--operation", choices=("gray", "invert", "gaussian", "sobel", "median"), default="gray")
    submit.add_argument("--priority", choices=("normal", "high"), default="normal")
    for action in ("pause", "resume", "cancel", "delete"):
        commands.add_parser(action).add_argument("key", type=job_key)
    watch = commands.add_parser("watch")
    watch.add_argument("key", type=job_key)
    watch.add_argument("--once", action="store_true")
    wait = commands.add_parser("wait", help="等待完成，超时或暂停时非零退出")
    wait.add_argument("key", type=job_key)
    wait.add_argument("--timeout", type=int, default=120)
    watch.add_argument("--preview", action="store_true",help="显示已提交块的真彩色预览，需要 Pillow")
    download = commands.add_parser("download")
    download.add_argument("key", type=job_key)
    download.add_argument("output", type=Path)
    stop = commands.add_parser("terminate", help="终止一次计算尝试，可触发自动重派")
    stop.add_argument("key", type=job_key)
    for name in ("tile", "attempt", "pid"):
        stop.add_argument(name, type=int)
    add_operations(commands)
    return parser, commands.choices


def arguments(argv=None):
    return build_parser()[0].parse_args(argv)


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


class ApiError(ValueError):
    def __init__(self, response):
        self.status = response.status_code
        try:
            body = response.json()
        except ValueError:
            body = {}
        self.problem = body if isinstance(body, dict) else {}
        reasons = {"memory_budget":"超出内存预算，请稍后重试或缩小图片",
                   "urgent_limit":"在途急件已满，可用 request-urgent 申请提额或等急件结束",
                   "owner_queue_full":"本账号在途作业已达上限",
                   "class_reserved":"空位暂为另一类作业保留，请稍后重试",
                   "queue_full":"队列已满，请稍后重试", "upload_quota":"原图存储额度不足"}
        hints = {400:"参数或图片无效", 401:"请重新登录或检查密码", 403:"权限不足",
                 404:"资源不可见或不存在", 409:"资源冲突或状态已改变",
                 413:"超出大小限制", 429:"额度或资源不足", 507:"存储空间不足"}
        hint = reasons.get(str(self.problem.get("error")), hints.get(self.status, "请求失败"))
        super().__init__(f"HTTP {self.status} {hint}")


def operation(api, args):
    path = re.sub(r"<(?:int:)?(\w+)>", lambda m: str(vars(args)[m[1]]), args.route)
    method, data, params = args.method, {}, {}
    params = {k:vars(args)[k] for k in ("owner","folder","generation","public","started") if vars(args).get(k) is not None}
    if args.command in ("folder-create","album-create"):
        return show(api(path,method,params=params,data={"name":args.name}).json())
    if args.command in ("file-put", "gallery-put", "gallery-public-put"):
        field = "file" if args.command == "file-put" else "image"
        with args.source.open("rb") as source:
            return show(api(path, method, params=params, files={field: (args.source.name, source)}).json())
    if args.command == "capacity" and args.action:
        if args.action == "approve" and args.target is None:
            raise ValueError("请用 --target 指定待批准的容量")
        method, data = "POST", dict(action=args.action, target=args.target)
    elif args.command in ("test-preview", "test-run"):
        data = json.loads(args.plan.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object in the test plan")
    elif args.command == "rename":
        data = dict(name=args.name)
    elif args.command == "resize-workers":
        data = dict(workers=args.count, previous=api("settings/system").json()["effective"]["workers"])
    elif args.command == "hold":
        data = dict(hold=args.state == "on")
    elif args.command == "goal":
        data = dict(goal=args.goal)
    elif args.command == "replay":
        if bool(args.download) != bool(args.output):
            raise ValueError("--download 与 --output 必须同时指定")
        params = dict(detail=1 if args.detail else None, download=args.download)
    else:
        params.update({k: vars(args)[k] for k in ("cursor", "id", "scope") if k in vars(args)})
    response = api(path, method, params=params, json=data if method == "POST" else None)
    if getattr(args, "output", None):
        save(args.output, response.content)
        show({"file": str(args.output), "bytes": len(response.content)})
    else:
        show(response.json())


def run(args):
    def secret(prompt):
        if not args.password_stdin:
            return getpass.getpass(prompt)
        line = sys.stdin.readline()
        if not line:
            raise ValueError("缺少凭据")
        return line.rstrip("\r\n")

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

        deadline = None

        def api(path, method="GET", **kwargs):
            timeout = 60 if deadline is None else min(60, deadline - time.monotonic())
            if timeout <= 0:
                raise TimeoutError("等待作业超时")
            response = http.request(method, base + "/api/" + path, timeout=timeout,
                                    headers={"X-Image-Lab": "1", "Origin": base},
                                    allow_redirects=False, **kwargs)
            if not 200 <= response.status_code < 300:
                raise ApiError(response)
            return response

        command = args.command
        if command == "login":
            response = api("login", "POST", json={"name": args.name, "password": secret("密码: ")})
            save(token_file, response.cookies[COOKIE].encode("ascii"))
            show(response.json())
        elif command == "setup":
            show(api("setup", "POST", json=dict(code=secret("设置码 "), manager=secret("管理员密码 "),
                                                user=secret("用户密码 "))).json())
        elif command == "register":
            data = dict(name=args.name, role=args.role, password=secret("密码 "))
            if args.role == "admin":
                data["code"] = secret("邀请码 ")
            show(api("register", "POST", json=data).json())
        elif command in ("password","reset-password","close-account","recovery-code"):
            path={"password":"settings/password","reset-password":"reset-password",
                  "close-account":"settings/close","recovery-code":"settings/recovery"}[command]
            data=({"name":args.name,"code":secret("恢复码 ")} if command=="reset-password"
                  else {"current_password":secret("当前密码 ")})
            if command in ("password","reset-password"):
                data["new_password"]=secret("新密码 ")
                if data["new_password"]!=secret("确认新密码 "):
                    raise ValueError("两次密码不一致")
            if command=="close-account":
                data["confirm"]=secret("注销后账号不可恢复，输入登录用户名确认 ")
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
            data = dict(operation=args.operation, priority=args.priority, request_id=request_id)
            try:
                if args.library_id:
                    result = api("jobs", "POST", data=dict(data, library_id=args.library_id))
                else:
                    with args.image.open("rb") as image:
                        result = api("jobs", "POST", files={"image": (args.image.name, image)}, data=data)
                show(dict(result.json(), request_id=request_id))
            except (ValueError, OSError) as error:
                error.request_id = request_id
                raise
        elif command == "download":
            data = api(f"jobs/{args.key}/download").content
            save(args.output, data)
            show({"file": str(args.output), "bytes": len(data)})
        elif command in ("pause", "resume", "cancel", "delete"):
            show(api(f"jobs/{args.key}/{command}", "POST", json={}).json())
        elif command == "terminate":
            show(api(f"jobs/{args.key}/terminate", "POST", json={
                "tile": args.tile, "attempt": args.attempt, "pid": args.pid}).json())
        elif command in ("watch", "wait"):
            if command == "wait":
                deadline = time.monotonic() + args.timeout
            cursor = 0
            previews = {}
            path = f"jobs/{args.key}"
            while True:
                job = api(path).json()
                if command == "watch":
                    delta = api(path + "/events", params={"cursor": cursor}).json()
                    cursor = delta["cursor"]
                    for event in delta["events"]:
                        show(event)
                    show({"committed": len(job["committed"]), "complete": job["complete"]})
                    if args.preview and job["committed"]:
                        draw_preview(api, path, job, previews)
                elif job["complete"]:
                    show(dict(key=args.key, complete=True, committed=len(job["committed"])))
                if job["complete"] or (command == "watch" and args.once):
                    break
                current = next((j for j in api("jobs").json() if j["key"] == args.key), None)
                if current and current.get("paused"):
                    if command == "wait":
                        raise ValueError("作业已暂停")
                    show({"paused":True})
                    break
                if current is None or {"ERR", "OFF"}.intersection(current.get("state", "").split()):
                    raise ValueError("作业已取消、移除或执行失败")
                time.sleep(1 if deadline is None else max(0, min(1, deadline-time.monotonic())))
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
            show((api(route,"POST",json=json.loads(args.apply.read_text(encoding="utf-8-sig"))) if args.apply else api(route)).json())
        elif command == "slots":
            show(api("slots","POST",json={"count":args.count}).json())
        elif command == "queue":
            show(api("queue", params=dict(offset=args.offset, scope=args.scope, job=args.job)).json())
        elif command == "history":
            show(api("jobs", params=dict(scope=args.scope, follow=args.follow)).json())
        else:
            operation(api, args)


if __name__ == "__main__":
    try:
        run(arguments())
    except (ValueError, OSError, EOFError, requests.RequestException) as error:
        issue = dict(error=str(error))
        if isinstance(error, ApiError):
            issue.update(status=error.status, details=error.problem)
        if hasattr(error, "request_id"):
            issue["request_id"] = error.request_id
        sys.exit(json.dumps(issue, ensure_ascii=False))
    except KeyboardInterrupt:
        sys.exit(130)
