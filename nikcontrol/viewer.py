"""Live view window:  python -m nikcontrol.viewer

Uses the camera service (server.py), and starts it if it isn't running. Closing the window doesn't stop a focus stack.

Left click: contrast autofocus there.  Right click: move the focus point (and the zoomed area) without focusing.
P: peaking on/off   R: rotate   + / -: zoom
"""
import ctypes
import http.client
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import tkinter as tk
from collections import namedtuple
from datetime import date
from tkinter import filedialog, font, ttk

import cv2
import numpy as np
from PIL import Image, ImageTk

from .camera import ROOT
from .peaking import peaking
from .service import from_camera, pictures_folder, to_camera
from .stack import plan_stack

COLOURS = {"Red": (255, 59, 48), "Green": (60, 255, 60), "Yellow": (255, 235, 0), "Cyan": (0, 230, 255)}
PORT = int(os.environ.get("NIKCONTROL_PORT", "50510"))
Frame = namedtuple("Frame", "info jpeg time")


class ServiceError(RuntimeError):
    pass


class Remote:
    """The camera service, from the window's side. Each thread has its own connection."""

    def __init__(self):
        self.local, self.token = threading.local(), None
        self.frame, self.stop = None, threading.Event()

    def start(self):
        """Makes sure the service is running."""
        for attempt in range(60):
            try:
                from .server import token
                self.token = self.token or token()
                self.call("brief", timeout=3)
                break
            except OSError:
                if attempt == 0:
                    subprocess.Popen([sys.executable, "-m", "nikcontrol.server"], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
                time.sleep(0.25)
        else:
            raise ServiceError("the camera service did not start: see .local/logs/server.log")
        threading.Thread(target=self._frames, daemon=True).start()

    def _ask(self, method, path, body=None, timeout=330):
        for again in (True, False):
            c = getattr(self.local, "c", None)
            fresh = c is None
            if fresh:
                c = self.local.c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
            try:
                c.request(method, path, body, {"Authorization": f"Bearer {self.token}"})
                r = c.getresponse()
                return r, r.read()
            except (OSError, http.client.HTTPException) as e:
                c.close()
                self.local.c = None
                if fresh or not again:                  # an old connection may simply have been closed: try a new one once
                    raise e if isinstance(e, OSError) else OSError(str(e))

    def call(self, method, timeout=330, **args):
        r, data = self._ask("POST", "/window/call", json.dumps({"method": method, "args": args}), timeout)
        o = json.loads(data)
        if "error" in o:
            raise ServiceError(o["error"])
        return o["result"]

    def _frames(self):
        last = 0.0
        while not self.stop.is_set():
            try:
                r, data = self._ask("GET", f"/window/frame?after={last!r}", timeout=10)
                if r.status == 200:
                    last = float(r.headers["x-time"])
                    self.frame = Frame(json.loads(r.headers["x-info"]), data, last)
            except OSError:
                time.sleep(0.5)


# The look: dark and quiet, so that the picture stands out and its brightness can be judged.
BACK, PANEL, FIELD, LINE = "#131518", "#1c1f24", "#2a2e35", "#3a404a"
TEXT, MUTED, ACCENT, GOOD, BAD = "#eceef1", "#98a1ac", "#f2c230", "#43d17a", "#ff6b5e"


def style(root, px):
    family = next((f for f in ("Segoe UI Variable Text", "Segoe UI") if f in font.families()), "TkDefaultFont")
    base, small, bold = (family, 10), (family, 9), (family, 10, "bold")
    s = ttk.Style(root)
    s.theme_use("clam")                                 # the only built-in theme whose colours can all be set
    s.configure(".", background=PANEL, foreground=TEXT, font=base, bordercolor=LINE, lightcolor=PANEL, darkcolor=PANEL,
                troughcolor=FIELD, focuscolor=ACCENT, selectbackground=ACCENT, selectforeground="#15171a")
    s.configure("Muted.TLabel", foreground=MUTED, font=small)
    s.configure("Title.TLabel", font=bold)
    s.configure("Camera.TLabel", font=(family, 13, "bold"))
    s.configure("Value.TLabel", font=bold)
    s.configure("Bar.TFrame", background=BACK)
    s.configure("Bar.TLabel", background=BACK)
    s.configure("BarMuted.TLabel", background=BACK, foreground=MUTED, font=small)
    s.configure("Line.TFrame", background=LINE)
    for name, back, fore, hover in (("TButton", FIELD, TEXT, "#363c46"), ("Primary.TButton", ACCENT, "#15171a", "#ffd85c"),
                                    ("On.TButton", "#4a4632", ACCENT, "#57523a")):
        s.configure(name, background=back, foreground=fore, bordercolor=back, lightcolor=back, darkcolor=back, relief="flat",
                    padding=(px(10), px(5)), anchor="center", font=bold if name == "Primary.TButton" else base)
        s.map(name, background=[("disabled", "#23262c"), ("pressed", back), ("active", hover)], foreground=[("disabled", "#666d77")],
              bordercolor=[("focus", TEXT), ("disabled", "#23262c")], lightcolor=[("disabled", "#23262c"), ("active", hover)],
              darkcolor=[("disabled", "#23262c"), ("active", hover)])
    s.configure("Seg.TButton", padding=(px(4), px(5)))
    s.configure("SegOn.TButton", background="#4a4632", foreground=ACCENT, bordercolor="#4a4632", lightcolor="#4a4632", darkcolor="#4a4632", padding=(px(4), px(5)))
    s.map("SegOn.TButton", background=[("active", "#57523a")])
    for name in ("TCombobox", "TEntry", "TSpinbox"):
        s.configure(name, fieldbackground=FIELD, background=FIELD, foreground=TEXT, arrowcolor=MUTED, insertcolor=TEXT, bordercolor=FIELD,
                    lightcolor=FIELD, darkcolor=FIELD, padding=(px(6), px(4)), arrowsize=px(12))
        s.map(name, fieldbackground=[("disabled", "#23262c"), ("readonly", FIELD)], foreground=[("disabled", "#666d77"), ("readonly", TEXT)],
              bordercolor=[("focus", ACCENT)], selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", TEXT)],
              arrowcolor=[("active", TEXT)])
    for k, v in (("background", FIELD), ("foreground", TEXT), ("selectBackground", ACCENT), ("selectForeground", "#15171a"), ("borderWidth", 0), ("font", base)):
        root.option_add(f"*TCombobox*Listbox.{k}", v)


class Slider(tk.Canvas):
    """A plain slider from 0 to 100."""

    def __init__(self, parent, px, value):
        super().__init__(parent, height=px(20), width=px(60), bg=PANEL, highlightthickness=0, cursor="hand2")
        self.px, self.value = px, value
        self.bind("<Configure>", lambda e: self.show())
        for ev in ("<Button-1>", "<B1-Motion>"):
            self.bind(ev, self.move)

    def move(self, e):
        n = self.px(7)
        self.value = min(100, max(0, (e.x - n) / max(1, self.winfo_width() - 2 * n) * 100))
        self.show()

    def show(self):
        px, w, y, n = self.px, self.winfo_width(), self.winfo_height() // 2, self.px(7)
        x = n + (w - 2 * n) * self.value / 100
        self.delete("all")
        self.create_line(n, y, w - n, y, fill=LINE, width=px(4), capstyle="round")
        self.create_line(n, y, x, y, fill=ACCENT, width=px(4), capstyle="round")
        self.create_oval(x - px(6), y - px(6), x + px(6), y + px(6), fill=TEXT, outline="")


class Viewer:
    def __init__(self, root):
        self.root = root
        scale = root.winfo_fpixels("1i") / 96
        self.px = px = lambda n: max(1, round(n * scale))
        style(root, px)
        root.title("Nikon Z5 II")
        root.configure(bg=BACK)
        root.geometry(f"{min(px(1240), int(root.winfo_screenwidth() * .94))}x{min(px(800), int(root.winfo_screenheight() * .86))}")
        root.minsize(px(820), px(640))
        self.dark_title()
        self.remote = Remote()
        self.jobs, self.messages = queue.Queue(), queue.Queue()
        self.now = {"connected": False, "live_view": False, "message": "", "revision": -1, "running": []}
        self.last, self.shown, self.times, self.note = 0.0, None, [], "Starting the camera service..."
        self.rotation, self.zooms, self.zoom_at, self.closing = 0, [], 0, False
        self.point, self.ends, self.camera = None, {}, ""

        bar = ttk.Frame(root, style="Bar.TFrame", padding=(px(14), px(7)))
        bar.pack(side="bottom", fill="x")
        self.status = ttk.Label(bar, style="Bar.TLabel", text=self.note)
        self.status.pack(side="left")
        self.rate = ttk.Label(bar, style="BarMuted.TLabel")
        self.rate.pack(side="right")
        ttk.Label(bar, style="BarMuted.TLabel", text="Click to focus     Right-click to aim     +/\u2212 zoom     P peaking     R rotate").pack(side="right", padx=px(24))

        panel = ttk.Frame(root, padding=(px(16), px(12)), width=px(318))
        panel.pack(side="right", fill="y")
        panel.pack_propagate(False)
        self.build_camera(panel)
        self.build_exposure(panel)
        self.build_view(panel)
        self.build_picture(panel)
        self.build_stack(panel)
        self.canvas = tk.Canvas(root, bg=BACK, highlightthickness=0, cursor="crosshair")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Button-1>", lambda e: (self.canvas.focus_set(), self.click(e, True)))
        self.canvas.bind("<Button-3>", lambda e: self.click(e, False))
        for key, act in (("p", self.toggle_peaking), ("r", self.rotate), ("<plus>", lambda: self.step_zoom(1)),
                         ("<equal>", lambda: self.step_zoom(1)), ("<minus>", lambda: self.step_zoom(-1))):
            root.bind(key, lambda e, act=act: None if isinstance(e.widget, (ttk.Entry, tk.Entry)) else act())       # not while typing
        root.protocol("WM_DELETE_WINDOW", self.quit)
        self.enable()
        threading.Thread(target=self.worker, daemon=True).start()
        self.jobs.put(self.begin)
        self.tick()

    # ------------------------------------------------------------ building the panel
    def dark_title(self):
        self.root.update_idletasks()
        try:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.windll.user32.GetParent(self.root.winfo_id()), 20, ctypes.byref(ctypes.c_int(1)), 4)
        except OSError:
            pass

    def section(self, panel, title):
        px = self.px
        ttk.Frame(panel, style="Line.TFrame", height=1).pack(fill="x", pady=(px(11), px(8)))
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=(0, px(5)))
        ttk.Label(row, text=title, style="Title.TLabel").pack(side="left")
        box = ttk.Frame(panel)
        box.pack(fill="x")
        return row, box

    def build_camera(self, panel):
        px = self.px
        row = ttk.Frame(panel)
        row.pack(fill="x")
        self.dot = tk.Canvas(row, width=px(10), height=px(10), bg=PANEL, highlightthickness=0)
        self.dot.create_oval(1, 1, px(10) - 1, px(10) - 1, fill=MUTED, outline="", tags="dot")
        self.dot.pack(side="left", padx=(0, px(8)))
        ttk.Label(row, text="Nikon Z5 II", style="Camera.TLabel").pack(side="left")
        self.connect = ttk.Button(row, text="Connect", command=self.toggle)
        self.connect.pack(side="right")
        self.about = ttk.Label(panel, text="Not connected", style="Muted.TLabel")
        self.about.pack(anchor="w", pady=(px(3), 0))

    def build_exposure(self, panel):
        _, box = self.section(panel, "Exposure")
        self.exposure = {}
        for i, (text, name) in enumerate((("Shutter", "shutter"), ("Aperture", "aperture"), ("ISO", "iso"))):
            box.columnconfigure(i, weight=1, uniform="e")
            ttk.Label(box, text=text, style="Muted.TLabel").grid(row=0, column=i, sticky="w", padx=(0 if not i else self.px(6), 0))
            c = ttk.Combobox(box, width=6)
            c.grid(row=1, column=i, sticky="ew", padx=(0 if not i else self.px(6), 0), pady=(self.px(2), 0))
            c.bind("<<ComboboxSelected>>", lambda e, n=name, b=c: (b.selection_clear(), self.canvas.focus_set(), self.do("set_settings", values={n: b.get()})))
            self.exposure[name] = c

    def build_view(self, panel):
        px = self.px
        row, box = self.section(panel, "Live view")
        self.live = ttk.Button(row, text="Turn on", width=7, command=self.toggle_live)
        self.live.pack(side="right")
        self.turn = ttk.Button(row, text="Rotate", width=7, command=self.rotate)
        self.turn.pack(side="right", padx=px(6))
        self.zoom_row = ttk.Frame(box)
        self.zoom_row.pack(fill="x")
        self.zoom_buttons = []
        peak = ttk.Frame(box)
        peak.pack(fill="x", pady=(px(7), 0))
        self.peak = True
        self.peak_button = ttk.Button(peak, text="Peaking", width=8, style="On.TButton", command=self.toggle_peaking)
        self.peak_button.pack(side="left")
        self.colour = "Red"
        self.swatches = {}
        for name, rgb in COLOURS.items():
            c = tk.Canvas(peak, width=px(18), height=px(18), bg=PANEL, highlightthickness=0, cursor="hand2")
            c.create_oval(px(3), px(3), px(15), px(15), fill="#%02x%02x%02x" % rgb, outline="")
            c.create_oval(1, 1, px(18) - 2, px(18) - 2, outline="", width=px(2), tags="ring")
            c.bind("<Button-1>", lambda e, n=name: self.pick_colour(n))
            c.pack(side="left", padx=(px(6), 0))
            self.swatches[name] = c
        self.pick_colour("Red")
        self.sens = Slider(peak, px, 50)
        self.sens.pack(side="left", fill="x", expand=True, padx=(px(10), 0))

    def build_picture(self, panel):
        px = self.px
        _, box = self.section(panel, "Picture")
        self.folder = tk.StringVar(value=pictures_folder(str(date.today())))
        self.name = tk.StringVar(value="picture")
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text="Folder", style="Muted.TLabel").grid(row=0, column=0, sticky="w", padx=(0, px(8)))
        ttk.Entry(box, textvariable=self.folder).grid(row=0, column=1, sticky="ew")
        ttk.Button(box, text="...", width=2, style="Seg.TButton", command=self.choose_folder).grid(row=0, column=2, padx=(px(6), 0))
        ttk.Label(box, text="Name", style="Muted.TLabel").grid(row=1, column=0, sticky="w", padx=(0, px(8)), pady=(px(6), 0))
        ttk.Entry(box, textvariable=self.name).grid(row=1, column=1, sticky="ew", pady=(px(6), 0))
        self.shoot = ttk.Button(box, text="Take picture", style="Primary.TButton", command=self.take_picture)
        self.shoot.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(px(8), 0))

    def build_stack(self, panel):
        px = self.px
        row, box = self.section(panel, "Focus stack")
        self.plan = ttk.Label(row, style="Muted.TLabel")
        self.plan.pack(side="right")
        box.columnconfigure((0, 1), weight=1, uniform="s")
        self.end_buttons = {}
        for i, (which, text) in enumerate((("near", "Set nearest"), ("far", "Set farthest"))):
            b = ttk.Button(box, text=text, command=lambda w=which: self.set_end(w))
            b.grid(row=0, column=i, sticky="ew", padx=(0 if not i else px(6), 0))
            self.end_buttons[which] = b
        self.numbers = {}
        grid = ttk.Frame(box)
        grid.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(px(7), 0))
        for i, (key, text, value, top, by) in enumerate((("step", "Step", 25, 5000, 5), ("slices", "Slices", 8, 500, 1),
                                                         ("start", "Start", 0, 32767, 25), ("settle", "Settle ms", 300, 10000, 50))):
            grid.columnconfigure(i, weight=1, uniform="n")
            ttk.Label(grid, text=text, style="Muted.TLabel").grid(row=0, column=i, sticky="w", padx=(0 if not i else px(5), 0))
            v = tk.StringVar(value=str(value))
            ttk.Spinbox(grid, textvariable=v, from_=0, to=top, increment=by, width=4).grid(row=1, column=i, sticky="ew", padx=(0 if not i else px(5), 0), pady=(px(2), 0))
            self.numbers[key] = v
        self.numbers["step"].trace_add("write", lambda *a: self.replan())
        for k in ("step", "slices", "start"):
            self.numbers[k].trace_add("write", lambda *a: self.describe())
        go = ttk.Frame(box)
        go.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(px(8), 0))
        self.start = ttk.Button(go, text="Start stack", style="Primary.TButton", command=self.start_stack)
        self.start.pack(side="left", fill="x", expand=True)
        self.stop = ttk.Button(go, text="Cancel", command=self.cancel)
        self.stop.pack(side="left", padx=(px(6), 0))
        self.progress = tk.Canvas(box, height=px(4), bg=PANEL, highlightthickness=0)
        self.progress.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(px(10), 0))
        self.describe()

    # ------------------------------------------------------------ keeping it up to date
    def enable(self):
        """Only what can be used right now is enabled."""
        on, busy = self.now["connected"], bool(self.now["running"])

        def able(w, yes, ready="!disabled"):
            w.state([ready if yes else "disabled"])
        for w in (self.live, self.turn, self.peak_button, *self.zoom_buttons):
            able(w, on)
        for w in (self.shoot, self.start, *self.end_buttons.values()):
            able(w, on and not busy)
        for c in self.exposure.values():
            c.state(["!disabled", "readonly"] if on and not busy else ["disabled"])
        able(self.stop, busy)
        self.connect.config(text="Disconnect" if on else "Connect")
        self.live.config(text="Turn off" if self.now["live_view"] else "Turn on")
        self.dot.itemconfig("dot", fill=GOOD if on else MUTED)
        self.about.config(text=(self.camera or "Connected") if on else "Not connected")
        job = self.now["running"][0] if busy else None
        self.progress.delete("all")                     # only there while a stack is running
        if job:
            w, h = self.progress.winfo_width(), self.progress.winfo_height()
            self.progress.create_rectangle(0, 0, w, h, fill=FIELD, outline="")
            self.progress.create_rectangle(0, 0, w * job["done"] / job["total"], h, fill=ACCENT, outline="")

    def show_zooms(self, v):
        self.zooms = sorted(v["choices"], key=lambda z: -(z or 1e9))
        self.zoom_at = self.zooms.index(v["value"])
        if len(self.zoom_buttons) != len(self.zooms):
            for b in self.zoom_buttons:
                b.destroy()
            self.zoom_buttons = []
            for i, z in enumerate(self.zooms):
                b = ttk.Button(self.zoom_row, text="Fit" if not z else f"{6048 / z:.0f}\u00d7", width=3, command=lambda i=i: self.set_zoom(i))
                b.pack(side="left", fill="x", expand=True, padx=(0 if not i else self.px(4), 0))
                self.zoom_buttons.append(b)
        self.mark_zoom()

    def mark_zoom(self):
        for i, b in enumerate(self.zoom_buttons):
            b.config(style="SegOn.TButton" if i == self.zoom_at else "Seg.TButton")

    def describe(self):
        """What the stack's numbers come to."""
        try:
            step, n, start = (int(self.numbers[k].get()) for k in ("step", "slices", "start"))
            self.plan.config(text=f"focus {start:,} to {start + step * (n - 1):,}" if start and n > 1 else "")
        except ValueError:
            self.plan.config(text="")

    def pick_colour(self, name):
        self.colour = name
        for n, c in self.swatches.items():
            c.itemconfig("ring", outline=TEXT if n == name else "")

    def toggle_peaking(self):
        self.peak = not self.peak
        self.peak_button.config(style="On.TButton" if self.peak else "TButton")

    # ------------------------------------------------------------ talking to the service, off the window's thread
    def worker(self):
        while (job := self.jobs.get()) is not None:
            try:
                job()
            except Exception as e:
                self.say(str(e) or type(e).__name__)

    def watch(self):
        """Keeps up with the service, also when something else (an MCP client) uses the camera."""
        while not self.closing:
            try:
                new = self.remote.call("brief", timeout=10)
                if new["message"] != self.now["message"]:
                    self.say(new["message"] if ": " in new["message"] else new["message"][:1].upper() + new["message"][1:])     # not file names
                if new["connected"] and not new["busy"] and (new["revision"] != self.now["revision"] or not self.now["connected"]):
                    if not self.now["connected"]:
                        self.messages.put(("camera", self.remote.call("describe")))
                    self.messages.put(("exposure", self.remote.call("get_settings", names=list(self.exposure))))
                    self.messages.put(("zooms", self.remote.call("sdk_setting", name="LiveViewZoomArea")))
                elif new["connected"] and new["busy"]:
                    new["revision"] = self.now["revision"]
                self.now = new
                self.messages.put(("state", None))
            except OSError:
                self.say("The camera service isn't answering")
                time.sleep(2)
            except ServiceError as e:
                self.say(str(e))
            time.sleep(0.4)

    def begin(self):
        self.remote.start()
        threading.Thread(target=self.watch, daemon=True).start()
        if not self.remote.call("brief")["connected"]:
            self.say("Connecting...")
            self.remote.call("connect")
        self.remote.call("start_live_view")
        self.say("Click in the picture to focus")

    def do(self, method, **args):
        self.jobs.put(lambda: self.remote.call(method, **args))

    def say(self, text):
        self.messages.put(("text", text))

    def toggle(self):
        self.do("disconnect") if self.now["connected"] else self.jobs.put(
            lambda: (self.say("Connecting..."), self.remote.call("connect"), self.remote.call("start_live_view")))

    def toggle_live(self):
        self.do("stop_live_view" if self.now["live_view"] else "start_live_view")

    def set_zoom(self, i):
        self.zoom_at = i
        self.mark_zoom()
        self.do("zoom", width=self.zooms[i])

    def step_zoom(self, d):
        if 0 <= self.zoom_at + d < len(self.zooms):
            self.set_zoom(self.zoom_at + d)

    def rotate(self):
        self.rotation = (self.rotation + 90) % 360

    def click(self, e, focus):
        if not self.shown:
            return
        info, (ox, oy, w, h) = self.shown
        u, v = (e.x - ox) / w, (e.y - oy) / h
        if not (0 <= u < 1 and 0 <= v < 1):
            return
        u, v = {0: (u, v), 90: (v, 1 - u), 180: (1 - u, 1 - v), 270: (1 - v, u)}[self.rotation]
        x, y = to_camera(info, u, v, 1, 1)
        self.point = (x, y)
        if focus:
            self.say("Focusing...")
        self.do("autofocus" if focus else "aim", x=x, y=y, units="camera")

    # ------------------------------------------------------------ pictures and stacks
    def choose_folder(self):
        f = filedialog.askdirectory(initialdir=self.folder.get())
        if f:
            self.folder.set(os.path.normpath(f))

    def target(self):
        return {"folder": self.folder.get().strip() or None, "name": self.name.get().strip() or "picture", "number": True}

    def take_picture(self):
        self.do("capture", **self.target())

    def set_end(self, which):
        word = "nearest" if which == "near" else "farthest"
        if not self.point:
            self.say(f"First click the {word} part of the subject")
            return
        x, y = self.point

        def job():
            self.say(f"Measuring the {word} point...")
            self.ends[which] = self.remote.call("measure_focus", x=x, y=y, units="camera")["position"]
            self.messages.put(("ends", None))
        self.jobs.put(job)

    def replan(self):
        """Start and slices follow from the two ends and the step size."""
        step = self.numbers["step"].get()
        if len(self.ends) == 2 and step.isdigit() and int(step) > 0:
            p = plan_stack(self.ends["near"], self.ends["far"], int(step))
            self.numbers["start"].set(str(p["start"]))
            self.numbers["slices"].set(str(p["slices"]))

    def start_stack(self):
        try:
            n = {k: int(v.get()) for k, v in self.numbers.items()}
        except ValueError:
            self.say("Step, slices, start and settle must be whole numbers")
            return
        if n["start"] == 0:
            self.say("Click the nearest part of the subject and press Set nearest, then do the same for the farthest")
            return
        self.do("start_stack", **self.target(), start=n["start"], step=n["step"], slices=n["slices"], settle_ms=n["settle"])

    def cancel(self):
        threading.Thread(target=lambda: self.remote.call("stop_stack"), daemon=True).start()       # not behind waiting jobs

    # ------------------------------------------------------------ drawing
    def tick(self):
        while not self.messages.empty():
            kind, v = self.messages.get()
            if kind == "text":
                self.note = v
            elif kind == "camera":
                self.camera = f"{v['lens'].replace('/F', ' mm f/')}     Battery {v['battery_percent']}%" if "lens" in v else ""
            elif kind == "zooms":
                self.show_zooms(v)
            elif kind == "ends":
                for w, text in (("near", "Nearest"), ("far", "Farthest")):
                    if w in self.ends:
                        self.end_buttons[w].config(text=f"{text}  {self.ends[w]:,}", style="On.TButton")
                self.replan()
            elif kind == "exposure":
                for n, c in v.items():
                    self.exposure[n].config(values=c["choices"])
                    self.exposure[n].set(("f/" if n == "aperture" else "") + str(c["value"]))
            self.enable()
        f = self.remote.frame
        if not (self.now["connected"] and self.now["live_view"]):
            self.empty()
        elif f and f.time > self.last:
            self.last = f.time
            self.times = [t for t in self.times if t > time.time() - 2] + [time.time()]
            try:
                self.draw(f)
            except cv2.error:
                pass
        fps = len([t for t in self.times if t > time.time() - 2]) / 2
        self.status.config(text=self.note)
        self.rate.config(text=f"{fps:.0f} fps" if fps else "")
        self.root.after(15, self.tick)

    def empty(self):
        """What to show instead of a picture."""
        self.shown = None
        c, w, h = self.canvas, self.canvas.winfo_width(), self.canvas.winfo_height()
        c.delete("all")
        c.create_text(w // 2, h // 2, fill=MUTED, font=("Segoe UI", 12), justify="center",
                      text="Live view is off" if self.now["connected"] else "The camera isn't connected")

    def draw(self, f):
        rgb = cv2.imdecode(np.frombuffer(f.jpeg, np.uint8), cv2.IMREAD_COLOR)
        if rgb is None:
            return
        rgb = cv2.cvtColor(rgb, cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        if self.peak:
            rgb, _ = peaking(rgb, self.sens.value, COLOURS[self.colour])
        box = None
        if any(f.info["af_centre"]):                    # not known while zoomed in
            ax, ay = from_camera(f.info, *f.info["af_centre"], w, h)
            aw, ah = f.info["af_size"][0] / f.info["area"][0] * w / 2, f.info["af_size"][1] / f.info["area"][1] * h / 2
            box = [(ax - aw) / w, (ay - ah) / h, (ax + aw) / w, (ay + ah) / h]
        if self.rotation:
            rgb = np.rot90(rgb, {90: 3, 180: 2, 270: 1}[self.rotation])
            h, w = rgb.shape[:2]
            if box:
                to = {90: lambda u, v: (1 - v, u), 180: lambda u, v: (1 - u, 1 - v), 270: lambda u, v: (v, 1 - u)}[self.rotation]
                (a, b), (c, d) = to(*box[:2]), to(*box[2:])
                box = [min(a, c), min(b, d), max(a, c), max(b, d)]
        cw, ch, m = self.canvas.winfo_width(), self.canvas.winfo_height(), self.px(12)
        s = min((cw - 2 * m) / w, (ch - 2 * m) / h)
        nw, nh = max(1, int(w * s)), max(1, int(h * s))
        self.photo = ImageTk.PhotoImage(Image.fromarray(cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)))
        ox, oy = (cw - nw) // 2, (ch - nh) // 2
        self.canvas.delete("all")
        self.canvas.create_image(ox, oy, image=self.photo, anchor="nw")
        if box:
            self.brackets([ox + box[0] * nw, oy + box[1] * nh, ox + box[2] * nw, oy + box[3] * nh],
                          {2: GOOD, 1: BAD}.get(f.info["focused"], TEXT))
        self.shown = (f.info, (ox, oy, nw, nh))

    def brackets(self, box, colour):
        """The focus box: corners only, so it doesn't cover the detail."""
        x0, y0, x1, y1 = box
        n = min(x1 - x0, y1 - y0) * 0.28
        for wide, fill in ((self.px(4), "#000000"), (self.px(2), colour)):
            for x, y, dx, dy in ((x0, y0, n, n), (x1, y0, -n, n), (x0, y1, n, -n), (x1, y1, -n, -n)):
                self.canvas.create_line(x + dx, y, x, y, x, y + dy, fill=fill, width=wide, capstyle="projecting", joinstyle="miter")

    def quit(self):
        if self.closing:
            return
        self.closing = True
        self.remote.stop.set()
        self.root.withdraw()

        def leave():
            try:
                self.remote.call("window_closed", timeout=30)       # gives the camera back if nothing else uses it
            except (OSError, ServiceError):
                pass
            self.root.after(0, self.root.destroy)
        threading.Thread(target=leave, daemon=True).start()


def main():
    ctypes.windll.user32.SetProcessDPIAware()           # a sharp picture on high-resolution screens
    root = tk.Tk()
    v = Viewer(root)
    signal.signal(signal.SIGINT, lambda *a: root.after_idle(v.quit))        # Ctrl+C closes the window properly
    root.mainloop()


if __name__ == "__main__":
    main()
