"""Validate and archive completed trial files; no rounding of raw event times."""
import argparse
import gzip
import json
from pathlib import Path
import statistics

from cluster_driver import POLICIES

SIZES = (1, 2, 4, 8)


def archive(source, output):
    from endurance import metrics
    payload = {"stream": [], "matrix": [], "soak": []}
    binaries = set()

    def load(group, name, count, size, policy):
        trials = json.loads((source/group/(name+".json")).read_bytes())
        for trial in trials:
            if trial["workers"] != size or (policy and trial["policy"] != policy):
                raise ValueError("Mismatched trial " + name)
            rows = trial["rows"]
            if trial["verified"] != count or len(rows) != count or any(row["commits"]!=6 for row in rows):
                raise ValueError("Incomplete trial " + name)
            trial.update(metrics(rows, trial["threshold_ms"]))
            trial["cleanup_retries"] = sum(r.get("cleanup_retries",0) for r in rows)
            if not name.endswith("-before"):
                binaries.add(trial["server_sha256"])
        return trials

    for size in SIZES:
        for label in ("priority","weighted","before","final"):
            trial, = load("measured",f"stream-{size}-{label}",50,size,
                           "adaptive" if label in ("before","final") else label)
            if trial["delay_ms"] != 180*size or trial["ordinary"]!=10:
                raise ValueError("Unexpected pressure experiment")
            trial["variant"]=label
            payload["stream"].append(trial)
        for policy in POLICIES:
            for rep in (1,2,3):
                trial, = load("unified",f"run-{rep}-{size}-{policy}",16,size,policy)
                if trial["delay_ms"] or trial["ordinary"]!=4:
                    raise ValueError("Unexpected performance experiment")
                trial["rep"]=rep
                payload["matrix"].append(trial)
        soak = load("measured", f"soak-final-{size}", 4, size, None)
        if soak[-1]["elapsed_s"]<900 or [r["wave"] for r in soak]!=list(range(len(soak))):
            raise ValueError("Short or interrupted stability run")
        payload["soak"].extend(soak)
    if len(binaries)!=1:
        raise ValueError("Mixed server versions")
    output.write_bytes(gzip.compress(json.dumps(payload, separators=(",",":")).encode(),mtime=0))


def summary(row):
    return {k:v for k,v in row.items() if k not in ("rows","server_sha256","mask")}


def tracks(section, trials):
    groups = {}
    for size in SIZES:
        cases=[r for r in trials if r["workers"]==size]
        title=f"{size} 执行端"
        if section=="stream":
            values = []
            for trial in cases:
                entry = summary(trial)
                entry["policy"] = entry.pop("variant")
                values.append(entry)
            groups[title] = values
        elif section=="matrix":
            values = []
            for policy in POLICIES:
                runs = [r for r in cases if r["policy"]==policy]
                values.append(dict(policy=policy, workers=size, **{
                    metric:statistics.median(r[metric] for r in runs)
                    for metric in ("throughput","mpix","wall_ms","normal_max_ms","urgent_median_ms",
                                   "latency_p95","cpu_s","memory","max_lag_ms")}))
            groups[title+" · 三轮中位数"]=values
        else:
            def median(rows, key):
                values=[r[key] for r in rows if r[key] is not None]
                return statistics.median(values) if values else None
            groups.setdefault("排空后采样",[]).append(dict(
                workers=size, elapsed_s=cases[-1]["elapsed_s"], verified=sum(r["verified"] for r in cases),
                first_fd=median(cases[:10],"open_fds"), last_fd=median(cases[-10:],"open_fds"),
                first_pss=median(cases[:10],"pss_mib"), last_pss=median(cases[-10:],"pss_mib"),
                memory=max(r["memory"] for r in cases), cleanup_retries=sum(r["cleanup_retries"] for r in cases)))
            groups[title+" · 各批次"]=[summary(r) for r in cases]
    if section=="stream":
        for r in trials:
            name={"priority":"严格优先","weighted":"加权轮转","before":"原自适应","final":"新自适应"}[r["variant"]]
            groups[f'{r["workers"]} 端 · {name} · 逐作业']=r["rows"]
    elif section=="matrix":
        groups["所有轮次"]=[summary(r) for r in trials]
    return groups


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("output",type=Path)
    args=p.parse_args()
    archive(args.source,args.output)
