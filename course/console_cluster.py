"""Start the ImageNexus image processing workbench."""

import argparse
import json
import os
from pathlib import Path
import signal
import secrets
from memory_manager import MIB, Monitor, atomic_text
import socket
from supervisor import Supervisor
import sys
import time


from cluster_driver import POLICIES, configure_pool, request, launch_farm


def verify_store(store, blocks=None):
    """Create the first image only. Losing an existing image requires operator recovery."""
    from image_store import fs

    marker = store / "image-verified"
    image = store / "disk.img"
    if not image.exists():
        if marker.exists() or (store / "server").exists() or image.is_symlink():
            raise RuntimeError("disk.img missing from an existing instance; restore a verified backup")
        if blocks is None:
            from disk_budget import DEFAULT_MIB
            blocks = DEFAULT_MIB * 256
        fs("init", blocks, root=store)
    result = fs("verify", root=store).decode().strip()
    if not marker.exists():
        atomic_text(marker, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--native-port", type=int, default=51000)
    parser.add_argument(
        "--gpu-pool-mib",
        type=int,
        default=0,
        help="experimental CUDA buffer cap per resident worker, zero disables",
    )
    parser.add_argument(
        "--image-mib", type=int, default=None, help="capacity for new images only (1..4096 MiB)"
    )
    parser.add_argument("--cpu-cores", help="bind one logical CPU per visible core, N or auto")
    parser.add_argument("--pipeline", choices=("legacy", "shared", "async", "fast"))
    parser.add_argument("--tile-side", type=int)
    parser.add_argument("--grid", help="balanced rectangular grid, e.g. 3x2")
    parser.add_argument(
        "--workers",
        default="4",
        help="number of one-task render slots (default: 4 for the course demonstration)",
    )
    parser.add_argument(
        "--scheduler",
        choices=POLICIES,
        default=os.environ.get("IMAGE_LAB_SCHEDULER", "priority"),
        help="initial dispatch policy; fifo is an experimental control",
    )
    parser.add_argument(
        "--aging-ms",
        type=int,
        default=os.getenv("IMAGE_LAB_AGING_MS", "30000"),
        help="normal tile promotion delay in milliseconds",
    )
    parser.add_argument("--demo", action="store_true", help="use the isolated local ImageNexus demo store")
    parser.add_argument("--managers", type=int, default=1, help="manager accounts in a new demo (default: 1)")
    parser.add_argument("--users", type=int, default=4, help="ordinary accounts in a new demo")
    parser.add_argument("--memory-mib", type=int, default=768, help="soft service budget, zero disables")
    parser.add_argument(
        "--user-memory-mib", type=int, default=384, help="per-owner concurrent decode budget"
    )
    parser.add_argument("--pool-mib", type=int, help="shared source pool, zero disables")
    parser.add_argument("--pool-user-mib", type=int)
    parser.add_argument(
        "--cache-policy",
        choices=("lru", "fifo", "clock"),
        default=os.getenv("IMAGE_LAB_CACHE_POLICY", "lru"),
    )
    parser.add_argument(
        "--route",
        choices=("legacy", "auto"),
        default="legacy",
        help="choose per-image tile size and compute backend from sampled resources",
    )
    parser.add_argument(
        "--auto-slots", action="store_true", help="vary dispatch capacity up to --workers"
    )
    parser.add_argument(
        "--legacy-heartbeat", action="store_true", help="use periodic native polling for comparisons"
    )
    parser.add_argument(
        "--no-online", action="store_true", help="freeze automatic routing at the offline profile"
    )
    parser.add_argument(
        "--calibration",
        choices=("observe", "apply"),
        default="observe",
        help="learn timing estimates, optionally apply bounded corrections",
    )
    parser.add_argument(
        "--compute",
        choices=("isolated", "resident", "auto"),
        help="reuse a CPU child per render or keep a fresh PID per attempt",
    )
    parser.add_argument("--png", choices=("auto", "compact", "fast", "store"), default="auto")
    parser.add_argument("--goal", choices=("eco", "balanced", "performance"), default="balanced")
    parser.add_argument(
        "--legacy-io", action="store_true", help="use the original buffered transfer path"
    )
    parser.add_argument("--attempt-delay-ms", type=int, help="optional delay for fault demonstrations")
    parser.add_argument(
        "--reset-protection",
        action="store_true",
        help="clear single-slot CPU protection after checking memory and the previous failure",
    )
    args = parser.parse_args()
    from resource_settings import boot, limits, apply_pending, read_json, apply_memory_limit

    if args.demo and not any(
        x.split("=")[0] in ("--route", "--grid", "--tile-side", "--workers", "--cpu-cores")
        for x in sys.argv
    ):
        args.route, args.workers, args.cpu_cores = "auto", "auto", "auto"
    original_env = dict(os.environ)
    original_mask = os.sched_getaffinity(0)
    if args.demo:
        os.environ["IMAGE_LAB_ROOT"] = str(Path.home() / ".local/share/tileflow-demo")
    store = Path(os.environ["IMAGE_LAB_ROOT"]).resolve()
    hard = apply_memory_limit(read_json(store / "resources.json", {}).get("manual", {}))
    hardware = limits()
    boot(args, store, hardware)
    from memory_manager import pool_limits

    fixed_pool = args.pool_mib
    fixed_user = args.pool_user_mib
    if any(n is not None and n < 0 for n in (fixed_pool, fixed_user)):
        parser.error("cache budgets must be nonnegative")
    total, user_limit = pool_limits(
        {"headroom": hardware["available"]*MIB}, args.memory_mib*MIB,
        None if fixed_pool is None else fixed_pool*MIB,
        None if fixed_user is None else fixed_user*MIB)
    args.pool_mib, args.pool_user_mib = total//MIB, user_limit//MIB
    os.environ.update(TILEFLOW_POOL_AUTO=str(int(fixed_pool is None)),
                      TILEFLOW_POOL_USER_AUTO=str(int(fixed_user is None)))
    from hardware_plan import setup

    sizing = setup(args, parser)
    sizing.update(
        hard_memory=hard,
        memory=args.memory_mib,
        decode=args.user_memory_mib,
        pool=args.pool_mib,
        poolUser=args.pool_user_mib,
        compute=args.compute or ("auto" if args.route == "auto" else "isolated"),
        scheduler=args.scheduler,
        aging=args.aging_ms,
        cache=args.cache_policy,
        png=args.png,
        backend=os.getenv("IMAGE_LAB_BACKEND", "cpu"),
        virtual=int(os.getenv("TILEFLOW_WORKER_AS_MIB", "0")),
        gpuPool=args.gpu_pool_mib,
        cacheBlocks=int(os.getenv("IMAGE_LAB_CACHE_BLOCKS", "64")),
        maxActive=int(os.getenv("IMAGE_LAB_MAX_ACTIVE", "32")),
        ownerActive=int(os.getenv("IMAGE_LAB_OWNER_ACTIVE", "0")),
        uploadQuota=int(os.getenv("IMAGE_LAB_USER_UPLOAD_BYTES", "0")) // MIB,
        workers=args.workers,
        cpu=sizing["visible_cores"],
        side=int(os.getenv("IMAGE_LAB_TILE_SIDE", "64")),
    )
    os.environ["TILEFLOW_HARDWARE"] = json.dumps(sizing)
    print("Server sizing", sizing, flush=True)
    os.environ["TILEFLOW_PIPELINE"] = args.pipeline
    for variable in ("TILEFLOW_OUTPUT", "TILEFLOW_FAST"):
        os.environ.pop(variable, None)
    if args.pipeline != "legacy":
        os.environ["TILEFLOW_OUTPUT"] = secrets.token_hex(16)
    if args.pipeline == "fast":
        os.environ["TILEFLOW_FAST"] = "1"
    args.compute = args.compute or ("auto" if args.route == "auto" else "isolated")
    if args.compute == "auto" and args.route != "auto":
        parser.error("--compute auto requires --route auto")
    if not 0 <= args.gpu_pool_mib <= 1024:
        parser.error("GPU pool must be 0..1024 MiB")
    if args.gpu_pool_mib:
        if args.compute != "resident" or os.getenv("IMAGE_LAB_BACKEND") not in ("cuda", "auto"):
            parser.error("GPU pool needs --compute resident and explicit IMAGE_LAB_BACKEND=cuda/auto")
        os.environ["TILEFLOW_GPU_POOL_MIB"] = str(args.gpu_pool_mib)
    else:
        os.environ.pop("TILEFLOW_GPU_POOL_MIB", None)
    os.environ["TILEFLOW_COMPUTE"] = args.compute
    if args.attempt_delay_ms is not None:
        if not 0 <= args.attempt_delay_ms <= 60000:
            parser.error("attempt delay out of range")
        os.environ["IMAGE_LAB_DEMO_DELAY_MS"] = str(args.attempt_delay_ms)
    if args.route == "auto" and os.getenv("IMAGE_LAB_BACKEND", "auto") not in {"cpu", "cuda", "auto"}:
        parser.error("IMAGE_LAB_BACKEND expects cpu, cuda or auto")
    if min(args.memory_mib, args.user_memory_mib, args.pool_mib, args.pool_user_mib) < 0:
        parser.error("memory budgets must be nonnegative")
    os.environ.update(
        TILEFLOW_BUDGET=str(args.memory_mib * MIB),
        TILEFLOW_USER_BUDGET=str(args.user_memory_mib * MIB),
        TILEFLOW_POOL_BYTES=str(args.pool_mib * MIB),
        TILEFLOW_POOL_USER=str((args.pool_user_mib if fixed_user is None else fixed_user) * MIB),
        IMAGE_LAB_CACHE_POLICY=args.cache_policy,
        IMAGE_LAB_STORAGE_METRICS="1",
    )
    if fixed_pool != 0 and fixed_user != 0:
        os.environ["TILEFLOW_POOL"] = "tileflow-" + secrets.token_hex(16)
    else:
        os.environ.pop("TILEFLOW_POOL", None)
    os.environ["TILEFLOW_MANAGED"] = "1"
    os.environ.update(
        TILEFLOW_GOAL=args.goal, TILEFLOW_PNG=args.png, TILEFLOW_STREAM="0" if args.legacy_io else "1"
    )
    if args.compute in ("resident", "auto"):
        os.environ["TILEFLOW_RESIDENT"] = "1"
    else:
        os.environ.pop("TILEFLOW_RESIDENT", None)
    if args.legacy_heartbeat:
        os.environ.pop("TILEFLOW_WAKE", None)
    else:
        os.environ["TILEFLOW_WAKE"] = secrets.token_hex(16)
    os.environ["TILEFLOW_ROUTE"] = args.route
    os.environ["TILEFLOW_CALIBRATION"] = args.calibration
    if args.route == "auto" and not args.no_online:
        os.environ["TILEFLOW_ONLINE"] = "1"
    else:
        os.environ.pop("TILEFLOW_ONLINE", None)
    if args.route == "auto":
        args.auto_slots = True
        os.environ.setdefault("IMAGE_LAB_BACKEND", "cpu")
    if args.demo:
        if not 1 <= args.managers <= 100 or not 1 <= args.users <= 100:
            parser.error("demo account counts must be between 1 and 100")
        os.environ["IMAGE_LAB_ROOT"] = str(Path.home() / ".local/share/tileflow-demo")
        os.environ.pop("IMAGE_LAB_AUTH_DB", None)
        os.environ.pop("IMAGE_LAB_PRESET_ROOT", None)
    if not 1 <= args.aging_ms <= 2147483647 or args.scheduler not in POLICIES:
        parser.error("invalid scheduler or aging delay")
    os.environ["IMAGE_LAB_AGING_MS"] = str(args.aging_ms)
    os.environ["IMAGE_LAB_SCHEDULER"] = args.scheduler
    if args.port == args.native_port:
        parser.error("web and native ports must differ")
    root = Path(__file__).resolve().parents[1]
    store = Path(os.environ["IMAGE_LAB_ROOT"]).resolve()
    store.mkdir(parents=True, exist_ok=True, mode=0o700)
    config = store / "console-config.json"
    paths = [str(root / "afanasy/python"), str(root / "lib/python")]
    # Refuse to attach to or reconfigure an existing farm.
    for port in (args.native_port, args.port):
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))
    import fcntl

    instance_lock = (store / "console.lock").open("a")
    try:
        fcntl.flock(instance_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        parser.error("this runtime directory already has an active console")
    if args.image_mib is None:
        from disk_budget import initial, DEFAULT_MIB
        args.image_mib = initial(store) if os.environ["TILEFLOW_RESOURCE_MODE"] == "auto" else DEFAULT_MIB
    if not 1 <= args.image_mib <= 4096:
        parser.error("new image must be 1..4096 MiB")
    print("Verified image:", verify_store(store, args.image_mib * 256), flush=True)
    atomic_text(store / "route-goal", args.goal)
    if args.demo:
        from web import initialize_demo

        initialize_demo(args.managers, args.users)
        from gallery import seed
        seed()
    guard = store / "launcher-active"
    guarded = os.getenv("TILEFLOW_GUARD_RESTART") == "1"
    unclean = guarded and guard.is_file()
    if args.reset_protection:
        (store / "cpu-fallback").unlink(missing_ok=True)
        guard.unlink(missing_ok=True)
        unclean = False
    if unclean:
        # An OOM kill can also kill systemd's ExecStopPost before it runs.
        atomic_text(store / "cpu-fallback", 1)
    for transient in ("worker-holds", "workers.pending", "workers.result"):
        (store / transient).unlink(missing_ok=True)
    (store / "scheduler-mode").unlink(missing_ok=True)
    (store / "active-slots").unlink(missing_ok=True)
    (store / "memory.json").unlink(missing_ok=True)
    (store / "trim-pool").unlink(missing_ok=True)
    if (store / "cpu-fallback").exists():
        os.environ["IMAGE_LAB_BACKEND"] = "cpu"
        args.auto_slots = False
    monitor = Monitor(store, args.workers, args.memory_mib * MIB, args.auto_slots)
    if (store / "cpu-fallback").exists():
        (store / "active-slots").write_text("1")
    config.write_text(
        json.dumps(
            {
                "cgru_config": {
                    "af_servername": "127.0.0.1",
                    "af_serverport": args.native_port,
                    "af_store_folder": str(store / "server"),
                }
            }
        )
    )
    os.environ.update(
        CGRU_LOCATION=str(root),
        AF_ROOT=str(root / "afanasy"),
        IMAGE_LAB_ROOT=str(store),
        CGRU_CUSTOM_CONFIG=str(config),
        PYTHONPATH=os.pathsep.join(paths),
    )
    sys.path[:0] = paths
    supervisor = Supervisor(store)
    if args.reset_protection:
        supervisor.record("cluster", "protection_reset")
    if unclean:
        supervisor.record("cluster", "unclean_restart", active_slots=1)

    def wait_for_server(server):
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError("afserver stopped; inspect image-manager.log")
            if request({"get": {"type": "pools"}}).get("pools"):
                configure_pool(request)
                return
            time.sleep(0.2)
        raise RuntimeError("afserver startup timed out")

    def interrupted(*unused):
        raise KeyboardInterrupt

    reload_requested = False
    signal.signal(signal.SIGTERM, interrupted)
    try:
        if guarded:
            atomic_text(guard, os.getpid())
        launch_farm(supervisor, wait_for_server, args.workers)
        supervisor.launch(
            [sys.executable, str(root / "course/web.py"), "serve", "--port", str(args.port)], "image-web"
        )
        print(f"ImageNexus: http://127.0.0.1:{args.port}  scheduler={args.scheduler}", flush=True)
        while True:
            supervisor.tick(wait_for_server, request)
            if (store / "workers.pending").exists():
                supervisor.resize_workers(monitor, request)
            pending = store / "resources.pending"
            if pending.exists() and time.time() - pending.stat().st_mtime >= 1.2:
                reload_requested = True
                break
            services = {p.pid: name for name, p in supervisor.children.items()}
            roots = [os.getpid(), *services]
            try:
                if monitor.sample(roots, request, services):
                    supervisor.reduce_pressure()
            except (ValueError, OSError) as error:
                print(f"Resource sample unavailable: {error}", file=sys.stderr)
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        supervisor.shutdown()
        if guarded:
            guard.unlink(missing_ok=True)
    if reload_requested:
        # Only our own idle service group has stopped. The instance lock is held
        # during migration, and closed by exec. Re-evaluate the original CPU mask.
        apply_pending(store)
        os.sched_setaffinity(0, original_mask)
        os.execve(sys.executable, [sys.executable, "-u", *sys.argv], original_env)


if __name__ == "__main__":
    main()
