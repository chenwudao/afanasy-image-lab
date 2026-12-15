"""Protocol boundary for native job registration, lifecycle and worker transport."""

import hashlib
import json
import os
import re


class RegistrationUnconfirmed(RuntimeError):
    pass


def request(data):
    import afnetwork

    ok, value = afnetwork.sendServer(json.dumps(data))
    return value if ok else {}


def jobs():
    import af

    return af.Cmd().getJobList()


def control(identifier, action):
    import af

    client = af.Cmd()
    if action == "delete":
        return client.deleteJobById(identifier)
    if action == "stop":
        return client.stopJobById(identifier)
    if action not in ("pause", "start"):
        raise ValueError("unsupported job action")
    return client.jobOperationById(action, identifier)


def launch_farm(supervisor, wait_for_server, count):
    wait_for_server(supervisor.launch(["afserver"], "image-manager"))
    for n in range(count):
        supervisor.launch(["afrender"], f"image-render-{n}")


def worker_holds(store):
    try:
        return set(map(int, (store / "worker-holds").read_text().split()))
    except FileNotFoundError:
        return set()


def live_hardware(store):
    config = json.loads(os.getenv("TILEFLOW_HARDWARE", "{}"))
    try:
        count = json.loads((store / "workers.result").read_text())["workers"]
    except FileNotFoundError:
        return config
    config.update(workers=count, configured_workers=count)
    return config


def worker_snapshot(store):
    reply = request({"get": {"type": "renders"}})
    if not reply or "renders" not in reply:
        return None
    workers = []
    configured = live_hardware(store).get("configured_workers")
    try:
        limit = int((store / "active-slots").read_text())
    except FileNotFoundError:
        limit = None
    held = worker_holds(store)
    for render in reply["renders"]:
        name = render.get("name", "")
        if not re.fullmatch(r"image-render-\d+", name):
            continue
        if configured and int(name.rsplit("-", 1)[1]) >= configured:
            continue
        online = "ONL" in render.get("state", "").split()
        worker = dict(worker=name, state="idle" if online else "offline")
        index = int(name.rsplit("-", 1)[1])
        rank = index - sum(i < index for i in held)
        worker["eligible"] = bool(online and index not in held and (not limit or rank < limit))
        if index in held:
            worker["held"] = True
        if online and (index in held or (limit and rank >= limit)):
            worker["state"] = "paused"
        tasks = render.get("tasks", [])
        if online and tasks:
            worker["state"] = "busy"
            task = tasks[0]
            match = re.fullmatch(r"Image ([0-9a-f]{32})", task.get("job_name", ""))
            if task.get("service") == "image_tile" and match:
                worker.update(
                    key=match[1], tile=task["task_num"], attempt=task.get("number", 0), state="dispatched"
                )
        workers.append(worker)

    return workers


POLICIES = ("priority", "weighted", "sjf", "fair", "aging", "adaptive", "fifo")


def configure_pool(request):
    action = {"type": "pools", "mask": "^/$", "user_name": "image-console", "host_name": "localhost"}
    request(
        {
            "action": dict(
                action,
                params={
                    "max_tasks_host": 1,
                    "capacity_host": 1,
                    "heartbeat_sec": 1,
                    "zombie_time": 6,
                    "new_paused": False,
                    "new_nimby": False,
                },
            )
        }
    )
    request(
        {"action": dict(action, operation={"type": "farm", "mode": "service_add", "name": "image_tile"})}
    )


def dispatch_prepared(
    key,
    num_tiles,
    level,
    owner,
    delay_ms=0,
    max_retries=3,
    backend=None,
    *,
    replayable=True,
    placement=None,
):
    """Register only data already committed in the authoritative disk image."""
    import af

    job = af.Job("Image " + key)
    job.setPriority(level)
    block = af.Block("tiles", "image_tile")
    block.setNumeric(0, num_tiles - 1, 1)
    if placement:
        block.setEnv("IMAGE_COMPUTE", placement.get("compute", "isolated"), False)
        if placement.get("policy") == "profile":
            limit = max(1, min(num_tiles, int(placement["planned_slots"])))
            block.setEnv("IMAGE_JOB_SLOTS", str(limit), False)
            block.setMaxRunningTasks(limit)
    block.setEnv("IMAGE_LAB_BACKEND", backend or os.getenv("IMAGE_LAB_BACKEND", "cpu"), False)
    if replayable:
        block.setEnv("IMAGE_REPLAYABLE", "1", False)
    if owner:
        block.setEnv("IMAGE_OWNER_ID", hashlib.sha256(owner.encode()).hexdigest(), False)
    block.setEnv("IMAGE_JOB_KEY", key, False)
    block.setEnv("IMAGE_DEMO_DELAY_MS", str(delay_ms), False)
    block.setCapacity(1)
    block.setMaxRunTasksPerHost(1)
    block.setErrorsRetries(max_retries)
    block.setCommand("exec af-image-worker", False, False)
    job.blocks.append(block)
    try:
        ok, reply = job.send()
    except (OSError, RuntimeError, ValueError, TypeError) as exc:
        raise RegistrationUnconfirmed(key) from exc
    if not ok or not isinstance(reply, dict) or reply.get("id", 0) <= 0:
        raise RegistrationUnconfirmed(key)
    return reply["id"]
