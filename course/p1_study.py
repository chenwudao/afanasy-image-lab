"""CPU-only, one image at a time, disjoint calibration and evaluation sources."""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import random
import threading
from pathlib import Path

import cv2
import numpy as np

from filter_benchmark import benchmark_cluster
from image_acceptance import serial_reference
from memory_acceptance import ports
from single_profile import measure

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "photo": ("dataset/kodim23.png", "dataset/kodim05.png", "dataset/kodim19.png"),
    "document": ("page1.png", "page2.png", "page3.png"),
    "screen": (
        "docs/afanasy/images/afwatch_jobs.png",
        "docs/afanasy/images/afwatch_farm.png",
        "docs/afanasy/images/afwatch_users.png",
    ),
}
SIZES = ((512, 1152, 1792), (576, 1216, 1856), (640, 1280, 1920))
OPS = {"photo": ("invert", "gaussian"), "document": ("invert", "sobel"), "screen": ("invert", "median")}


def inputs(folder, validation):
    for kind, pair in SOURCES.items():
        source = pair[int(validation)]
        path = (folder if kind == "document" else ROOT) / source
        img = cv2.imread(str(path), 1)
        if img is None:
            raise ValueError(str(path))
        for size in SIZES[int(validation)]:
            h, w = img.shape[:2]
            scale = size / max(h, w)
            resized = cv2.resize(
                img,
                (round(w * scale), round(h * scale)),
                interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC,
            )
            ext = ".jpg" if kind == "photo" else ".png"
            payload = cv2.imencode(ext, resized)[1].tobytes()
            decoded = cv2.imdecode(np.frombuffer(payload, np.uint8), 1)
            for op in OPS[kind]:
                row = dict(
                    kind=kind,
                    source=source,
                    source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    size=size,
                    w=decoded.shape[1],
                    h=decoded.shape[0],
                    op=op,
                    encoded=len(payload),
                    sha256=hashlib.sha256(payload).hexdigest(),
                )
                yield payload, serial_reference(decoded, op), row


@contextmanager
def peak(cg):
    stop = threading.Event()
    values = []

    def observe():
        while True:
            values.append(int((cg / "memory.current").read_text()))
            if stop.wait(0.02):
                return

    thread = threading.Thread(target=observe)
    thread.start()
    try:
        yield values
    finally:
        stop.set()
        thread.join()


def run(args):
    cases = list(inputs(args.pages, 2 if args.paired else args.validation))
    if args.paired:
        os.environ["TILEFLOW_STUDY"] = "paired"
        args.validation = True
    cfg = ports()
    cfg.workers = args.workers
    rows = []
    for side in args.sides:
        cfg.side = side
        flags = ["--compute", args.compute]
        if args.validation:
            flags += ["--route", "auto", "--no-online", "--pipeline", "legacy"]
        with benchmark_cluster(
            cfg, "cpu", False, memory_limit="768M", launcher_args=flags, profile=True
        ) as cluster:
            root, client, cg, mask, url, _ = cluster
            switch = root / "study-control"
            switch.write_text("full")
            # Load modules and reserve the first CPU child outside timed measurements.
            measure(cluster, (80, 60, "invert"))
            for rep in range(args.rounds):
                controls = (
                    ["full", "no-side", "no-slots", "no-reuse", "heuristic"] if args.paired else ["full"]
                )
                sequence = [(g, k) for g in args.goals for k in controls]
                random.Random(args.workers + rep).shuffle(sequence)
                for goal, control in sequence:
                    switch.write_text(control)
                    if args.validation:
                        client.post(url + "route-goal", json={"goal": goal}, timeout=5).raise_for_status()
                    order = cases.copy()
                    random.Random(763 + rep).shuffle(order)
                    for payload, expected, info in order:
                        with peak(cg) as samples:
                            trial = measure(
                                cluster, (info["w"], info["h"], info["op"]), (payload, expected, info)
                            )
                        trial.update(
                            workers=args.workers,
                            goal=goal,
                            compute=args.compute,
                            rep=rep,
                            control=control,
                            sampled_mib=max(samples) / 2**20,
                            max_redo=min(trial["side"], trial["w"]) * min(trial["side"], trial["h"]),
                        )
                        rows.append(trial)
                        args.output.write_text(json.dumps(rows))
                    print(side, goal, control, rep, len(rows), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("output", type=Path)
    p.add_argument("workers", type=int, choices=(1, 2, 4, 8))
    p.add_argument("compute")
    p.add_argument("--pages", type=Path, default=ROOT / "course-runtime/p1")
    p.add_argument("--sides", nargs="+", type=int, default=[2048, 1024, 512])
    p.add_argument("--rounds", type=int, default=2)
    p.add_argument("--goals", nargs="+", default=["fixed"])
    p.add_argument("--validation", action="store_true")
    p.add_argument("--paired", action="store_true")
    run(p.parse_args())
