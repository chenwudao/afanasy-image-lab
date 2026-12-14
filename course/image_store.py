"""Python callers share the same locked C++ inode implementation as afserver."""
import os
from pathlib import Path
import subprocess


def fs(*args, data=None, root=None, metrics=True):
    environment = None if root is None else dict(os.environ, IMAGE_LAB_ROOT=str(root))
    if not metrics:
        environment = dict(environment if environment is not None else os.environ, IMAGE_LAB_STORAGE_METRICS="0")
    return subprocess.run(["af-image-fs", *map(str, args)], input=data,
                          stdout=subprocess.PIPE, check=True, env=environment).stdout


def entry(directory, name):
    return "/" + Path(directory).name + "/" + name


def read(directory, name, *, root=None):
    return fs("read", entry(directory, name), root=root)


def names(directory, *, root=None):
    return fs("list", "/" + Path(directory).name, root=root).decode().splitlines()


def stream_file(key, name, target, *, root=None):
    environment = dict(os.environ, IMAGE_LAB_ROOT=str(root)) if root else None
    subprocess.run(["af-image-fs","read",entry(key,name)],stdout=target,env=environment,check=True)
