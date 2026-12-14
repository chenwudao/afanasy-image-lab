"""Archive only complete 1..128-user matrices; expose matched workload comparisons."""
import argparse
import gzip
import json
import statistics
from pathlib import Path


def collect(directory, rounds):
    data=[]
    for rep in range(1,rounds+1):
        for workers in (1,2,4,8):
            prefix="full" if rep==1 else f"r{rep}"
            trials=json.loads((directory / f"{prefix}-{workers}.json").read_bytes())
            expected={(2**i,p) for i in range(8) for p in ("adaptive","fifo","fair","priority")}
            for r in trials:
                expected.remove((r["users"],r["policy"]))
                if (r["workers"]!=workers or r["offer"]!=len(r["rows"]) or
                    r["offer"]!=r["verified"]+r["rejected_count"]+r["failures"]):
                    raise ValueError("Invalid trial counts")
                urgent=[item["wait_ms"] for item in r["rows"] if item.get("urgent")]
                r.update(rep=rep,urgent_median_ms=statistics.median(urgent) if urgent else None)
                data.append(r)
            if expected:
                raise ValueError(f"Missing {expected}")
    for case in ("cap","auto"):
        for size in (1,2,4,8):
            trial,=json.loads((directory/f"{case}-{size}.json").read_bytes())
            if trial["workers"]!=size or trial["offer"]!=128 or trial["policy"]!="adaptive":
                raise ValueError("Incorrect admission trial")
            trial["admission"]=case
            data.append(trial)
    return data


def playback(data):
    data=[r for r in data if "admission" not in r]
    tracks={}
    for workers in (1,2,4,8):
        for users in (128,64,32,16,8,4,2,1):
            rows=[r for r in data if r["workers"]==workers and r["users"]==users]
            track=[]
            for policy in ("adaptive","priority","fair","fifo"):
                matching=[r for r in rows if r["policy"]==policy]
                summary=dict(policy=policy,users=users,workers=workers,rounds=len(matching))
                for metric in ("offer","verified","rejected_count","failures"):
                    summary[metric]=sum(r[metric] for r in matching)
                for metric in ("throughput","latency_p95","normal_max_ms","urgent_median_ms","cpu_s","memory"):
                    values=[r[metric] for r in matching if r[metric] is not None]
                    summary[metric]=statistics.median(values) if values else None
                track.append(summary)
            tracks[f"{workers} 端 · {users} 用户"]=track
    tracks["所有轮次"]=[{k:v for k,v in r.items() if k!="rows"} for r in data]
    return tracks


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("directory",type=Path)
    p.add_argument("--rounds",type=int,choices=(1,2,3),default=3)
    args=p.parse_args()
    data=collect(args.directory,args.rounds)
    destination=Path(__file__).parent/"results"/"user-scale.json.gz"
    temp=destination.with_suffix(".tmp")
    temp.write_bytes(gzip.compress(json.dumps(data,separators=(",",":")).encode(),mtime=0))
    temp.replace(destination)
    for kind in ("baseline","auto","cap"):
        rows=[r for r in data if r.get("admission","baseline")==kind]
        print(kind,len(rows),{key:sum(r[key] for r in rows) for key in ("offer","verified","failures","rejected_count")})
