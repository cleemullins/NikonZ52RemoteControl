"""Runs the camera process (build/nikcam.exe), talks to it, and brings it back when it fails.

    cam = Camera()
    cam.open()                          # start the process and connect to the first camera
    cam.start_live_view()
    frame = cam.frame(timeout=2)        # newest live view frame: .info (dict) and .jpeg (bytes)
    cam.autofocus_at(x, y)              # in the live view's own coordinates (info["total"])
    cam.close()

The Nikon SDK can crash or hang. When it does, the process is replaced, the camera reconnected, every
setting changed through set() restored and checked, and live view turned back on. A command that was
running at that moment raises CameraRestarted: the caller decides whether it's safe to repeat.

Each failure leaves a folder in .local/failures with the logs and, for a hang, a memory dump. (For a
crash, Windows writes the dump to %LOCALAPPDATA%/CrashDumps; it is moved into the folder.)
"""
import collections
import ctypes
import glob
import itertools
import json
import os
import shutil
import struct
import subprocess
import threading
import time
from datetime import datetime

from . import nef, processes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.join(ROOT, "build", "nikcam.exe")
SDK = os.environ.get("NIKON_SDK_BIN") or os.path.join(ROOT, "build", "nikon")
LOCAL = os.path.join(ROOT, ".local")
LOGS = os.path.join(LOCAL, "logs")
FAILURES = os.path.join(LOCAL, "failures")
SDK_LOGS = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Nikon", "NXTether")

# How long a command may take before the process counts as hung (seconds).
TIMEOUTS = {"connect": 30, "devices": 15, "disconnect": 15, "lvstart": 15, "lvstop": 15, "af": 20, "capture": 75, "quit": 15}
DEFAULT_TIMEOUT = 10
SAVE_TO_CARD, SAVE_TO_COMPUTER, SAVE_TO_BOTH = 0, 1, 2
START_TIMEOUT = 30
MAX_RESTARTS = 3            # in a row, before giving up and asking for a person

Frame = collections.namedtuple("Frame", "info jpeg time")
_numbers = itertools.count(1)


class CameraError(RuntimeError):
    """The camera or the SDK refused a command."""

    def __init__(self, text, code=None):
        super().__init__(text)
        self.code = code


class CameraRestarted(CameraError):
    """The camera process failed during this command and has been restarted."""


class CameraDown(CameraError):
    """The camera process failed and could not be brought back."""


class _Process:
    """One run of nikcam.exe."""

    def __init__(self, on_event, on_frame):
        os.makedirs(LOGS, exist_ok=True)
        if not os.path.exists(EXE):
            raise CameraDown(f"{EXE} is missing: run build.ps1")
        self.log = os.path.join(LOGS, datetime.now().strftime("nikcam_%Y-%m-%dT%H-%M-%S") + ".log")
        self.started = time.time()
        self.on_event, self.on_frame = on_event, on_frame
        self.waiting, self.lock = {}, threading.Lock()
        self.ids = itertools.count(1)
        self.ready, self.dead = threading.Event(), threading.Event()
        self.fatal = None
        self.p = subprocess.Popen([EXE, SDK, self.log], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, cwd=os.path.dirname(EXE),
                                  creationflags=subprocess.CREATE_NO_WINDOW)
        threading.Thread(target=self._read, daemon=True).start()

    def _exactly(self, n):
        out = b""
        while len(out) < n:
            part = self.p.stdout.read(n - len(out))
            if not part:
                raise EOFError
            out += part
        return out

    def _read(self):
        try:
            while True:
                head = self._exactly(8)
                if head[:2] != b"NK":
                    raise EOFError
                body = self._exactly(struct.unpack("<I", head[4:])[0])
                if head[2:3] == b"F":
                    n = struct.unpack_from("<I", body)[0]
                    self.on_frame(Frame(json.loads(body[4:4 + n]), body[4 + n:], time.time()))
                    continue
                msg = json.loads(body.decode("utf-8", "replace"))
                if "id" in msg:
                    with self.lock:
                        slot = self.waiting.pop(msg["id"], None)
                    if slot:
                        slot[1] = msg
                        slot[0].set()
                elif msg.get("event") == "ready":
                    self.ready.set()
                elif msg.get("event") == "fatal":
                    self.fatal = msg["error"]
                else:
                    self.on_event(msg)
        except (EOFError, OSError, ValueError):
            pass
        self.dead.set()
        self.ready.set()
        with self.lock:
            slots, self.waiting = list(self.waiting.values()), {}
        for slot in slots:
            slot[0].set()

    def call(self, *words, timeout):
        """Returns the answer, or None if the process died or ran out of time."""
        rid = str(next(self.ids))
        slot = [threading.Event(), None]
        with self.lock:
            if self.dead.is_set():
                return None
            self.waiting[rid] = slot
        line = "\t".join([rid, *[str(w) for w in words]])
        if "\n" in line or "\r" in line or len(line) > 8000:
            raise ValueError("a command must be one line")
        try:
            self.p.stdin.write((line + "\n").encode("utf-8"))
            self.p.stdin.flush()
        except OSError:
            return None
        slot[0].wait(timeout)
        return slot[1]


def _minidump(pid, path):
    """Writes a full memory dump of a (hung) process."""
    k, d = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("dbghelp", use_last_error=True)
    k.OpenProcess.restype = k.CreateFileW.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1FFFFF, False, pid)
    f = k.CreateFileW(ctypes.c_wchar_p(path), 0x40000000, 0, None, 2, 0x80, None)
    try:
        # full memory + handles + thread info
        return bool(h) and bool(d.MiniDumpWriteDump(ctypes.c_void_p(h), pid, ctypes.c_void_p(f), 0x2 | 0x4 | 0x1000, None, None, None))
    finally:
        for x in (f, h):
            if x and x != ctypes.c_void_p(-1).value:
                k.CloseHandle(ctypes.c_void_p(x))


def _tail(src, dst, size=5_000_000):
    with open(src, "rb") as s, open(dst, "wb") as o:
        s.seek(max(0, os.path.getsize(src) - size))
        o.write(s.read())


def clear_memory(timeout=20):
    """Deletes the pictures that the camera still holds in its memory, waiting to be collected.

    A picture is left there when its transfer never finished, for example because the SDK failed. The SDK then hangs
    soon after it connects (reproduced 4 times out of 5, 2026-12-17), or connects but never gets another picture.
    The SDK has no command for this on the Z5 II, so nikcam sends the camera's own (DeleteImagesInSdram, 0x90C3, with
    0 for "all") through Windows, without loading the SDK. Never raises: returns {"ok": bool, "response" or "error"}."""
    try:
        out = subprocess.run([EXE, "mtp", "0x90C3", "0"], capture_output=True, text=True, timeout=timeout,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout
        return json.loads(out.strip().splitlines()[-1])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}


class Camera:
    def __init__(self, on_event=None, on_status=None):
        self._event = on_event or (lambda e: None)
        self._status = on_status or (lambda s: None)
        self._lock = threading.RLock()          # one command at a time
        self._proc = None
        self._wanted = {}                       # settings to restore after a restart, in the order they were set
        self._live = False                      # whether live view should be on
        self._want_open = False
        self.device = None
        self.failures = []
        self.memory_cleared = None              # the answer to the last clear_memory()
        self.focus_moves = 0                    # every move wears the lens a little: keep an eye on it
        self.stalls = 0                         # times live view stopped without an error
        self._frame, self._frame_cv = None, threading.Condition()

    # ------------------------------------------------------------ process
    def _on_frame(self, f):
        with self._frame_cv:
            self._frame = f
            self._frame_cv.notify_all()

    def _start(self):
        """Starts the camera process. A leftover one from an earlier session would make the SDK hang, so end those first."""
        for pid, how in processes.end_leftovers(os.path.basename(EXE)):
            self._status(f"a camera process from an earlier session was still there: {how}")
        p = _Process(self._event, self._on_frame)
        if not p.ready.wait(START_TIMEOUT) or p.dead.is_set():
            if p.fatal:                                 # it said what's wrong, such as a missing SDK file
                self._end(p)
                raise CameraDown(p.fatal)
            self._proc = p
            self._collect(("start",))
            self._proc = None
            raise CameraDown("the Nikon SDK hung while starting" if self.failures[-1]["kind"] == "hang" else "the Nikon SDK crashed while starting")
        self._proc = p

    def _end(self, p):
        """Makes sure a camera process is really gone, also when the SDK is stuck in its own cleanup."""
        how = processes.end(p.p.pid, os.path.basename(EXE))
        if how not in ("gone", "ended"):
            self._status(f"the camera process would not end: {how}")
        return how

    def _raw(self, *words, timeout=None):
        """One command to the current process. CameraError = refused; None = the process failed."""
        msg = self._proc.call(*words, timeout=timeout or TIMEOUTS.get(words[0], DEFAULT_TIMEOUT))
        if msg is None:
            return None
        if not msg["ok"]:
            raise CameraError(msg["error"], msg.get("code"))
        return msg

    def _must(self, *words, timeout=None):
        msg = self._raw(*words, timeout=timeout)
        if msg is None:
            raise CameraDown(f"the camera process failed again during '{words[0]}'")
        return msg

    def command(self, *words, timeout=None):
        with self._lock:
            if self._proc is None:
                raise CameraError("not connected")
            msg = self._raw(*words, timeout=timeout)
            if msg is not None:
                return msg
            self._recover(words)
            raise CameraRestarted(f"the Nikon SDK failed during '{words[0]}'; the camera process was restarted")

    # ------------------------------------------------------------ recovery
    def _collect(self, words):
        """Saves what's needed to find out why the process failed, and makes sure it's gone."""
        p = self._proc
        hung = not p.dead.is_set()
        if not hung:
            try:
                p.p.wait(15)                            # Windows may still be writing its dump
            except subprocess.TimeoutExpired:
                pass
        kind = "hang" if hung else "killed" if p.p.returncode == 1 else "crash"     # 1: ended by another program, not by the SDK
        folder = os.path.join(FAILURES, datetime.now().strftime("%Y-%m-%dT%H-%M-%S") + "_" + kind)
        os.makedirs(folder, exist_ok=True)
        dump = None
        if hung:
            dump = os.path.join(folder, "nikcam.dmp")
            if not _minidump(p.p.pid, dump):
                dump = None
        ended = self._end(p)
        p.p.poll()
        if kind == "crash":
            pattern = os.path.join(os.environ.get("LOCALAPPDATA", ""), "CrashDumps", f"nikcam.exe.{p.p.pid}.dmp")
            for _ in range(20):
                found = glob.glob(pattern)
                if found:
                    dump = shutil.move(found[0], os.path.join(folder, "nikcam.dmp"))
                    break
                time.sleep(0.25)
        if os.path.exists(p.log):
            _tail(p.log, os.path.join(folder, "nikcam.log"))
        for f in sorted(glob.glob(os.path.join(SDK_LOGS, "Log_*.log")), key=os.path.getmtime)[-1:]:
            try:
                _tail(f, os.path.join(folder, "sdk.log"))
            except OSError:
                pass
        info = {"when": datetime.now().isoformat(timespec="seconds"), "kind": kind,
                "command": list(map(str, words)), "exit_code": f"{(p.p.returncode or 0) & 0xFFFFFFFF:#010x}",
                "ran_for_s": round(time.time() - p.started, 1), "camera": self.device, "live_view": self._live,
                "settings": self._wanted, "memory_dump": bool(dump), "process_end": ended}
        with open(os.path.join(folder, "failure.json"), "w", encoding="utf-8") as o:
            json.dump(info, o, indent=1)
        self.failures.append({**info, "folder": folder})
        return folder

    def _recover(self, words):
        self._status("the Nikon SDK failed; restarting it")
        folder = self._collect(words)
        last = None
        for attempt in range(1, MAX_RESTARTS + 1):
            try:
                self._start()
                self._connect()
                for name, value in self._wanted.items():
                    self._apply(name, value)
                if self._live:
                    self._must("lvstart")
                self._status("recovered")
                return
            except CameraError as e:
                last = e
                self._status(f"restart {attempt} of {MAX_RESTARTS} failed: {e}")
                if self._proc:
                    self._end(self._proc)
                time.sleep(2 * attempt)
        self._proc = None
        raise CameraDown(f"could not bring the camera back after {MAX_RESTARTS} tries ({last}). Switch the camera off "
                         f"and on, then connect again. Details are in {folder}")

    # ------------------------------------------------------------ connection
    def _connect(self):
        deadline = time.time() + 12             # a camera may take a moment to be listed again
        while True:
            devs = [d for d in self._must("devices")["devices"] if d["available"]]
            if self.device:
                devs = [d for d in devs if d["name"] == self.device["name"]]
            if devs:
                break
            if time.time() > deadline:
                raise CameraError("no camera found: check that it's on, connected by USB, and not used by another program")
            time.sleep(0.5)
        self.memory_cleared = clear_memory()
        if not self.memory_cleared.get("ok"):
            self._status(f"couldn't clear the camera's memory: {self.memory_cleared.get('error') or self.memory_cleared.get('response')}")
        self._must("connect", devs[0]["id"])
        self.device = devs[0]

    def open(self):
        with self._lock:
            if self._proc:
                return self.device
            self._wanted, self._live, self.device = {}, False, None
            try:
                self._start()
            except CameraDown as e:
                if not self.failures or "while starting" not in str(e):
                    raise
                self._status(f"{e}; trying once more")
                self._start()
            try:
                self._connect()
                self.set("Save Media", SAVE_TO_COMPUTER)        # otherwise pictures may only go to the memory card
            except CameraError:
                self._stop()
                raise
            return self.device

    def _stop(self):
        p, self._proc = self._proc, None
        if not p:
            return
        if p.call("quit", timeout=TIMEOUTS["quit"]) is not None:
            try:
                p.p.wait(10)
            except subprocess.TimeoutExpired:
                pass
        self._end(p)

    def close(self):
        with self._lock:
            if self._proc and self._live:
                try:
                    self._raw("lvstop")
                except CameraError:
                    pass
            self._live = False
            self._stop()
            with self._frame_cv:
                self._frame = None

    @property
    def live(self):
        return self._live

    @property
    def is_open(self):
        return self._proc is not None

    # ------------------------------------------------------------ settings
    def get(self, name):
        return self.command("get", name)

    def choices(self, name):
        return self.command("choices", name)

    def settings(self):
        return self.command("caps")["caps"]

    def _apply(self, name, value):
        """Sets a value again after a restart, and checks it."""
        if isinstance(value, str):
            value = self._index(name, value, self._must)
        self._must("set", name, value)
        self._verify(name, value, self._must)

    def _verify(self, name, value, ask):
        """The camera accepts a change before it has taken effect, so give it a moment to show up."""
        deadline = time.time() + 3
        while True:
            now = ask("get", name)
            got = now.get("index", now.get("value"))
            if float(got) == float(value):
                return
            if time.time() > deadline:
                raise CameraError(f"{name} was set to {value}, but the camera reports {got}")
            time.sleep(0.1)

    def _index(self, name, label, ask):
        """Where a choice such as "5.6" is in the list right now. The lists change: with a macro lens the camera
        shows the effective aperture, so the same place in the list is another f-number at another focus."""
        choices = ask("choices", name).get("choices")
        if not choices or label not in choices:
            raise CameraError(f"{name} can't be {label} now; the choices are {', '.join(map(str, choices or []))}")
        return choices.index(label)

    def label(self, name):
        """The current choice of a setting, as text or number."""
        v = self.choices(name)
        return v["choices"][v["index"]] if "choices" in v else v["value"]

    def set(self, name, value):
        """value: a choice as text ("5.6", "1/10"), or a number (for a list of choices: the place in the list)."""
        with self._lock:
            keep = value
            if isinstance(value, str):
                value = self._index(name, value, self.command)
            else:
                v = self.command("choices", name).get("choices")
                if v and isinstance(v[int(value)], str):
                    keep = v[int(value)]
            self.command("set", name, value)
            self._verify(name, value, self.command)
            self._wanted.pop(name, None)
            self._wanted[name] = keep

    # ------------------------------------------------------------ live view
    def start_live_view(self):
        with self._lock:
            self.command("lvstart")
            self._live = True

    def stop_live_view(self):
        with self._lock:
            self._live = False
            self.command("lvstop")
            with self._frame_cv:
                self._frame = None

    def frame(self, after=0.0, timeout=2.0):
        """The newest frame that arrived after the time `after`, or None."""
        with self._frame_cv:
            self._frame_cv.wait_for(lambda: self._frame and self._frame.time > after, timeout)
            return self._frame if self._frame and self._frame.time > after else None

    def live_frame(self, settle=0.0, timeout=3.0):
        """A frame taken at least `settle` seconds from now. If frames have stopped, live view is restarted."""
        for attempt in range(3):
            f = self.frame(after=time.time() + settle, timeout=timeout)
            if f:
                return f
            self.stalls += 1
            self._status(f"no live view picture for {timeout:.0f} s; restarting live view")
            with self._lock:
                self.command("lvstop")
                self.command("lvstart")
                self._live = True
        raise CameraError("live view does not deliver pictures")

    # ------------------------------------------------------------ focus
    def move_focus(self, way, steps):
        """way: "near" or "far". Returns True when the lens reached the end of its travel. Waits until it has stopped.
        Each separate move falls about 2 steps short, so go a long way in one move rather than many small ones."""
        self.focus_moves += 1
        return self.command("focus", way, int(steps), timeout=30)["end"]

    def home_focus(self):
        """Puts the lens at its near end stop, in three moves: there, back off, and touch it again. The second touch makes
        the result nearly independent of where the lens came from (spread 9 steps instead of 16, AF-S 60mm f/2.8G on
        FTZ). Many small steps for the second touch would give 6, but that's not worth the wear on the lens."""
        for size, back in ((32767, 300), (500, 0)):
            for _ in range(5):
                if self.move_focus("near", size):
                    break
            else:
                raise CameraError("the near end stop was not found")
            if back:
                self.move_focus("far", back)

    def autofocus_at(self, x, y):
        return self.command("af", int(round(x)), int(round(y)))

    # ------------------------------------------------------------ pictures
    @staticmethod
    def _settled(path, timeout=10):
        """Waits until the file is there and has stopped growing."""
        deadline, last = time.time() + timeout, None
        while True:
            size = os.path.getsize(path) if os.path.exists(path) else None
            if size and size == last:
                return
            if time.time() > deadline:
                raise CameraError(f"{path} did not arrive")
            last = size
            time.sleep(0.05)

    def capture(self, folder, name, autofocus=False):
        """Takes one picture and saves it as folder/name.nef (name without the extension). Never overwrites: raises
        FileExistsError before taking the picture. The file only gets its name once it has arrived and been checked.
        Returns {"path", "width", "height", "bits", "bytes", "ms"}."""
        if not name or os.path.basename(name) != name or any(c in name for c in '<>:"/\\|?*'):
            raise ValueError(f"not a usable file name: {name!r}")
        folder = os.path.abspath(folder)
        taken = [f for f in (os.listdir(folder) if os.path.isdir(folder) else ()) if os.path.splitext(f)[0].lower() == name.lower()]
        if taken:
            raise FileExistsError(f"{os.path.join(folder, taken[0])} already exists")
        incoming = os.path.join(folder, f".incoming-{os.getpid()}-{next(_numbers)}")
        os.makedirs(incoming)
        try:
            t0 = time.time()
            try:
                r = self.command("capture", incoming, int(bool(autofocus)))
                if len(r["files"]) != 1:
                    raise CameraError(f"expected one file, got {len(r['files'])}")
                src = os.path.join(incoming, os.path.basename(r["files"][0]))       # the SDK gives only the name
            except CameraRestarted:
                got = os.listdir(incoming)              # the picture may have arrived just before the failure
                if len(got) != 1:
                    raise
                src = os.path.join(incoming, got[0])
                r = {"ms": round((time.time() - t0) * 1000)}
            self._settled(src)
            info = nef.inspect(src) if src.lower().endswith(".nef") else {"bytes": os.path.getsize(src)}
            dst = os.path.join(folder, name + os.path.splitext(src)[1].lower())
            os.rename(src, dst)                         # on Windows this fails if the name has been taken meanwhile
            return {"path": dst, **info, "ms": r["ms"]}
        finally:
            try:
                os.rmdir(incoming)                      # stays, with what did arrive, if something went wrong
            except OSError:
                pass
