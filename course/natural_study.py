"""Re-run matched photo studies with an auditable command, version and output per case."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import shutil

from photo_set import manifest, VERSION

HERE=Path(__file__).resolve().parent
ORDER=(1,2,4,8)
POLICIES=("priority","weighted","sjf","fair","aging","adaptive","fifo")


def plan(lane):
    if lane=="system":
        yield "single-libraries","single_libraries","@"
        yield "resource-settings","resource_acceptance","@"
        yield "memory-trace","memory_trace","--output @"
        yield "cache-trace","cache_benchmark","--output @"
        yield "recovery-cost","fault_ablation","--rounds 3"
        yield "drain","fault_soak","--jobs 24 --minutes 0"
        yield "http-mixed","http_benchmark","--rounds 2"
        yield "http-stages","http_benchmark","--rates 0.5 1 2 --stage-seconds 8"
        yield "workloads","workload_benchmark","--study all --storage-metrics --rounds 1 --worker-counts 1 2 4 8"
    if lane=="dispatch":
        for rep in (1,2,3):
            for n in ORDER:
                for p in POLICIES[rep:]+POLICIES[:rep]:
                    yield f"run-{rep}-{n}-{p}", "endurance", f"@ --workers {n} --policy {p}"
        for n in ORDER:
            for policy in ("priority","weighted","adaptive","before"):
                p="adaptive" if policy=="before" else policy
                yield f"stream-{n}-{policy}", "endurance", f"@ --workers {n} --policy {p} --stream --cores 2 --delay {180*n}"
        for n in ORDER:
            yield f"soak-final-{n}", "endurance", f"@ --workers {n} --cores 2 --seconds 900"
    if lane=="correctness":
        for name in ("verify_acceptance","integrity_check","upload_recovery_check"):
            yield name,name,""
        yield "snapshot","snapshot_check","@"
        yield "lifecycle","p15_lifecycle","@"
        for mode in POLICIES:
            yield "policy-"+mode,"priority_acceptance","--policy "+mode+" --output @"
        for mode in ("disconnect","image-web","image-manager","image-render-0","resident","whole-unit","before-publish","after-publish","before-stitch"):
            yield "restart-"+mode,"service_recovery_check",mode+" --fast --resident --output @"
        yield "abandoned","submission_boundary_probe","--abandoned --output @"
        yield "retry","submission_boundary_probe","--output @"
        yield "joint-20","joint_matrix","--rounds 5 --output @"
        yield "memory","memory_acceptance","--output @"
        yield "cache","cache_cross_check","--output @"
        yield "paired","route_comparison","--output @"
        yield "pareto","pareto_study","--output @"
        yield "pareto-auto","pareto_study","--auto --output @"
    if lane=="compute":
        for cores in ORDER:
            for mode in ("libraries","whole","legacy","shared","async","fast","auto"):
                yield f"parallel-{cores}-{mode}","p15_study",f"@ {mode}"
        for n in ORDER:
            for mode in ("resident","isolated"):
                yield f"single-{n}-{mode}","single_profile",f"@ {n} 512 1024 2048 auto --compute {mode} --pipeline fast"
        yield "libraries","whole_image_baseline","--output @"
        yield "scaling","worker_scaling","--output @"
    if lane=="routing":
        for n in ORDER:
            for mode in ("online","frozen","pressure-only"):
                yield f"load-{n}-{mode}","continuous_study",f"@ {n} {mode} 2 --period 900 --pipeline fast"
            for mode in ("1024","2048"):
                yield f"grain-{n}-{mode}","continuous_study",f"@ {n} {mode} 2 --waves 16 --goals balanced --period 900 --pipeline fast"
            yield f"paired-{n}","p1_study",f"@ {n} auto --paired --sides 2048 --goals eco balanced performance"
            for mode in ("resident","isolated"):
                yield f"train-{n}-{mode}","p1_study",f"@ {n} {mode}"
    if lane=="gpu":
        yield "gpu","gpu_lab","@"
        yield "filters","filter_benchmark","--output @ --port 18170 --native-port 53170"
        yield "gpu-fallback","gpu_fallback_check","--output @"


def run(options):
    root=options.output.resolve()
    root.mkdir(exist_ok=True,parents=True)
    env=dict(os.environ,NO_PROXY="127.0.0.1,localhost",no_proxy="127.0.0.1,localhost",
             OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    for name,script,flags in plan(options.lane):
        if options.only and name not in options.only:
            continue
        target=root/(name+".json")
        status=root/(name+".status")
        if status.exists() and json.loads(status.read_bytes()).get("ok") and target.exists():
            continue
        active=env.copy()
        if name.endswith("-before"):
            active["PATH"]=os.environ["BASE_BIN"]+":"+env["PATH"]
        args=[sys.executable,"-u",str(HERE/(script+".py"))]+[str(target) if k=="@" else k for k in flags.split()]
        if name.startswith("parallel-") or name=="single-libraries":
            cores=2 if name=="single-libraries" else int(name.split("-")[1])
            mask=sorted(os.sched_getaffinity(0))[:cores]
            if len(mask)!=cores:
                raise ValueError("Not enough CPU cores")
            args=["taskset","-c",",".join(map(str,mask)),*args]
        start=time.monotonic()
        log=root/(name+".log")
        with log.open("wb") as out:
            result=subprocess.run(args,env=active,cwd=HERE.parent,stdout=out,stderr=subprocess.STDOUT)
        if result.returncode==0 and script in ("fault_ablation","fault_soak","http_benchmark","workload_benchmark"):
            directory=Path(log.read_text().splitlines()[0].split(": ",1)[1])
            src={"fault_ablation":"fault-ablation.json","fault_soak":"summary.json",
                 "http_benchmark":"results.json","workload_benchmark":"workload-results.json"}[script]
            shutil.copyfile(directory/src,target)
        if not flags and result.returncode==0:
            text=log.read_text()
            try:
                target.write_text(json.dumps(json.loads(text)))
            except ValueError:
                target.write_text(json.dumps({"verified":True,"report":text[-1600:]}))
        receipt=dict(dataset=VERSION,name=name,script=script,args=flags,seconds=round(time.monotonic()-start,2),
                     ok=result.returncode==0 and target.exists(),
                     server=hashlib.sha256(Path(shutil.which("afserver",path=active["PATH"])).read_bytes()).hexdigest())
        status.write_text(json.dumps(receipt))
        print(name,receipt["ok"],receipt["seconds"],flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("output",type=Path)
    p.add_argument("lane",choices=["dispatch","compute","routing","correctness","gpu","system"])
    p.add_argument("--only",nargs="+")
    options=p.parse_args()
    options.output.mkdir(parents=True,exist_ok=True)
    with (options.output/(options.lane+".lock")).open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        run(options)
