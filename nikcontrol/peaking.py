"""Focus peaking that isn't fooled by noise."""
import cv2
import numpy as np


def _noise_floor(g, detail, bins=24):
    """How much 'detail' plain noise makes at each brightness, as a 256-entry table. Noise grows with ISO and
    differs between dark and bright areas, so it's measured in each frame: the flattest quarter of the pixels
    of each brightness range shows the noise there."""
    g, d = g[::3, ::3].ravel(), detail[::3, ::3].ravel()
    edges = np.unique(np.percentile(g, np.linspace(0, 100, bins + 1)))
    which = np.clip(np.searchsorted(edges, g, side="right") - 1, 0, max(0, len(edges) - 2))
    at, level = [], []
    for k in range(len(edges) - 1):
        s = d[which == k]
        if len(s) > 50:
            at.append((edges[k] + edges[k + 1]) / 2)
            level.append(np.percentile(s, 25))
    return np.interp(np.arange(256), at, level).astype(np.float32) if at else np.zeros(256, np.float32)


def peaking(rgb, sensitivity, colour):
    """Paints the sharpest edges. sensitivity: 0 (only the sharpest) .. 100 (nearly every edge)."""
    k = sensitivity / 100
    g = cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32), (0, 0), 1.0)
    detail = cv2.GaussianBlur(np.abs(cv2.Laplacian(g, cv2.CV_32F, ksize=3)), (0, 0), 1.2)
    near = cv2.GaussianBlur(g, (0, 0), 6)
    contrast = detail / (near + 24)                     # so that dark areas count as much as bright ones
    noise = _noise_floor(near, detail)[np.clip(near, 0, 255).astype(np.uint8)]
    mask = (contrast > 0.30 * (0.015 / 0.30) ** k) & (detail > noise * (7 - 4 * k))
    # a real edge is a run of pixels: drop specks
    n, label, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if n > 1:
        keep = stats[:, cv2.CC_STAT_AREA] >= 12
        keep[0] = False
        mask = keep[label]
    out = rgb.copy()
    out[mask] = colour
    return out, float(mask.mean())
