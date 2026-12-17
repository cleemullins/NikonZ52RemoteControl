"""Ending the camera process for certain.

The Nikon SDK can get stuck while a process is closing: its cleanup waits for threads that no longer exist. Windows then
counts the process as "already exiting" and refuses to end it, yet it keeps hold of the SDK, so every new camera process
hangs while starting, even after the camera has been switched off and on. Ending its last threads one by one does work.
"""
import ctypes
import os
import time
from ctypes import wintypes

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
for f in ("CreateToolhelp32Snapshot", "OpenThread", "OpenProcess"):
    getattr(k32, f).restype = wintypes.HANDLE


class _Process(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t), ("module", wintypes.DWORD),
                ("threads", wintypes.DWORD), ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * 260)]


class _Thread(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("tid", wintypes.DWORD), ("pid", wintypes.DWORD),
                ("base", wintypes.LONG), ("delta", wintypes.LONG), ("flags", wintypes.DWORD)]


def _list(kind, entry, first, following):
    snap = wintypes.HANDLE(k32.CreateToolhelp32Snapshot(kind, 0))
    out, e = [], entry()
    e.size = ctypes.sizeof(entry)
    try:
        more = first(snap, ctypes.byref(e))
        while more:
            out.append(entry.from_buffer_copy(e))
            more = following(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return out


def processes():
    """{pid: (name, parent pid)}"""
    return {p.pid: (p.name, p.parent) for p in _list(2, _Process, k32.Process32FirstW, k32.Process32NextW)}


def end(pid, name, wait=5.0):
    """Ends a process that has this name. Returns "gone", "ended", "ended by its threads", or "stuck"."""
    def there():
        return processes().get(pid, ("",))[0].lower() == name.lower()

    def until_gone(seconds):
        stop = time.time() + seconds
        while there():
            if time.time() > stop:
                return False
            time.sleep(0.1)
        return True
    if not there():
        return "gone"
    h = wintypes.HANDLE(k32.OpenProcess(1, False, pid))
    if h:
        k32.TerminateProcess(h, 1)
        k32.CloseHandle(h)
    if until_gone(wait):
        return "ended"
    for t in _list(4, _Thread, k32.Thread32First, k32.Thread32Next):
        if t.pid == pid:
            h = wintypes.HANDLE(k32.OpenThread(1, False, t.tid))
            if h:
                k32.TerminateThread(h, 1)
                k32.CloseHandle(h)
    return "ended by its threads" if until_gone(wait) else "stuck"


def end_leftovers(name):
    """Ends processes of this name whose parent no longer exists. Returns [(pid, what happened)]."""
    now = processes()
    return [(pid, end(pid, name)) for pid, (n, parent) in now.items() if n.lower() == name.lower() and parent not in now and pid != os.getpid()]
