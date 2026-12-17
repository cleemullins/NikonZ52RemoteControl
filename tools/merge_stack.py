"""Merges a focus stack into one sharp picture: a simple example, not a replacement for dedicated stacking software.

    python tools/merge_stack.py c:\\images\\run1\\stack_001.json            -> stack_001_merged.jpg next to it
    python tools/merge_stack.py STACK.json --area 3900 1150 1760 1200      only this part: x y width height

It works on the camera's full-size 8-bit JPEG previews inside the NEF files, so it's quick, but has less tonal range
than the raw data.
"""
import argparse
import json
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nikcontrol import nef  # noqa: E402

LEVELS = 6


def load(stack_json, area=None):
    folder = os.path.dirname(os.path.abspath(stack_json))
    with open(stack_json, encoding="utf-8") as f:
        stack = json.load(f)
    out = []
    for s in stack["files"]:
        img = cv2.imdecode(np.frombuffer(nef.preview(os.path.join(folder, s["file"])), np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
        if area:
            x, y, w, h = area
            img = img[y:y + h, x:x + w]
        out.append(img)
    return stack, out


def align(images):
    """Focusing changes the magnification slightly. Each slice is lined up with the middle one, starting from its neighbour."""
    small = min(1.0, 1600 / max(images[0].shape))
    grey = [cv2.GaussianBlur(cv2.cvtColor(cv2.resize(i, None, fx=small, fy=small, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY), (0, 0), 3).astype(np.float32) / 255
            for i in images]
    mid, out = len(images) // 2, list(images)
    for order in (range(mid + 1, len(images)), range(mid - 1, -1, -1)):
        warp = np.eye(2, 3, dtype=np.float32)
        for k in order:
            try:
                _, warp = cv2.findTransformECC(grey[mid], grey[k], warp.copy(), cv2.MOTION_AFFINE, (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 200, 1e-6), None, 5)
            except cv2.error:
                print(f"slice {k + 1}: could not be lined up by itself; using its neighbour's position")
            full = warp.copy()
            full[:, 2] /= small
            h, w = images[k].shape[:2]
            out[k] = cv2.warpAffine(images[k], full, (w, h), flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
    return out


def pyramid(img):
    g = [img.astype(np.float32)]
    for _ in range(LEVELS):
        g.append(cv2.pyrDown(g[-1]))
    return [g[i] - cv2.pyrUp(g[i + 1], dstsize=g[i].shape[1::-1]) for i in range(LEVELS)] + [g[-1]]


def merge(images):
    """At every scale of detail, takes mostly the slice that has the strongest detail there."""
    pyramids, detail = [pyramid(i) for i in images], []
    for level in range(LEVELS):
        strength = np.stack([cv2.GaussianBlur(np.abs(p[level]).sum(axis=2), (0, 0), 2.5) for p in pyramids]) ** 6
        strength /= strength.sum(axis=0) + 1e-12
        detail.append(sum(w[..., None] * p[level] for w, p in zip(strength, pyramids)))
    out = np.mean([p[LEVELS] for p in pyramids], axis=0)
    for level in range(LEVELS - 1, -1, -1):
        out = cv2.pyrUp(out, dstsize=detail[level].shape[1::-1]) + detail[level]
    return np.clip(out, 0, 255).astype(np.uint8)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("stack", help="the stack's .json file")
    p.add_argument("--area", type=int, nargs=4, metavar=("X", "Y", "W", "H"))
    p.add_argument("--out")
    a = p.parse_args()
    stack, images = load(a.stack, a.area)
    out = a.out or os.path.splitext(a.stack)[0] + "_merged.jpg"
    if os.path.exists(out):
        sys.exit(f"{out} already exists")
    cv2.imencode(".jpg", merge(align(images)), [cv2.IMWRITE_JPEG_QUALITY, 93])[1].tofile(out)
    print(f"merged {len(images)} slices of {stack['name']} into {out}")


if __name__ == "__main__":
    main()
