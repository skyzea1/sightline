"""What the user points at with the mouse while they say "this" or "here"."""
from __future__ import annotations

import re
import threading
import time

from .system import desktop

_POINTS = re.compile(
    r"\b(?:this|these|here|(?:that|those|the) ones?|(?:over|right|down|up) there|"
    r"(?:click|press|open|play|watch|see|read|select|look at|what(?:'s| is| are|s)|who(?:'s| is|s)) (?:on )?(?:that|those|there)|"
    r"(?:my|the) (?:mouse|cursor|pointer)|where i(?:'m| am)? (?:point|show|hover|plac|hold)\w*|(?:i'm|i am|im) (?:pointing|showing|hovering))\b", re.I)


def points(words: str) -> bool:
    """Could these words mean something that the mouse shows?"""
    return bool(_POINTS.search(words.replace("\u2019", "'")))


def resting(trail: list[tuple[float, int, int]], near: int = 14) -> tuple[int, int] | None:
    """Where the mouse stood longest, the later place when two are about equal. One that only circled around something: the middle of that."""
    if not trail:
        return None
    best, long, first = trail[-1], 0.0, 0
    for n in range(1, len(trail) + 1):
        if n == len(trail) or max(abs(trail[n][1] - trail[first][1]), abs(trail[n][2] - trail[first][2])) > near:
            stood = trail[n - 1][0] - trail[first][0]
            if stood >= 0.85 * long:
                best, long = trail[n - 1], max(stood, long)
            first = n
    if long < 0.2 and len(trail) > 2:
        xs, ys = sorted(p[1] for p in trail), sorted(p[2] for p in trail)
        return xs[len(xs) // 2], ys[len(ys) // 2]
    return best[1], best[2]


class Pointing:
    """Follows the mouse while the user speaks. `sent()` counts what Sightline itself did: from then on the mouse is not the user's."""
    LONGEST = 30.0

    def __init__(self, sent=lambda: 0, last_voice=lambda: 0.0):
        self.sent, self.last_voice = sent, last_voice
        self.trail: list[tuple[float, int, int]] = []
        self._turn = 0

    def start(self) -> None:
        """The user begins to speak."""
        self._turn += 1
        trail = self.trail = [(time.perf_counter(), *desktop.cursor())]
        threading.Thread(target=self._follow, args=(trail, self._turn, self.sent()), daemon=True).start()

    def _follow(self, trail: list, turn: int, sent: int) -> None:
        began = time.perf_counter()
        while turn == self._turn:
            time.sleep(0.04)
            now = time.perf_counter()
            if self.sent() != sent or now - began > self.LONGEST or now - max(began, self.last_voice()) > 1.2:
                return
            trail.append((now, *desktop.cursor()))

    def spot(self, spoken: bool) -> tuple[int, int] | None:
        """The place on the screen, or None when the mouse is on Sightline itself."""
        if spoken and self.trail:
            end = max(self.last_voice(), self.trail[0][0]) + 0.4       # afterwards the hand may already be on its way
            at = resting([p for p in list(self.trail) if p[0] <= end])
        else:
            at = desktop.cursor()
        if not at:
            return None
        window = desktop.root_at(*at)
        return at if window and desktop.pid_of(window) not in desktop.OWN_PIDS else None


def under(scene, at: tuple[int, int]):
    """The smallest thing on the list at that place, one with a name first."""
    there = [c for c in scene.controls if c.role != "document" and c.rect[0] <= at[0] < c.rect[2] and c.rect[1] <= at[1] < c.rect[3]]
    size = lambda c: (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1])
    return min((c for c in there if c.name), key=size, default=None)


def is_small(control, window) -> bool:
    """Small enough that its name says what is meant. Not a picture or a whole part of the page."""
    size = lambda r: max(0, r[2] - r[0]) * max(0, r[3] - r[1])
    return control.role != "image" and size(control.rect) < 0.05 * size(window.rect)


def mark(im, at: tuple[float, float]):
    """The picture with a ring around the place that the user points at."""
    from PIL import ImageDraw
    im = im.copy()
    draw, (x, y) = ImageDraw.Draw(im), at
    for r, width, colour in ((21, 7, "white"), (19, 3, "magenta")):
        draw.ellipse((x - r, y - r, x + r, y + r), outline=colour, width=width)
    return im
