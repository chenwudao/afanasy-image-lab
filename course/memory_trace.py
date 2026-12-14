"""Exercise real inode caches and measure demand paging on a private anonymous map."""

import argparse
import json
import mmap
import os
from pathlib import Path
import resource
import subprocess
import tempfile
import zlib


def virtual_memory():
    page_size = os.sysconf("SC_PAGE_SIZE")
    pages = 4096

    def snapshot(stage):
        values = {}
        for line in Path("/proc/self/status").read_text().splitlines():
            name, _, value = line.partition(":")
            if name in ("VmSize", "VmRSS", "VmSwap"):
                values[name] = int(value.split()[0])
        usage = resource.getrusage(resource.RUSAGE_SELF)
        return dict(stage=stage, minor=usage.ru_minflt, major=usage.ru_majflt, **values)

    records = [snapshot("before")]
    with mmap.mmap(-1, page_size * pages, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS) as region:
        if hasattr(mmap, "MADV_NOHUGEPAGE"):
            region.madvise(mmap.MADV_NOHUGEPAGE)
        records.append(snapshot("mapped"))
        for end in (pages // 2, pages):
            for i in range(end):
                region[i * page_size] = 1
            records.append(snapshot(f"written-{end}"))
        region.madvise(mmap.MADV_DONTNEED)
        records.append(snapshot("discarded"))
        assert all(region[i * page_size] == 0 for i in range(pages))
        records.append(snapshot("read-again"))
    records.append(snapshot("unmapped"))
    return dict(page_bytes=page_size, pages=pages, unit="KiB", samples=records)


def cache_trials():
    traces = ["AABACABACABDDDCA", "ABCABDABCDABABAC", "ABCDABCDABCDABCD"]
    results = []
    with tempfile.TemporaryDirectory() as folder:
        env = dict(os.environ, IMAGE_LAB_ROOT=folder)
        subprocess.run(["af-image-fs", "init", "32"], env=env, check=True)
        from photo_set import expanded
        blocks={ch:expanded(i)[1][:4092] for ch,i in zip("ABCD",(0,24,63,101))}
        for ch in "ABCD":
            subprocess.run(["af-image-fs", "put", "/" + ch], input=blocks[ch], env=env, check=True)
        for trace in traces:
            for policy in ("lru", "fifo", "clock"):
                for capacity in (0, 1, 2, 3, 4):
                    env.update(IMAGE_LAB_CACHE_POLICY=policy, IMAGE_LAB_CACHE_BLOCKS=str(capacity))
                    result = json.loads(
                        subprocess.check_output(
                            ["af-image-fs", "trace", *["/" + c for c in trace]], env=env
                        )
                    )
                    assert result["crc32"] == zlib.crc32(b"".join(blocks[ch] for ch in trace))
                    assert result["hits"] + result["data_preads"] == len(trace)
                    results.append(dict(trace=trace, policy=policy, **result))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = dict(virtual=virtual_memory(), cache=cache_trials())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2))
    print(data["virtual"])
    for row in data["cache"]:
        if row["capacity"] in (2, 3):
            print(row["trace"], row["policy"], row["capacity"], row["hits"])
