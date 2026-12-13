"""Compare exported PNG pixels to a whole-image serial reference."""
import cv2
import numpy as np

from image_store import names, read
from image_job import export_png, submit_image


def serial_reference(decoded, operation):
    if operation == "invert":
        return 255 - decoded
    if operation == "median":
        padded = np.pad(decoded, ((1, 1), (1, 1), (0, 0)), mode='edge')
        return cv2.medianBlur(padded, 3)[1:-1, 1:-1]
    if operation == "gaussian":
        k = np.array([1, 4, 6, 4, 1], np.float64)
        # Explicit padding keeps singleton axes valid on OpenCV 4.5.x.
        padded = np.pad(decoded, ((2,2),(2,2),(0,0)), mode="edge")
        sums = cv2.sepFilter2D(padded, cv2.CV_64F, k.reshape(5, 1), k.reshape(5, 1))[2:-2,2:-2]
        return ((sums + 128) // 256).astype(np.uint8)
    b, g, r = decoded.astype(np.uint32).transpose(2, 0, 1)
    gray = ((77*r + 150*g + 29*b + 128)//256).astype(np.uint8)
    if operation == "sobel":
        gray = np.pad(gray, 1, mode='edge')
        gx = cv2.Sobel(gray, cv2.CV_16S, 1, 0, borderType=cv2.BORDER_REPLICATE)
        gy = cv2.Sobel(gray, cv2.CV_16S, 0, 1, borderType=cv2.BORDER_REPLICATE)
        gray = np.minimum(255, np.abs(gx)+np.abs(gy)).astype(np.uint8)[1:-1, 1:-1]
    elif operation != "gray":
        raise ValueError(f"unsupported reference operation: {operation}")
    return np.repeat(gray[:, :, None], 3, axis=2)


def check_images(runtime, until, done, operations=("gray", "invert")):
    width, height = 130, 150
    y, x = np.indices((height, width))
    pattern = np.stack(((13*x+7*y)%256, (x*x+19*y)%256, (x+3*y*y)%256), axis=-1).astype(np.uint8)
    jobs = []
    for suffix in ("png", "jpg"):
        source = runtime / f"source.{suffix}"
        assert cv2.imwrite(str(source), pattern)
        decoded = cv2.imread(str(source), cv2.IMREAD_COLOR)
        for operation in operations:
            job, directory = submit_image(source, operation)
            jobs.append((job, directory, decoded, suffix, operation))
    for job, directory, decoded, suffix, operation in jobs:
        until(f"{suffix} {operation} completion", lambda: done(job), 160)
        assert sum(n.startswith("tile-") and n.endswith(".rgb") for n in names(directory)) == 9
        assert len(read(directory, "tile-8.rgb")) == 2*22*3
        assert read(directory, f"original.{suffix}") == (runtime / f"source.{suffix}").read_bytes()
        # Reference traverses the complete decoded input, independently of tile geometry.
        expected = serial_reference(decoded, operation)
        output = export_png(directory, runtime / f"{suffix}-{operation}.png")
        actual = cv2.imread(str(output), cv2.IMREAD_UNCHANGED)
        assert actual.shape == (height, width, 3) and actual.dtype == np.uint8
        differences = np.count_nonzero(np.any(actual != expected, axis=2))
        print(f"{suffix} {operation}: 9 tiles, last 2x22, {differences}/{width*height} differing pixels")
        assert differences == 0
    return [(job, directory, runtime / f"{suffix}-{operation}.png")
            for job, directory, _, suffix, operation in jobs]
