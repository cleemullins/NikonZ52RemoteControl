"""Everything the app can do, in one place: the MCP server and the live view window both use this.

One operation at a time may move the focus, take pictures or change settings. Looking at the state and at live view is
always possible. Long jobs run on a thread of their own, so they carry on when the caller goes away.
"""
import contextlib
import json
import os
import re
import threading
import time
from datetime import datetime

import cv2
import numpy as np

from . import nef
from .camera import LOCAL, Camera, CameraError, CameraRestarted
from .peaking import peaking
from .stack import Cancelled, check_stack, find_focus, plan_stack, run_stack, sharpness

CONFIG = os.path.join(LOCAL, "config.json")
PROFILES = os.path.join(LOCAL, "profiles")
FULL_W, FULL_H = 6048, 4032

RAW_KINDS = {0: "uncompressed", 1: "compressed", 2: "lossless", 3: "high efficiency *", 4: "high efficiency"}
AREAS = {0: "full", 3: "FX", 4: "DX", 8: "1:1", 9: "16:9"}
OFF_ON = {0: "off", 1: "on"}

# name here -> (the SDK's name, labels for its numbers, what it is)
SETTINGS = {
    "shutter": ("ShutterSpeed", None, "shutter speed, such as 1/100"),
    "aperture": ("Aperture", None, "f-number, such as 5.6. With a macro lens the available numbers shift with focus"),
    "iso": ("Sensitivity", None, "ISO, such as 100"),
    "auto_iso": ("ISO Control", OFF_ON, "let the camera change the ISO"),
    "white_balance": ("WBMode", None, "white balance mode; 'Color Temperature' uses color_temperature"),
    "color_temperature": ("WBTuneColorTempEx", None, "kelvin, used when white_balance is 'Color Temperature'"),
    "quality": ("CompressionLevel", None, "file type: RAW, JPEG, or both"),
    "raw_compression": ("Compress RAW Ex", RAW_KINDS, "RAW compression; some software can't open high efficiency files"),
    "image_area": ("CCD Data Mode", AREAS, "part of the sensor used; FX is full frame"),
    "jpeg_size": ("Image Size", None, "JPEG resolution; a RAW file always has the full resolution of image_area"),
    "save_to": ("Save Media", {0: "card", 1: "computer", 2: "both"}, "where pictures go"),
    "exposure_mode": ("Exposure Mode", {0: "P", 1: "A", 2: "S", 3: "M", 5: "Auto"}, "set by the dial on the camera"),
    "focus_mode": ("Focus Mode", {0: "MF", 1: "AF-S", 2: "AF-C", 3: "AF-A", 4: "AF-F"}, "set on the camera; focus control needs an AF mode"),
    "vibration_reduction": ("Vibration Reduction", {0: "off", 1: "normal", 2: "sport"}, "turn off on a tripod"),
    "silent_mode": ("Silent Mode", OFF_ON, "electronic shutter, no shutter vibration"),
}


class Busy(CameraError):
    pass


def config():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def pictures_folder(folder=None):
    """A folder for pictures: an absolute path as it is, anything else inside the configured pictures folder."""
    root = config().get("pictures") or os.path.join(os.path.expanduser("~"), "Pictures", "NikControl")
    return os.path.normpath(os.path.join(root, folder or f"{datetime.now():%Y-%m-%d}"))


class Job:
    def __init__(self, number, kind, total):
        self.id, self.kind, self.total = str(number), kind, total
        self.done, self.text, self.state, self.result, self.error = 0, "starting", "running", None, None
        self.cancel, self.finished, self.started, self.ended = threading.Event(), threading.Event(), time.time(), None

    def info(self):
        o = {"job": self.id, "kind": self.kind, "state": self.state, "done": self.done, "total": self.total, "message": self.text,
             "seconds": round((self.ended or time.time()) - self.started, 1)}
        if self.result is not None:
            o["result"] = self.result
        if self.error:
            o["error"] = self.error
        return o


class Service:
    def __init__(self, camera=None):
        self.message, self.notes = "not connected", []
        self.cam = camera or Camera(on_status=self._note)
        self._op, self._doing = threading.Lock(), None
        self.jobs = {}
        self._shown = None                              # the live view picture last given out: points refer to it
        self._near = None                               # the last focus position measured: the next one is probably close
        self.revision = 0                               # goes up when a setting may have changed, for the window

    def _note(self, text):
        self.message = text
        self.notes = self.notes[-199:] + [(datetime.now().isoformat(timespec="seconds"), text)]

    @contextlib.contextmanager
    def _operation(self, what):
        if not self._op.acquire(timeout=1.0):
            raise Busy(f"the camera is busy: {self._doing}")
        self._doing = what
        try:
            yield
        finally:
            self._doing = None
            self.revision += 1
            self._op.release()

    @staticmethod
    def _again(job):
        """For things that are safe to repeat: if the SDK fails, the camera is brought back and it's tried again."""
        for _ in range(2):
            try:
                return job()
            except CameraRestarted:
                pass
        return job()

    def _need(self):
        if not self.cam.is_open:
            raise CameraError("the camera is not connected: use connect first")

    # ------------------------------------------------------------ connection
    def connect(self):
        with self._operation("connecting"):
            d = self.cam.open()
        self._note(f"connected to {d['name']}")
        return self.state()

    def disconnect(self):
        with self._operation("disconnecting"):
            self.cam.close()
        self._shown = self._near = None
        self._note("disconnected")
        return {"connected": False}

    def restart(self):
        """For a camera that behaves oddly without reporting an error."""
        with self._operation("restarting the camera process"):
            self._need()
            live, wanted = self.cam.live, dict(self.cam._wanted)
            self.cam.close()
            self.cam.open()
            for n, v in wanted.items():
                self.cam.set(n, v)
            if live:
                self.cam.start_live_view()
        self._note("camera process restarted")
        return self.state()

    def state(self):
        o = {"connected": self.cam.is_open, "live_view": self.cam.live, "busy_with": self._doing, "message": self.message,
             "sdk_failures_since_start": len(self.cam.failures), "focus_moves_since_start": self.cam.focus_moves,
             "running_jobs": [j.info() for j in list(self.jobs.values()) if j.state == "running"]}
        if self.cam.is_open and not self._doing:
            def lab(n):
                return self._again(lambda: self.cam.label(n))
            o.update(camera=self.cam.device["name"], lens=lab("Lens Information"), battery_percent=lab("Battery Level"),
                     settings={k: self._read(k) for k in SETTINGS})
        return o

    # ------------------------------------------------------------ settings
    def _read(self, name, choices=False):
        sdk, labels, _ = SETTINGS[name]
        v = self._again(lambda: self.cam.choices(sdk))

        def name_of(x):
            return labels.get(int(x), x) if labels else _tidy(name, x)
        now = name_of(v["choices"][v["index"]] if "choices" in v else v["value"])
        if not choices:
            return now
        o = {"value": now}
        if "choices" in v:
            o["choices"] = [name_of(x) for x in v["choices"]]
        elif v["type"] == "range":
            o["min"], o["max"] = v["min"], v["max"]
        elif labels:
            o["choices"] = list(labels.values())
        return o

    def get_settings(self, names=None):
        self._need()
        unknown = set(names or ()) - set(SETTINGS)
        if unknown:
            raise CameraError(f"unknown settings: {', '.join(sorted(unknown))}. There are: {', '.join(SETTINGS)}")
        return {n: {**self._read(n, True), "about": SETTINGS[n][2]} for n in (names or SETTINGS)}

    def _write(self, name, value):
        if name not in SETTINGS:
            raise CameraError(f"unknown setting {name}. There are: {', '.join(SETTINGS)}")
        sdk, labels, _ = SETTINGS[name]
        text = ("on" if value else "off") if isinstance(value, bool) else f"{value:g}" if isinstance(value, float) else str(value).strip()
        if name == "aperture":
            text = re.sub(r"^[fF]/?", "", text)
        v = self._again(lambda: self.cam.choices(sdk))
        if "choices" in v:
            shown = [str(labels.get(x, x) if labels else _tidy(name, x)) for x in v["choices"]]
            at = [i for i, s in enumerate(shown) if s.lower() == text.lower()]
            if not at:
                raise CameraError(f"{name} can't be {value} now. Choices: {', '.join(shown)}")
            send = v["choices"][at[0]] if isinstance(v["choices"][at[0]], str) else at[0]
        elif labels:
            at = [k for k, s in labels.items() if s.lower() == text.lower()]
            if not at:
                raise CameraError(f"{name} can't be {value}. Choices: {', '.join(labels.values())}")
            send = at[0]
        else:
            try:
                send = float(text)
            except ValueError:
                raise CameraError(f"{name} must be a number") from None
            if v["type"] == "range" and not v["min"] <= send <= v["max"]:
                raise CameraError(f"{name} must be {v['min']:g} to {v['max']:g}")
            send = int(send) if send == int(send) else send
        try:
            self._again(lambda: self.cam.set(sdk, send))
        except CameraError as e:
            raise CameraError(f"could not set {name} to {value}: {e}") from e

    def set_settings(self, values):
        """In the order given. Stops at the first one that fails, and says which were set."""
        self._need()
        with self._operation("changing settings"):
            done = []
            for n, v in values.items():
                try:
                    self._write(n, v)
                except CameraError as e:
                    raise CameraError(f"{e}" + (f" (already set: {', '.join(done)})" if done else "")) from e
                done.append(n)
            return {n: self._read(n) for n in values}

    def all_settings(self, search=""):
        """Every setting the camera has, by the SDK's own names."""
        self._need()

        def plain(s):
            return re.sub(r"\W", "", s).lower()
        return [{"name": c["name"], "can_set": bool(c["ops"] & 4), "can_read": bool(c["ops"] & 2)}
                for c in self._again(self.cam.settings) if plain(search) in plain(c["name"])]

    def sdk_setting(self, name, value=None):
        """Reads or sets any setting by the SDK's name."""
        self._need()
        if value is not None:
            with self._operation(f"setting {name}"):
                v = self._again(lambda: self.cam.choices(name))
                if "choices" not in v:
                    send = float(value)
                elif value in v["choices"]:
                    send = value if isinstance(value, str) else v["choices"].index(value)
                elif str(value).lstrip("-").isdigit() and int(value) in v["choices"]:
                    send = v["choices"].index(int(value))
                else:
                    raise CameraError(f"{name} can't be {value}. Choices: {v['choices']}")
                if isinstance(send, float) and send == int(send):
                    send = int(send)
                self._again(lambda: self.cam.set(name, send))
        v = self._again(lambda: self.cam.choices(name))
        return {"name": name, "value": v["choices"][v["index"]] if "choices" in v else v.get("value"),
                **{k: v[k] for k in ("choices", "min", "max") if k in v}}

    # ------------------------------------------------------------ profiles
    @staticmethod
    def _profile(name):
        if not re.fullmatch(r"[\w -]{1,60}", name):
            raise CameraError("a profile name may have letters, digits, spaces, - and _")
        return os.path.join(PROFILES, name + ".json")

    def save_profile(self, name):
        self._need()
        path = self._profile(name)
        p = {k: self._read(k) for k in SETTINGS if k not in ("exposure_mode", "focus_mode")}
        os.makedirs(PROFILES, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(p, f, indent=1)
        return {"profile": name, "settings": p}

    @staticmethod
    def profiles():
        return sorted(f[:-5] for f in (os.listdir(PROFILES) if os.path.isdir(PROFILES) else ()) if f.endswith(".json"))

    def apply_profile(self, name):
        self._need()
        try:
            with open(self._profile(name), encoding="utf-8") as f:
                want = json.load(f)
        except FileNotFoundError:
            raise CameraError(f"there is no profile called {name}. There are: {', '.join(self.profiles()) or 'none'}") from None
        # Only what differs: some settings can't be changed in some combinations, even to the value they have.
        change = {k: v for k, v in want.items() if self._read(k) != v}
        if change:
            self.set_settings(change)
        left = {k: {"wanted": v, "is": now} for k, v in want.items() if (now := self._read(k)) != v}
        if left:
            raise CameraError(f"these settings did not take the profile's value: {left}")
        return {"profile": name, "changed": change}

    # ------------------------------------------------------------ live view
    def _live_on(self):
        if not self.cam.live:
            v = self.cam.choices("LiveViewImageSize")           # the largest one
            if v["index"] != (best := v["choices"].index(max(v["choices"]))):
                self._again(lambda: self.cam.set("LiveViewImageSize", best))
            self._again(self.cam.start_live_view)

    def start_live_view(self):
        self._need()
        with self._operation("starting live view"):
            self._live_on()
        return {"live_view": True}

    def stop_live_view(self):
        self._need()
        with self._operation("stopping live view"):
            if self.cam.live:
                self._again(self.cam.stop_live_view)
        return {"live_view": False}

    def zoom(self, width=None):
        """width: how many camera pixels across the picture shows. 0: the whole image."""
        self._need()
        if width is not None:
            with self._operation("zooming"):
                sizes = self.cam.choices("LiveViewZoomArea")["choices"]
                if width not in sizes:
                    raise CameraError(f"zoom must be one of {sizes} (camera pixels across; 0 is the whole image)")
                self._again(lambda: self.cam.set("LiveViewZoomArea", sizes.index(width)))
                until = time.time() + 2                 # the pictures change a moment later
                while self.cam.live and time.time() < until:
                    f = self.cam.frame(after=time.time(), timeout=1)
                    if f and f.info["area"][0] == (width or FULL_W):
                        break
        return self.cam.label("LiveViewZoomArea")

    def picture(self, focus_peaking=False):
        """The current live view picture as (JPEG bytes, facts about it). Points given later refer to it."""
        self._need()
        if not self.cam.live:
            self.start_live_view()
        f = self.cam.frame(after=time.time() - 1, timeout=3) if self._doing else self.cam.live_frame(settle=0.1)
        if not f:
            raise CameraError("no live view picture right now")
        img = cv2.imdecode(np.frombuffer(f.jpeg, np.uint8), cv2.IMREAD_COLOR)
        h, w = img.shape[:2]
        jpeg = f.jpeg
        if focus_peaking:
            rgb, _ = peaking(cv2.cvtColor(img, cv2.COLOR_BGR2RGB), 50, (255, 40, 40))
            jpeg = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()
        self._shown = (f.info, w, h)
        box = None                                      # the camera doesn't say where it is while zoomed in
        if any(f.info["af_centre"]):
            box = [round(v) for v in from_camera(f.info, *f.info["af_centre"], w, h)]
        return jpeg, {"width": w, "height": h, "focus_box_at": box,
                      "focus": {1: "not in focus", 2: "in focus"}.get(f.info["focused"], "unknown"),
                      "shows": "the whole image" if f.info["area"][0] >= FULL_W else f"{f.info['area'][0]} of {FULL_W} camera pixels across",
                      "brightness_percent": round(float(img.mean()) / 2.55)}

    def point(self, x, y, units="picture"):
        """A position in the last live view picture given out -> camera coordinates."""
        if units == "camera":
            cx, cy = x, y
        elif units == "picture":
            if not self._shown:
                raise CameraError("look at the live view picture first: x and y are positions in it")
            info, w, h = self._shown
            if not (0 <= x < w and 0 <= y < h):
                raise CameraError(f"the point is outside the {w} x {h} picture")
            cx, cy = to_camera(info, x, y, w, h)
        else:
            raise CameraError("units must be 'picture' or 'camera'")
        if not (0 <= cx < FULL_W and 0 <= cy < FULL_H):
            raise CameraError("the point is outside the image")
        return round(cx), round(cy)

    # ------------------------------------------------------------ focus
    def autofocus(self, x, y, units="picture"):
        self._need()
        cx, cy = self.point(x, y, units)
        with self._operation("focusing"):
            self._live_on()
            r = self._again(lambda: self.cam.autofocus_at(cx, cy))
            f = self.cam.frame(after=time.time(), timeout=2)
        self._note(f"{'in focus' if r['focused'] else 'could not focus'} at {cx}, {cy} ({r['ms'] / 1000:.1f} s)")
        return {"focused": r["focused"], "camera_point": [cx, cy], "focus_box": f.info["af_centre"] if f and any(f.info["af_centre"]) else None, "seconds": r["ms"] / 1000}

    def aim(self, x, y, units="picture"):
        """Moves the focus box, and the zoomed part of the picture with it, without focusing."""
        self._need()
        cx, cy = self.point(x, y, units)
        with self._operation("moving the focus box"):
            self._live_on()
            self._again(lambda: self.cam.command("set", "ContrastAFArea", f"{cx},{cy}"))
        return {"camera_point": [cx, cy]}

    def measure_focus(self, x, y, units="picture"):
        self._need()
        cx, cy = self.point(x, y, units)
        with self._operation("measuring a focus position"):
            p = self._near = self._again(lambda: find_focus(self.cam, cx, cy, self._near))
        self._note(f"focus position at {cx}, {cy} is {p} steps from the near end stop")
        return {"position": p, "camera_point": [cx, cy]}

    def home_focus(self):
        self._need()
        with self._operation("moving to the near end stop"):
            self._live_on()
            self._again(self.cam.home_focus)
        return {"position": 0}

    def move_focus(self, direction, steps):
        self._need()
        if direction not in ("nearer", "further") or not 1 <= steps <= 32767:
            raise CameraError("direction must be 'nearer' or 'further', and steps 1 to 32767")
        with self._operation("moving the focus"):
            self._live_on()
            end = self.cam.move_focus("near" if direction == "nearer" else "far", steps)
        return {"reached_end_of_travel": end}

    # ------------------------------------------------------------ pictures
    @staticmethod
    def next_name(folder, base):
        """base_001, base_002 ...: the next one that isn't used in the folder."""
        used = [int(m[1]) for f in (os.listdir(folder) if os.path.isdir(folder) else ())
                if (m := re.match(re.escape(base) + r"_(\d{3,})(?=[._])", f, re.I))]
        return f"{base}_{max(used, default=0) + 1:03d}"

    def capture(self, folder=None, name="picture", number=False, autofocus=False, notes=None):
        self._need()
        folder = pictures_folder(folder)
        with self._operation("taking a picture"):
            name = self.next_name(folder, name) if number else name
            r = self._again(lambda: self.cam.capture(folder, name, autofocus))
            r["settings"] = {k: self._read(k) for k in ("shutter", "aperture", "iso", "white_balance", "color_temperature")}
            if notes:
                with open(os.path.join(folder, name + ".json"), "x", encoding="utf-8") as f:
                    json.dump({**r, "path": os.path.basename(r["path"]), "taken": datetime.now().isoformat(timespec="seconds"), "notes": notes}, f, indent=1)
        self._note(f"saved {r['path']}")
        return r

    def start_stack(self, folder=None, name="stack", number=False, start=None, step=25, slices=None, near=None, far=None, extra=2,
                    settle_ms=300, notes=None):
        """Either start and slices, or near and far (focus positions) to have them worked out. Returns the job's id."""
        self._need()
        if step < 1 or extra < 0:
            raise CameraError("step must be at least 1 and extra at least 0")
        if near is not None and far is not None and start is None and slices is None:
            plan = plan_stack(near, far, step, extra)
        elif start is not None and slices is not None and near is None and far is None:
            plan = {"start": start, "step": step, "slices": slices}
        else:
            raise CameraError("give either near and far, or start and slices")
        if not (2 <= plan["slices"] <= 500 and 0 <= plan["start"] <= 32767 and 0 <= settle_ms <= 60000):
            raise CameraError(f"that plan isn't possible: {plan}. Slices must be 2 to 500, start 0 to 32767")
        folder = pictures_folder(folder)
        job = Job(len(self.jobs) + 1, "focus stack", plan["slices"])
        ready, problem, used = threading.Event(), [], [name]

        def progress(done, total, text):
            job.done, job.text = done, text
            self._note(f"{used[0]}: {text}")

        def work():
            try:
                with self._operation("taking a focus stack"):
                    used[0] = self.next_name(folder, name) if number else name
                    ready.set()
                    r = run_stack(self.cam, folder, used[0], **plan, settle_ms=settle_ms, cancel=job.cancel, on_progress=progress, notes=notes)
                r["files"] = [f["file"] for f in r["files"]]
                job.result, job.state, job.text = r, "done", f"{r['slices']} slices in {r['seconds']:.0f} s, in {folder}"
                if r["failures"]:
                    job.text += f" (taken again after {len(r['failures'])} SDK failure)"
            except Cancelled as e:
                job.state, job.error = "cancelled", f"{e}; what was taken is in the 'incomplete' folder"
            except Busy as e:
                problem.append(e)
                job.state, job.error = "failed", str(e)
            except Exception as e:
                job.state, job.error = "failed", str(e) or type(e).__name__
            job.ended = time.time()
            job.finished.set()
            ready.set()
            self._note(f"{used[0]}: {job.error or job.text}")

        self.jobs[job.id] = job
        threading.Thread(target=work, daemon=False).start()
        ready.wait(5)
        if problem:
            raise problem[0]
        return job.id

    def job(self, job_id, wait_s=0):
        j = self.jobs.get(str(job_id))
        if not j:
            raise CameraError(f"there is no job {job_id}")
        j.finished.wait(max(0, min(wait_s, 300)))
        return j.info()

    def cancel(self, job_id=None):
        js = [j for j in list(self.jobs.values()) if j.state == "running" and job_id in (None, j.id)]
        if not js:
            raise CameraError("no such job is running")
        for j in js:
            j.cancel.set()
        return [self.job(j.id, 60) for j in js]

    # ------------------------------------------------------------ looking at pictures
    @staticmethod
    def preview(path, width=1600, area=None):
        """A JPEG of a saved picture. area: x, y, width, height in the picture's own pixels."""
        img = _part(_load(path), area)
        if img.shape[1] > width:
            img = cv2.resize(img, (width, max(1, round(img.shape[0] * width / img.shape[1]))), interpolation=cv2.INTER_AREA)
        return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()

    @staticmethod
    def check_picture(path, area=None):
        """Clipping from the raw data, and sharpness. area: x, y, width, height in the picture's own pixels."""
        img = cv2.cvtColor(_load(path), cv2.COLOR_BGR2GRAY)
        x, y, w, h = area or (0, 0, img.shape[1], img.shape[0])
        o = {"path": path, "sharpness": round(sharpness(_part(img, area)), 2)}
        if not path.lower().endswith(".nef"):
            return o
        o.update(nef.inspect(path))
        try:
            import rawpy
        except ImportError:
            o["clipping"] = "needs the Python package rawpy"
            return o
        with rawpy.imread(path) as r:
            raw = r.raw_image_visible
            white = min(r.camera_white_level_per_channel or [r.white_level])
            sx, sy = raw.shape[1] / img.shape[1], raw.shape[0] / img.shape[0]
            raw = raw[int(max(0, y) * sy):int((y + h) * sy), int(max(0, x) * sx):int((x + w) * sx)]
            dark = r.black_level_per_channel[0]
            o["clipped_percent"] = round(float((raw >= white).mean()) * 100, 4)
            o["brightest_percent"] = round((float(np.percentile(raw, 99.9)) - dark) / (white - dark) * 100, 1)
        return o

    @staticmethod
    def check_stack(folder, name, points):
        """Which slice is sharpest at each point (camera coordinates)."""
        folder = pictures_folder(folder)
        try:
            with open(os.path.join(folder, name + ".json"), encoding="utf-8") as f:
                s = json.load(f)
        except FileNotFoundError:
            raise CameraError(f"there is no stack called {name} in {folder}") from None
        r = check_stack({**s, "folder": folder}, points)
        return [{"point": list(p), "sharpest_slice": c["slice"], "covered": c["slice"] is not None, "curve": c["curve"]} for p, c in zip(points, r)]

    def diagnostics(self):
        return {"camera_memory_cleared_at_connect": self.cam.memory_cleared, "sdk_failures": [{k: f[k] for k in ("when", "kind", "exit_code", "command", "ran_for_s", "folder")} for f in self.cam.failures],
                "live_view_stalls": self.cam.stalls, "recent": [f"{t}  {s}" for t, s in self.notes[-25:]]}


def _tidy(name, value):
    # The SDK describes JPEG sizes with another camera's resolution, "L(8256x5504)": keep only the letter.
    return value.split("(")[0] if name == "jpeg_size" and isinstance(value, str) else value


def _part(img, area):
    if area:
        x, y, w, h = area
        img = img[max(0, y):max(0, y + h), max(0, x):max(0, x + w)]
        if not img.size:
            raise CameraError("that area is outside the picture")
    return img


def _load(path):
    if not os.path.isfile(path):
        raise CameraError(f"there is no file {path}")
    if path.lower().endswith(".nef"):
        data = nef.preview(path)
    else:
        with open(path, "rb") as f:
            data = f.read()
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    if img is None:
        raise CameraError(f"{path} is not a picture this program can read")
    return img


def to_camera(info, px, py, w, h):
    """A position in the (unrotated) live view picture of w x h pixels -> the camera's focus coordinates."""
    aw, ah = info["area"]
    cx, cy = info["centre"]
    return cx - aw / 2 + px / w * aw, cy - ah / 2 + py / h * ah


def from_camera(info, x, y, w, h):
    aw, ah = info["area"]
    cx, cy = info["centre"]
    return (x - cx + aw / 2) / aw * w, (y - cy + ah / 2) / ah * h
