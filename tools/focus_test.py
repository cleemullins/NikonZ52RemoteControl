"""How precisely does the lens return to the same focus?     python tools/focus_test.py X Y [--shutter 1/200]

X Y is a point with fine detail, in the camera's coordinates (the viewer shows them when you click). The camera and the
subject must not move. Focus is measured in the zoomed live view: step through the sharpest point, fit a curve, and note
where the peak is. The lens moves; no pictures are taken. Results go to .local/focus-tests.
"""
import argparse
import json
import os
import random
import sys
import time
from datetime import datetime

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nikcontrol.camera import LOCAL, Camera, CameraError, CameraRestarted  # noqa: E402

FINE, HALF = 10, 80             # the fine pass: every 10 steps, from 80 before the expected peak to 80 after


class Rig:
    def __init__(self, cam):
        self.cam = cam

    def sharpness(self):
        f = self.cam.live_frame(settle=0.12)
        g = cv2.imdecode(np.frombuffer(f.jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
        h, w = g.shape
        g = cv2.GaussianBlur(g[h // 4:3 * h // 4, w // 4:3 * w // 4].astype(np.float32), (0, 0), 1)
        return float(cv2.Laplacian(g, cv2.CV_32F).var() / (g.mean() + 1) ** 2 * 1e4)

    def move(self, way, steps):
        return self.cam.command("focus", way, steps, timeout=30)["end"]

    def home(self, size=500):
        t = time.time()
        for _ in range(200):
            if self.move("near", size):
                return time.time() - t
        raise CameraError("the near end stop was not found")

    def out(self, steps, size=500):
        while steps > 0:
            n = min(size, steps)
            self.move("far", n)
            steps -= n

    def peak(self):
        """Steps outward through the peak; returns its distance from where this pass started, in steps."""
        s = [self.sharpness()]
        for _ in range(2 * HALF // FINE):
            self.move("far", FINE)
            s.append(self.sharpness())
        k = int(np.argmax(s))
        if not 0 < k < len(s) - 1:
            return None, s
        a, b, c = np.log(s[k - 1]), np.log(s[k]), np.log(s[k + 1])
        return (k + 0.5 * (a - c) / (a - 2 * b + c)) * FINE, s


def stats(v):
    v = [x for x in v if x is not None]
    return {"n": len(v), "mean": round(float(np.mean(v)), 1), "sd": round(float(np.std(v, ddof=1)), 2),
            "range": round(max(v) - min(v), 1)} if len(v) > 1 else {"n": len(v)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)
    p.add_argument("--shutter")
    p.add_argument("--runs", type=int, default=15)
    a = p.parse_args()
    cam = Camera(on_status=print)
    cam.open()
    rig, res, orig = Rig(cam), {}, {}
    try:
        for n in ("ShutterSpeed",):
            orig[n] = cam.get(n)["index"]
        cam.start_live_view()
        if a.shutter:
            cam.set("ShutterSpeed", cam.choices("ShutterSpeed")["choices"].index(a.shutter))
        if not cam.autofocus_at(a.x, a.y)["focused"]:
            raise CameraError("autofocus failed at that point: choose one with more detail, or more light")
        cam.set("LiveViewZoomArea", cam.choices("LiveViewZoomArea")["choices"].index(1280))
        # where is the subject, in steps from the end stop?
        rig.home()
        coarse, pos = [], 0
        while pos < 20000:
            if rig.move("far", 50):
                break
            pos += 50
            coarse.append((rig.sharpness(), pos))
            if coarse[-1][1] - max(coarse)[1] > 500 and max(coarse)[0] > 20 * np.median([s for s, _ in coarse]):
                break
        target = max(coarse)[1]
        print(f"subject about {target} steps from the near end stop, counted in moves of 50")

        def again(job):
            """The SDK fails now and then: the camera comes back by itself, so do this measurement again."""
            for _ in range(5):
                try:
                    return job()
                except CameraRestarted as e:
                    print("  --", e)
            raise CameraError("too many failures")

        def locate(size):
            rig.home()
            rig.out(max(0, target - 500), size)
            s = []
            for _ in range(40):
                rig.move("far", 20)
                s.append(rig.sharpness())
            return max(0, target - 500) + 20 * (int(np.argmax(s)) + 1)

        def series(name, runs, size, before=lambda: None):
            around = again(lambda: locate(size))
            start = around - HALF

            def one():
                before()
                t = rig.home()
                rig.out(start, size)
                return rig.peak(), t

            for _ in range(runs):
                (off, s), t = again(one)
                at = None if off is None else start + off
                res.setdefault(name, []).append(at)
                res.setdefault(name + " curves", []).append([round(x, 2) for x in s])
                print(f"  peak at {at if at is None else round(at, 1)}  (end stop took {t:.1f} s)", flush=True)
            print("  =>", stats(res[name]), flush=True)
            return around

        def wander():
            rig.move(random.choice(("near", "far")), random.randint(100, 3000))

        print("A. end stop, then count out in moves of 500")
        target_500 = series("A moves of 500", a.runs, 500)
        print("B. the same, from a random place each time")
        series("B from anywhere", a.runs, 500, wander)
        print("C. other move sizes")
        for size, runs in ((32767, 6), (200, 4), (100, 4), (50, 4), (25, 3)):
            print(f" moves of {size}")
            series(f"C moves of {size}", runs, size)
        target = target_500
        print("E. no end stop: 8 x 25 steps out and 200 back, repeated (the old way)")
        rig.home()
        rig.out(target - 25)
        rig.sharpness()
        here = []
        for i in range(a.runs):
            s = []
            for _ in range(8):
                s.append(rig.sharpness())
                rig.move("far", 25)
            rig.move("near", 200)
            here.append([round(x, 2) for x in s])
            print(f"  run {i + 1}: sharpest at slice {int(np.argmax(s)) + 1}  {[round(x, 1) for x in s]}", flush=True)
        res["E curves"] = here
        # how far did E drift? find the subject from where E ended, going out only
        rig.move("near", 100)
        off, _ = rig.peak()
        res["E drift"] = None if off is None else round(125 - off, 1)
        print("  drift after", a.runs, "runs:", res["E drift"], "steps further out" if (res["E drift"] or 0) > 0 else "steps nearer")
        print(f"SDK failures: {len(cam.failures)}, live view stalls: {cam.stalls}")
        for k in [k for k in res if "curves" not in k and isinstance(res[k], list)]:
            print(k, stats(res[k]))
    finally:
        for n, i in {**orig, "LiveViewZoomArea": 0}.items():
            try:
                cam.set(n, i)
            except CameraError as e:
                print(f"could not restore {n}: {e}")
        cam.close()
        folder = os.path.join(LOCAL, "focus-tests")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, datetime.now().strftime("%Y-%m-%dT%H-%M-%S") + ".json"), "w") as f:
            json.dump(res, f)


if __name__ == "__main__":
    main()
