"""Focus stacking that starts from the same place every time.

    plan = plan_stack(near=find_focus(cam, *a), far=find_focus(cam, *b), step=25)
    run_stack(cam, r"c:\\images\\run1", "shot_0", **plan)        -> shot_0_f01.nef ... and shot_0.json

Focus positions are drive steps from the lens's near end stop. Every stack goes to the end stop, then out to the start in
one move, then only further out, so errors can't add up from one stack to the next.
"""
import json
import math
import os
import time
from datetime import datetime

import cv2
import numpy as np

from . import nef
from .camera import CameraError, CameraRestarted

SETTINGS = ("ShutterSpeed", "Aperture", "Sensitivity", "WBMode", "WBTuneColorTempEx", "CompressionLevel", "Compress RAW Ex", "Lens Information")

# Each separate move ends about this many steps short (measured: AF-S 60mm f/2.8G on FTZ). Only matters when many small
# moves are added up, as find_focus does.
SHORT_PER_MOVE = 2


class Cancelled(CameraError):
    pass


def sharpness(gray):
    """Fine detail relative to brightness."""
    g = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), 1)
    return float(cv2.Laplacian(g, cv2.CV_32F).var() / (g.mean() + 1) ** 2 * 1e4)


def _peak(curve):
    """Where a curve is highest, as a fractional index. None if it's at either end: the real peak may lie beyond."""
    k = int(np.argmax(curve))
    if not 0 < k < len(curve) - 1:
        return None
    a, b, c = (math.log(max(v, 1e-9)) for v in curve[k - 1:k + 2])
    d = a - 2 * b + c
    return k + (0.5 * (a - c) / d if d < 0 else 0)


def _look(cam):
    """How sharp the middle of the live view picture is."""
    img = cv2.imdecode(np.frombuffer(cam.live_frame(settle=0.12).jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
    h, w = img.shape
    return sharpness(img[h // 4:3 * h // 4, w // 4:3 * w // 4])


def _sweep(cam, first, step, count):
    """From the end stop out to `first` in one move, then outward in small moves until just past the sharpest point.
    Returns its position, or None if there was no clear peak."""
    cam.home_focus()
    if first:
        cam.move_focus("far", first)
    curve = [_look(cam)]
    for _ in range(count):
        cam.move_focus("far", step)
        curve.append(_look(cam))
        best = int(np.argmax(curve))
        if len(curve) - best > 2 and curve[best] > 4 * max(curve[-1], min(curve)):
            break
    k = _peak(curve)
    if k is None or max(curve) < 3 * min(curve):
        return None
    return first + k * (step - SHORT_PER_MOVE)


def find_focus(cam, x, y, around=None):
    """Where the subject at a point of the live view (camera coordinates) is sharpest, in steps from the near end stop.

    around: a position measured before on the same subject. It saves the lens a lot of work: about 12 moves instead of 30,
    and no autofocus. If the point isn't near it, the full search is done after all."""
    if not cam._live:
        cam.start_live_view()
    sizes = cam.choices("LiveViewZoomArea")
    before, sizes = sizes["index"], sizes["choices"]
    try:
        if around is not None:
            cam.command("set", "ContrastAFArea", f"{int(x)},{int(y)}")
            cam.set("LiveViewZoomArea", sizes.index(640))
            p = _sweep(cam, max(0, int(around) - 150), 20, 18)
            if p is not None:
                return round(p)
            cam.set("LiveViewZoomArea", before)
        if not cam.autofocus_at(x, y)["focused"]:
            raise CameraError(f"could not focus at {x}, {y}: choose a spot with more detail, or add light")
        cam.set("LiveViewZoomArea", sizes.index(640))
        away = 0                                        # how far out autofocus left the lens, to within one move
        while not cam.move_focus("near", 300):
            away += 300
            if away > 60000:
                raise CameraError("the near end stop was not found")
        p = _sweep(cam, max(0, away - 60), 20, 24)
        if p is None:
            raise CameraError(f"no clear sharpest point at {x}, {y}: choose a spot with more detail")
        return round(p)
    finally:
        cam.set("LiveViewZoomArea", before)


def plan_stack(near, far, step, extra=2):
    """Start and number of slices to cover near..far (steps from the end stop), with `extra` slices beyond each end."""
    near, far = sorted((near, far))
    return {"start": max(0, int(round(near - extra * step))), "step": int(step), "slices": math.ceil((far - near) / step) + 1 + 2 * extra}


def run_stack(cam, folder, name, start, step, slices, settle_ms=300, tries=3, on_progress=None, cancel=None, notes=None):
    """Takes one focus stack, nearest slice first. cancel: a threading.Event, looked at between slices.

    If the SDK fails during the stack, the slices taken so far go to folder/incomplete and the stack is taken again from
    the beginning. Returns what is also saved as folder/name.json."""
    if step < 1 or slices < 2 or start < 0 or settle_ms < 0:
        raise ValueError("a stack needs a start of 0 or more, a step of 1 or more, and at least 2 slices")
    folder = os.path.abspath(folder)
    names = [f"{name}_f{i:0{max(2, len(str(slices)))}d}" for i in range(1, slices + 1)]
    have = {os.path.splitext(f)[0].lower() for f in (os.listdir(folder) if os.path.isdir(folder) else ())}
    if have & {n.lower() for n in names + [name]}:
        raise FileExistsError(f"{folder} already has pictures called {name}")
    if not cam._live:
        cam.start_live_view()                           # the camera moves the focus only in live view
    say = on_progress or (lambda done, total, text: None)
    t0, failed = time.time(), []
    for attempt in range(1, tries + 1):
        files = []
        try:
            say(0, slices, "going to the start")
            cam.home_focus()
            if start:
                cam.move_focus("far", start)
            for i, n in enumerate(names):
                if cancel is not None and cancel.is_set():
                    raise Cancelled("the stack was cancelled")
                if i and cam.move_focus("far", step):
                    raise CameraError(f"the lens reached the end of its travel before slice {i + 1}")
                time.sleep(settle_ms / 1000)
                files.append(cam.capture(folder, n))
                say(i + 1, slices, f"slice {i + 1} of {slices}")
            break
        except CameraError as e:
            _set_aside(folder, name, attempt, files)
            if not isinstance(e, CameraRestarted) or attempt == tries:
                raise
            failed.append(str(e))
            say(0, slices, "the SDK failed: taking the stack again")
    info = {"name": name, "taken": datetime.now().isoformat(timespec="seconds"), "start": start, "step": step, "slices": slices,
            "settle_ms": settle_ms, "seconds": round(time.time() - t0, 1), "failures": failed,
            "settings": {n: cam.label(n) for n in SETTINGS},
            "files": [{"file": os.path.basename(f["path"]), "focus": start + i * step, **{k: f[k] for k in ("width", "height", "bits", "bytes") if k in f}}
                      for i, f in enumerate(files)]}
    if notes:
        info["notes"] = notes
    with open(os.path.join(folder, name + ".json"), "x", encoding="utf-8") as o:
        json.dump(info, o, indent=1)
    return {**info, "folder": folder}


def _set_aside(folder, name, attempt, files):
    """Moves the slices of an unfinished stack, and anything that was still arriving, out of the way."""
    left = [f["path"] for f in files]
    if os.path.isdir(folder):
        left += [os.path.join(folder, d) for d in os.listdir(folder) if d.startswith(f".incoming-{os.getpid()}-")]
    if not left:
        return
    k = attempt
    while os.path.exists(to := os.path.join(folder, "incomplete", f"{name}_try{k}")):
        k += 1
    os.makedirs(to)
    for p in left:
        os.rename(p, os.path.join(to, os.path.basename(p).lstrip(".")))


def check_stack(stack, points, size=400):
    """For each point (camera coordinates), which slice is sharpest there. Slices count from 1; None means the sharpest
    one is the first or last, so the stack may not reach that point."""
    curves = [[] for _ in points]
    for f in stack["files"]:
        img = cv2.imdecode(np.frombuffer(nef.preview(os.path.join(stack["folder"], f["file"])), np.uint8),
                           cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION)
        s = img.shape[1] / 6048
        for c, (x, y) in zip(curves, points):
            r = int(size * s / 2)
            px, py = int(x * s), int(y * s)
            c.append(sharpness(img[max(0, py - r):py + r, max(0, px - r):px + r]))
    out = []
    for c in curves:
        k = _peak(c)
        out.append({"slice": None if k is None else round(k + 1, 2), "curve": [round(v, 2) for v in c]})
    return out
