"""python -m unittest discover tests     (no camera needed)"""
import os
import sys
import unittest

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nikcontrol.peaking import peaking  # noqa: E402
from nikcontrol.service import from_camera, to_camera  # noqa: E402

WHOLE = {"area": [6048, 4032], "centre": [3024, 2016]}
ZOOMED = {"area": [1024, 682], "centre": [4000, 1000]}


class Mapping(unittest.TestCase):
    def test_corners_and_centre(self):
        self.assertEqual(to_camera(WHOLE, 0, 0, 1024, 682), (0, 0))
        self.assertEqual(to_camera(WHOLE, 512, 341, 1024, 682), (3024, 2016))
        self.assertEqual(to_camera(ZOOMED, 512, 341, 1024, 682), (4000, 1000))

    def test_there_and_back(self):
        for info in (WHOLE, ZOOMED):
            x, y = to_camera(info, 300, 200, 1024, 682)
            px, py = from_camera(info, x, y, 1024, 682)
            self.assertAlmostEqual(px, 300)
            self.assertAlmostEqual(py, 200)

    def test_rotated_clicks(self):
        """A click on a marked spot of the rotated picture must lead back to that spot."""
        a = np.zeros((682, 1024), np.uint8)
        a[100, 800] = 1
        back = {0: lambda u, v: (u, v), 90: lambda u, v: (v, 1 - u), 180: lambda u, v: (1 - u, 1 - v), 270: lambda u, v: (1 - v, u)}
        for turn, k in ((0, 0), (90, 3), (180, 2), (270, 1)):
            r = np.rot90(a, k)
            y, x = np.argwhere(r)[0]
            u, v = back[turn]((x + .5) / r.shape[1], (y + .5) / r.shape[0])
            self.assertEqual((int(u * 1024), int(v * 682)), (800, 100), turn)


class Peaking(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(1)
        t = cv2.resize(rng.integers(60, 200, (341, 512), np.uint8).astype(np.uint8), (1024, 682), interpolation=cv2.INTER_NEAREST)
        soft = cv2.GaussianBlur(t, (0, 0), 5)
        t[:, :512] = soft[:, :512]                      # left half out of focus, right half sharp
        self.im = cv2.cvtColor(t, cv2.COLOR_GRAY2RGB)

    def test_marks_the_sharp_half(self):
        out, _ = peaking(self.im, 50, (255, 0, 0))
        hit = (out == (255, 0, 0)).all(axis=2)
        self.assertGreater(hit[:, 560:].mean(), 0.3)
        self.assertLess(hit[:, :460].mean(), 0.01)

    def test_ignores_noise(self):
        rng = np.random.default_rng(2)
        flat = np.tile(np.linspace(20, 200, 1024), (682, 1)) + rng.normal(0, 14, (682, 1024))
        flat = cv2.cvtColor(np.clip(flat, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2RGB)
        self.assertLess(peaking(flat, 50, (255, 0, 0))[1], 0.01)

    def test_sensitivity_marks_more(self):
        self.assertLess(peaking(self.im, 10, (255, 0, 0))[1], peaking(self.im, 90, (255, 0, 0))[1])


if __name__ == "__main__":
    unittest.main()
