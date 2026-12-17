"""Focus stacking against a pretend camera: python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nikcontrol.camera import Camera, CameraRestarted  # noqa: E402
from nikcontrol.stack import Cancelled, find_focus, plan_stack, run_stack  # noqa: E402


class Pretend:
    """Keeps track of the lens, and can fail at a given picture."""
    _live = True

    def __init__(self, fail_at=()):
        self.pos, self.moves, self.at, self.taken, self.fail_at = 1234, [], [], 0, set(fail_at)

    def home_focus(self):
        self.pos = 0
        self.moves.append("home")

    def move_focus(self, way, n):
        self.pos += n if way == "far" else -n
        self.moves.append((way, n))
        return False

    def capture(self, folder, name):
        self.taken += 1
        if self.taken in self.fail_at:
            raise CameraRestarted("failed")
        os.makedirs(folder, exist_ok=True)
        p = os.path.join(folder, name + ".nef")
        with open(p, "x") as f:
            f.write(str(self.pos))
        self.at.append(self.pos)
        return {"path": p, "bytes": 1}

    def label(self, name):
        return name


class Lens:
    """Positions and end stop only. Autofocus puts it at the peak."""
    _live = True

    def __init__(self, peak):
        self.peak, self.pos, self.count = peak, 2500, 0

    def move_focus(self, way, n):
        self.count += 1
        if way == "near":
            end = self.pos <= n
            self.pos = max(0, self.pos - (n - 2))
            if end:
                self.pos = 0
            return end
        self.pos += n - 2
        return False

    home_focus = Camera.home_focus

    def autofocus_at(self, x, y):
        self.pos = self.peak
        return {"focused": True}

    def choices(self, name):
        return {"index": 0, "choices": [0, 320, 640, 1280]}

    def set(self, *a):
        pass

    command = set


class Stack(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.f = os.path.join(self.dir.name, "run")
        self.addCleanup(self.dir.cleanup)

    def run_one(self, cam, **k):
        return run_stack(cam, self.f, "a", start=1000, step=25, slices=4, settle_ms=0, **k)

    def test_only_ever_moves_outward_from_the_end_stop(self):
        c = Pretend()
        self.run_one(c)
        self.assertEqual(c.moves, ["home", ("far", 1000)] + [("far", 25)] * 3)
        self.assertEqual(c.at, [1000, 1025, 1050, 1075])
        self.assertEqual(sorted(os.listdir(self.f)), ["a.json", "a_f01.nef", "a_f02.nef", "a_f03.nef", "a_f04.nef"])

    def test_failure_takes_the_whole_stack_again(self):
        c = Pretend(fail_at=[3])
        r = self.run_one(c)
        self.assertEqual(len(r["failures"]), 1)
        self.assertEqual(c.at, [1000, 1025, 1000, 1025, 1050, 1075])
        self.assertEqual(sorted(os.listdir(os.path.join(self.f, "incomplete", "a_try1"))), ["a_f01.nef", "a_f02.nef"])
        with open(os.path.join(self.f, "a.json")) as f:
            self.assertEqual([x["focus"] for x in json.load(f)["files"]], [1000, 1025, 1050, 1075])

    def test_gives_up_after_three_tries(self):
        with self.assertRaises(CameraRestarted):
            self.run_one(Pretend(fail_at=[1, 2, 3]))

    def test_never_overwrites(self):
        self.run_one(Pretend())
        c = Pretend()
        with self.assertRaises(FileExistsError):
            self.run_one(c)
        self.assertEqual(c.moves, [])

    def test_cancel(self):
        stop = threading.Event()
        with self.assertRaises(Cancelled):
            self.run_one(Pretend(), cancel=stop, on_progress=lambda d, n, t: stop.set() if d == 2 else None)
        self.assertEqual(os.listdir(self.f), ["incomplete"])

    def test_finds_focus_with_few_moves(self):
        """A pretend lens whose small moves fall short, like the real one."""
        for peak in (900, 4280, 6111):
            for around, most in ((None, 14 + peak // 300 + 18), (peak + 60, 16), (peak - 90, 22)):
                c = Lens(peak)
                with mock.patch("nikcontrol.stack._look", lambda cam: 0.1 + 20 / (1 + ((cam.pos - cam.peak) / 10) ** 4)):
                    p = find_focus(c, 100, 100, around)
                self.assertLess(abs(p - peak), 12, (peak, around))
                self.assertLessEqual(c.count, most, (peak, around))

    def test_searches_everywhere_if_the_hint_is_wrong(self):
        c = Lens(4280)
        with mock.patch("nikcontrol.stack._look", lambda cam: 0.1 + 20 / (1 + ((cam.pos - cam.peak) / 10) ** 4)):
            self.assertLess(abs(find_focus(c, 100, 100, 2000) - 4280), 12)

    def test_plan(self):
        self.assertEqual(plan_stack(1000, 1100, 25), {"start": 950, "step": 25, "slices": 9})
        self.assertEqual(plan_stack(1100, 1000, 30, extra=0), {"start": 1000, "step": 30, "slices": 5})


if __name__ == "__main__":
    unittest.main()
