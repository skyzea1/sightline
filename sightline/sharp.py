"""Undoes what a browser does to a small game: it draws the game enlarged, which blurs thin lines and mixes colours.

A game that was made for 768 pixels fills, say, 852 on the screen. Browsers enlarge by mixing neighbours in fixed shares, so the first picture can be
computed back almost exactly. Whether a picture was made that way shows in the picture itself: enlarging what was computed back gives the same picture
again only when the size and the place are right to the pixel. Where that does not hold, nothing is changed.
"""
from __future__ import annotations

import threading
from functools import lru_cache

import numpy as np

SLACK = 3                        # so many pixels may the found edge of a game lie outside of the true one, such as a thin frame


def widen(n: int, m: int) -> np.ndarray:
    """The shares by which n pixels become m."""
    at = np.clip((np.arange(m) + 0.5) * n / m - 0.5, 0, n - 1)
    low = np.minimum(at.astype(int), n - 2)
    u = np.zeros((m, n))
    u[np.arange(m), low] = 1 - (at - low)
    u[np.arange(m), low + 1] += at - low
    return u


@lru_cache(maxsize=24)
def undo(n: int, m: int) -> np.ndarray:
    """The way back from m pixels to n."""
    u = widen(n, m)
    p = np.linalg.solve(u.T @ u, u.T)
    p[np.abs(p) < 1e-6] = 0          # they change nothing, and numbers next to nothing make the processor several times slower
    return np.ascontiguousarray(p, np.float32)


def _edges(lines: np.ndarray, n: int) -> tuple[int, int, bool] | None:
    """Where n enlarged pixels begin and end along the first axis, and is that sure? None when nothing fits."""
    long, found = len(lines), []
    for a in range(SLACK + 1):
        for b in range(SLACK + 1):
            m = long - a - b
            if m <= n:
                continue
            part = lines[a:long - b]
            again = widen(n, m).astype(np.float32) @ (undo(n, m) @ part)
            found.append((float(np.percentile(np.abs(again - part), 99.9)), a, long - b))      # rounding alone leaves less than 1 everywhere
    found.sort()
    if not found or found[0][0] > 0.8:
        return None
    limit = max(1.3 * found[0][0], 0.5)
    if len(found) > 1 and found[1][0] >= limit:
        return *found[0][1:], True
    # A nearly empty picture fits in several ways. What lies outside of the game does not, so the widest is the best guess until more is seen
    return *max((f for f in found if f[0] < limit), key=lambda f: f[2] - f[1])[1:], False


class Sharp:
    """Finds out once how a game was enlarged, then gives each picture as the game drew it."""

    def __init__(self, size: tuple[int, int], on: bool = True):
        self.size, self.on = size, on                    # as the game drew it: width, height. Not on: pictures are only made to fit
        self.box: tuple[int, int, int, int] | None = None
        self.sure, self.count, self.looking = False, 0, None

    def ready(self, wide: int, high: int) -> None:
        """Works out beforehand what look() needs for a picture of this size, so that the game does not wait for it."""
        for n, m in zip(self.size, (wide, high)) if self.on else ():
            for less in range(2 * SLACK + 1):
                if n < m - less <= 3 * n:
                    undo(n, m - less)

    def draw(self, img: np.ndarray) -> np.ndarray:
        """The picture in the size of the game: computed back where that is possible, or else made smaller or larger."""
        import cv2
        if (img.shape[1], img.shape[0]) == self.size:
            return img
        if self.on and not self.sure and self.count < 1500:          # an empty or dark first picture does not say it all
            if not self.count:
                self.look(img)
            elif self.count % 4 == 0 and not (self.looking and self.looking.is_alive()):
                self.looking = threading.Thread(target=self.look, args=(img.copy(),), daemon=True)      # the game goes on meanwhile
                self.looking.start()
            self.count += 1
        if self.box:
            return self.back(img)
        return cv2.resize(img, self.size, interpolation=cv2.INTER_AREA if img.shape[1] > self.size[0] else cv2.INTER_LINEAR)

    def look(self, img: np.ndarray) -> bool:
        """Does this picture show how it was enlarged? Once that is sure it stays."""
        w, h = self.size
        if img.shape[1] <= w or img.shape[0] <= h or img.shape[1] > 3 * w:
            return False
        rows = img[SLACK:-SLACK][::29].transpose(1, 0, 2).reshape(img.shape[1], -1).astype(np.float32)
        across = _edges(rows, w)
        if not across:
            return False
        down = _edges(img[:, SLACK:-SLACK][:, ::29].reshape(img.shape[0], -1).astype(np.float32), h)
        if not down:
            return False
        if self.box is None or across[2] and down[2]:
            self.box = across[0], down[0], across[1], down[1]
        self.sure = across[2] and down[2]
        return True

    def back(self, img: np.ndarray) -> np.ndarray:
        import cv2
        l, t, r, b = self.box
        (w, h), wide, high = self.size, r - l, b - t
        half = (undo(h, high) @ img[t:b, l:r].reshape(high, -1).astype(np.float32)).reshape(h, wide, 3)
        done = (undo(w, wide) @ cv2.transpose(half).reshape(wide, -1)).reshape(w, h, 3)
        return cv2.transpose(cv2.convertScaleAbs(cv2.max(done, 0.0)))
