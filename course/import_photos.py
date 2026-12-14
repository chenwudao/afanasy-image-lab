"""Build a reproducible supplement from TensorFlow's flower_photos.tgz, preserving JPEG bytes."""
import argparse
import hashlib
import json
import tarfile
import tempfile
import shutil
import gzip
from pathlib import Path

import cv2
import numpy as np

from photo_set import ROOT, manifest

URL="https://storage.googleapis.com/download.tensorflow.org/example_images/flower_photos.tgz"


def signature(image):
    thumb=cv2.resize(cv2.cvtColor(image,cv2.COLOR_BGR2GRAY),(32,32),interpolation=cv2.INTER_AREA)
    freq=cv2.dct(thumb.astype(np.float32))[:8,:8]
    return int.from_bytes(np.packbits(freq>np.median(freq)).tobytes(),"big")


def build(path):
    with tempfile.TemporaryFile() as file:
        with gzip.open(path,"rb") as compressed:
            shutil.copyfileobj(compressed,file)
        file.seek(0)
        select(file)


def select(file):
    directory=ROOT/"flowers"
    directory.mkdir(exist_ok=True)
    seen=[]
    people=set()
    rows=[]
    for r in manifest()["photos"]:
        seen.append(signature(cv2.imread(str(ROOT/r["name"]))))
    with tarfile.open(fileobj=file,mode="r:") as tar:
        entries={}
        for raw in tar.extractfile("flower_photos/LICENSE.txt").read().decode().splitlines():
            if " CC-BY by " in raw and " - https://" in raw:
                key,credit=raw.split(" CC-BY by ",1)
                author,url=credit.rsplit(" - ",1)
                entries[key]=(author,url)
        for category,number in zip(("daisy","dandelion","roses","sunflowers","tulips"),(20,19,19,19,19)):
            for key in sorted(entries):
                if not key.startswith(category+"/"):
                    continue
                author,url=entries[key]
                if author in people or not key.endswith(".jpg"):
                    continue
                raw=tar.extractfile("flower_photos/"+key).read()
                image=cv2.imdecode(np.frombuffer(raw,np.uint8),1)
                h,w=image.shape[:2]
                if min(w,h)<220:
                    continue
                sig=signature(image)
                if any((sig^prior).bit_count()<12 for prior in seen):
                    continue
                seen.append(sig)
                people.add(author)
                name="flowers/"+category+"-"+Path(key).name
                (ROOT/name).write_bytes(raw)
                rows.append(dict(name=name,source=key,category=category,credit=author,url=url,
                    license="https://creativecommons.org/licenses/by/2.0/",width=w,height=h,
                    sha256=hashlib.sha256(raw).hexdigest()))
                number-=1
                if number==0:break
            if number:raise ValueError("Insufficient distinct photos: "+category)
    if len({r["url"] for r in rows})!=96:raise ValueError("Repeated source")
    (directory/"credits.json").write_text(json.dumps(dict(archive=URL,photos=rows),ensure_ascii=False,indent=2)+"\n")
    print(len(rows),"distinct JPEGs with credits")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("archive")
    build(p.parse_args().archive)
