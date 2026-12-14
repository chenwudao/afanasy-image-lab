"""Bounded declarative policy interpreter. No files, calls or loops in user rules."""

from cluster_driver import POLICIES


def validate_rules(program):
    if type(program) is not dict or not program or set(program) - {"schedule", "tiles"}:
        raise ValueError("invalid_policy")
    for section, rules in program.items():
        if type(rules) is not list or not 1 <= len(rules) <= 16:
            raise ValueError("invalid_policy")
        for rule in rules:
            if type(rule) is not dict:
                raise ValueError("invalid_policy")
            if section == "schedule":
                if rule.get("use") not in POLICIES:
                    raise ValueError("invalid_policy")
                bounds = {"minCPU": 4096, "minWorkers": 4096}
            else:
                bounds = {"minPixels": 2**31, "minPeers": 65536, "minWidth": 65536, "minHeight": 65536}
                grid = rule.get("use")
                if grid != "auto" and (type(grid) is not list or len(grid) != 2 or
                        any(type(n) is not int or not 1 <= n <= 128 for n in grid) or grid[0]*grid[1] > 128):
                    raise ValueError("invalid_policy")
            for k, v in rule.items():
                if k != "use" and (k not in bounds or type(v) is not int or not 0 <= v <= bounds[k]):
                    raise ValueError("invalid_policy")
    return program


def select(program, section, **metrics):
    if program:
        for rule in validate_rules(program).get(section, []):
            if all(metrics[k] >= v for k, v in rule.items() if k != "use"):
                return rule["use"]
    return None


def job_owner(actor, owner, action):
    if actor["name"] == owner or (actor["role"] == "admin" and action in ("pause", "resume", "cancel", "delete", "rename")):
        return owner
    raise PermissionError("not_owner")
