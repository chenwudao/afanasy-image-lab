"""Fixed natural photo corpus for the current experiment generation."""
import hashlib
import json
from functools import lru_cache
from pathlib import Path
import cv2

ROOT=Path(__file__).resolve().parents[1]/"dataset"
PHOTOS=(23,19,3,5,7,1,2,4,6,8,9,10,11,12,13,14,15,16,17,18,20,21,22,24)
VERSION="Kodak24-v1"
EXTENDED="Natural120-v1"


@lru_cache(maxsize=1)
def supplement():
    return json.loads((ROOT/"flowers/credits.json").read_bytes())["photos"]


def expanded(index):
    if not 0 <= index < 120:
        raise ValueError("invalid sample")
    name=filename(index) if index<24 else supplement()[index-24]["name"]
    return name,(ROOT/name).read_bytes()


def expanded_manifest():
    if len(supplement())!=96:
        raise ValueError("Expected 96 additional photographs")
    rows=[]
    decoded=set()
    for i in range(120):
        name,data=expanded(i)
        meta={"name":name,"source":name,"collection":"Kodak"} if i<24 else dict(supplement()[i-24],collection="Flowers")
        image=cv2.imread(str(ROOT/name),cv2.IMREAD_COLOR)
        h,w=image.shape[:2]
        digest=hashlib.sha256(data).hexdigest()
        pixels=hashlib.sha256(image.tobytes()).hexdigest()
        if pixels in decoded or meta.get("sha256",digest)!=digest:
            raise ValueError("duplicate or modified photo: "+name)
        decoded.add(pixels)
        rows.append(dict(meta,width=w,height=h,sha256=digest,pixel_sha256=pixels))
    return dict(dataset=EXTENDED,photos=rows)


def filename(i):
    return f"kodim{PHOTOS[i%len(PHOTOS)]:02}.png"


@lru_cache(maxsize=24)
def source(i):
    path=ROOT/filename(i)
    image=cv2.imread(str(path),cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(str(path))
    return image


def photo(i,width,height):
    i %= 120
    original=source(i) if i<24 else cv2.imread(str(ROOT/supplement()[i-24]["name"]))
    h,w=original.shape[:2]
    cw,ch=min(w,max(1,h*width//height)),min(h,max(1,w*height//width))
    x,y=(w-cw)//2,(h-ch)//2
    return cv2.resize(original[y:y+ch,x:x+cw],(width,height),
                      interpolation=cv2.INTER_AREA if cw>=width else cv2.INTER_CUBIC)


def manifest():
    rows=[]
    for i in range(len(PHOTOS)):
        h,w=source(i).shape[:2]
        rows.append(dict(name=filename(i),width=w,height=h,
                         sha256=hashlib.sha256((ROOT/filename(i)).read_bytes()).hexdigest()))
    return {"dataset":VERSION,"photos":rows}


if __name__=="__main__":
    print(json.dumps(manifest(),indent=2))
