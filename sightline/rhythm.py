"""Eyes for rhythm games: where the next notes are and when they are due, told only from the picture.

Rings: circles that a larger ring closes in on, as in osu!. The note is due when the ring reaches the circle.
Lanes: notes that slide down in columns to a line, as in osu!mania or piano tiles. One key belongs to each column.

Nothing here knows a game, a song or a map. The size of the circles and the speed of the notes are learned from the first ones.
Times are in seconds, on the clock of the frames that are fed in. reflex.py moves the mouse and presses the keys.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from .shapes import spots

_ANGLES = 72
_TURN = np.linspace(0, 2 * np.pi, _ANGLES, endpoint=False)
_COS, _SIN = np.cos(_TURN).astype(np.float32), np.sin(_TURN).astype(np.float32)


@dataclass
class Note:
    x: float                     # in pixels of the picture that was fed in
    y: float
    due: float
    lane: int = 0
    seen: list = field(default_factory=list)       # (time of the frame, size of the ring or place on the way then)
    done: bool = False
    sure: bool = False
    end: float = 0.0             # a long note: when to let go


def grey(img: np.ndarray, step: int) -> np.ndarray:
    """The brightest channel, so that a ring of any colour stands out from a dark ground."""
    part = img[::step, ::step]
    if part.ndim == 2:
        return part.astype(np.float32)
    return np.maximum(np.maximum(part[..., 0], part[..., 1]), part[..., 2]).astype(np.float32)


def edges(g: np.ndarray, least: float, most: int = 30_000, new: np.ndarray | None = None, only: bool = False) -> tuple[np.ndarray, ...]:
    """Points where the brightness jumps: x, y, and the direction and the size of the jump. Those in `new` come first when there are too many."""
    gx, gy = np.zeros_like(g), np.zeros_like(g)
    gx[:, 1:-1] = g[:, 2:] - g[:, :-2]
    gy[1:-1] = g[2:] - g[:-2]
    size = gx * gx + gy * gy
    if only:
        size[~new] = 0
    at = np.flatnonzero(size > least * least)
    if len(at) > most:
        strong = size.ravel()[at] + (0 if new is None else new.ravel()[at] * 1e6)
        at = at[np.argpartition(strong, len(at) - most)[-most:]]
    y, x = np.divmod(at, g.shape[1])
    size = np.sqrt(size.ravel()[at])
    return x.astype(np.float32), y.astype(np.float32), gx.ravel()[at] / size, gy.ravel()[at] / size, size


def votes(e: tuple[np.ndarray, ...], r: float, shape: tuple[int, int]) -> np.ndarray:
    """How much of a circle of this radius lies around every point: about 1 for a full, clean one."""
    x, y, dx, dy = e[:4]
    high, wide = shape
    px, py = np.concatenate((x + dx * r, x - dx * r)), np.concatenate((y + dy * r, y - dy * r))
    px, py = (px + 0.5).astype(np.int32), (py + 0.5).astype(np.int32)
    ok = (px >= 0) & (px < wide) & (py >= 0) & (py < high)
    count = np.bincount(py[ok] * wide + px[ok], minlength=high * wide).reshape(high, wide).astype(np.float32)
    count[:, 1:-1] = count[:, 1:-1] + count[:, 2:] + count[:, :-2]
    count[1:-1] = count[1:-1] + count[2:] + count[:-2]
    return count / (2 * np.pi * r)


def peaks(field_: np.ndarray, least: float, apart: float, most: int) -> list[tuple[float, float, float]]:
    """The highest places, x, y and height, none nearer to a higher one than `apart`."""
    at = np.flatnonzero(field_ > least)
    if not len(at):
        return []
    order = at[np.argsort(-field_.ravel()[at])[:4000]]
    ys, xs = np.divmod(order, field_.shape[1])
    out: list[tuple[float, float, float]] = []
    free = np.ones(len(order), bool)
    while free.any() and len(out) < most:
        n = int(free.argmax())
        x, y = int(xs[n]), int(ys[n])
        near = (xs - x) ** 2 + (ys - y) ** 2 < apart * apart
        close = (np.abs(xs - x) <= 2) & (np.abs(ys - y) <= 2)
        weight = field_.ravel()[order[close]]
        out.append((float((xs[close] * weight).sum() / weight.sum()), float((ys[close] * weight).sum() / weight.sum()), float(field_[y, x])))
        free &= ~near
    return out


def around(g: np.ndarray, x: float, y: float, radii: np.ndarray, line: int, least: float) -> list[tuple[float, float, float, float]]:
    """Thin circles around this point: middle, radius, and how much of the way round they can be seen. The middle may lie a few pixels beside x,y."""
    high, wide = g.shape
    px = (x + np.outer(_COS, radii) + 0.5).astype(np.int32)
    py = (y + np.outer(_SIN, radii) + 0.5).astype(np.int32)
    inside = (px >= 0) & (px < wide) & (py >= 0) & (py < high)
    p = g[np.clip(py, 0, high - 1), np.clip(px, 0, wide - 1)]
    ridge = np.zeros_like(p)
    ridge[:, line:-line] = p[:, line:-line] - np.maximum(p[:, :-2 * line], p[:, 2 * line:])     # brighter than on both sides
    n = inside.sum(axis=0)
    hit = (ridge > least) & inside
    wider = hit.copy()                       # a thin line may lie a pixel or two further in or out at some angles
    for k in (1, 2):
        wider[:, k:] |= hit[:, :-k]
        wider[:, :-k] |= hit[:, k:]
    part = np.where(n > 0.4 * _ANGLES, wider.sum(axis=0) / np.maximum(n, 1), 0)
    strength = np.where(hit, ridge, 0).sum(axis=0)
    out = []
    left = part.copy()
    for _ in range(5):
        k = int(np.argmax(left * 1000 + np.minimum(strength / _ANGLES, 99)))
        if left[k] < 0.62:
            break
        left[max(k - 2 * line, 0):k + 2 * line + 1] = 0
        a, b = max(k - line - 1, 0), min(k + line + 2, len(radii))
        near = np.where(inside[:, a:b], ridge[:, a:b], 0)
        found = np.flatnonzero(near.max(axis=1) > least)
        weight = np.maximum(near[found], 0) ** 2
        far = (weight * radii[a:b]).sum(axis=1) / weight.sum(axis=1)
        for _again in range(2):              # far = size + dx * cos + dy * sin
            m = np.stack((np.ones(len(found)), _COS[found], _SIN[found]), axis=1)
            fit = np.linalg.lstsq(m, far, rcond=None)[0]
            good = np.abs(far - m @ fit) < 1.5
            if good.sum() < 0.35 * _ANGLES:
                break
            found, far = found[good], far[good]
        else:
            if len(found) > 0.55 * n[k]:
                out.append((x + float(fit[1]), y + float(fit[2]), float(fit[0]), len(found) / float(n[k])))
    return out


class Rings:
    """Feed it frames, and it keeps the list of notes that are coming."""
    FAR = 4.4                    # the ring is looked for up to so many radii away
    BURST = 0.25, 0.6            # a ball is not believed nearer to a circle that was hit than this, and fully from there on, in radii

    def __init__(self, apart: bool = False):
        self.apart = apart       # learn on a thread of its own, so that no frame is lost meanwhile
        self.pupil: Rings | None = None      # the one that learns there
        self.teacher: Rings | None = None    # for the pupil: the one that sees the spinners
        self.queue: deque = deque(maxlen=90)         # frames it has not looked at yet
        self.radius = 0.0        # of a circle, in pixels of the small picture. 0 until the first note has shown it
        self.speed = 0.0         # how fast a ring closes, in the same pixels per second
        self.step = 0
        self.notes: list[Note] = []
        self.trail: list[dict] = []          # before the speed is known: places, and the circles seen around them
        self.sizes: deque = deque(maxlen=40)         # what later notes say about the radius and the speed
        self.speeds: deque = deque(maxlen=40)
        self.wheel: list[tuple[float, float]] = []   # a ring that closes in on the middle of the picture, without a note there
        self.spin: tuple[float, float, float] | None = None          # where to turn the mouse in circles, and until when
        self.path: list[tuple[float, float, float]] = []             # where the ball of the slider was: time, x, y
        self.fresh = 0.0                     # when a note was last on the screen
        self.old: deque = deque()            # frames of the last second or two
        self.own = False                     # size and speed come from these notes, not from an earlier run
        self.checking_recall = False
        self.turn = 0                        # which sizes of circles it looks for in this frame
        self.patience = 1.5                  # without a note for so long, size and speed were wrong

    # --- one frame --------------------------------------------------------------------------
    def feed(self, t: float, img: np.ndarray) -> list[Note]:
        self.step = self.step or max(1, round(min(img.shape[0], img.shape[1]) / 500))
        g = grey(img, self.step)
        new = self._fresh(t, g)
        self.now = g
        self._wheel(t, g)
        if self.apart and not self.speed:
            self._teach(t, g)
        elif self.speed:
            self._watch(t, g, new)
            if self.coming():
                self.fresh = t
                if self.checking_recall:
                    self.checking_recall = False
                    self.close()
                    self.queue.clear()
            elif t - self.fresh > self.patience and len(self.sizes) < 5:         # nothing came of it: perhaps that was no note
                self.speed, self.trail, self.patience = 0.0, [], 1.5
                self.checking_recall = False
                self.sizes.clear()
                self.speeds.clear()
            elif self.checking_recall:
                # Browser titles can stay the same across maps. Keep learning
                # from the opening frames until the cached settings work.
                self._teach(t, g)
        else:
            self.fresh = t
            self._learn(t, g, new)
        self.notes = [n for n in self.notes if n.due > t - 0.5 and (n.sure or n.seen[-1][0] > t - 0.25)]
        return self.coming()

    def _teach(self, t: float, g: np.ndarray) -> None:
        """Hand the frame to the thread that learns, and take over what it has found out. It may find it out after the song has ended."""
        if not self.checking_recall:
            self.fresh = t
        p = self.pupil
        if p and p.speed and not p.thread.is_alive():
            self.radius, self.speed, self.notes, self.pupil = p.radius, p.speed, p.notes, None
            self.own = True
            self.fresh, self.patience = t, 1.5
            self.checking_recall = False
            self.queue.clear()
            return
        self.queue.append((t, g))
        if p is None or not p.thread.is_alive():
            p = self.pupil = Rings()
            p.step, p.queue, p.ended, p.teacher = self.step, self.queue, False, self
            p.thread = threading.Thread(target=p._study_apart, daemon=True)
            p.thread.start()

    def _study_apart(self) -> None:
        previous = -1.0
        while not self.speed and not self.ended:
            try:
                t, g = self.queue.popleft()
                latest = self.queue[-1][0] if self.queue else t
            except IndexError:
                time.sleep(0.002)
                continue
            # Animated intros can build up a backlog before the first note.
            # Thin stale frames to 30 Hz instead of learning a second behind.
            if latest - t > 0.05 and t - previous < 0.032 and not any(p["rings"] for p in self.trail):
                continue
            previous = t
            self._learn(t, g, self._fresh(t, g))

    def close(self) -> None:
        if self.pupil:
            self.pupil.ended = True
            self.pupil = None

    def recall(self, radius: float, speed: float, t: float) -> None:
        """It has played this song before, so it need not learn from the first notes again."""
        self.close()
        self.queue.clear()
        self.radius, self.speed, self.fresh, self.patience = radius, speed, t, 6.0
        self.trail, self.own = [], False
        self.checking_recall = self.apart

    def _fresh(self, t: float, g: np.ndarray) -> np.ndarray:
        """What was not there a moment ago: every note that is coming, but not the scenery."""
        life = min(3.2 * self.radius / self.speed, 2.0) if self.speed else 1.0
        while len(self.old) > 1 and self.old[1][0] <= t - life:
            self.old.popleft()
        new = np.abs(g - self.old[0][1]) > 5 if self.old else np.zeros(g.shape, bool)
        if not self.old or t - self.old[-1][0] > 0.05:
            self.old.append((t, g))
        return new

    def coming(self) -> list[Note]:
        # A slider's shrinking repeat marker can briefly look like a second
        # approach ring on the same beat. Prefer the longer track, including
        # after it was pressed, so the marker cannot reappear as a late tap.
        tracks = [n for n in self.notes if n.sure]
        return sorted((n for n in tracks if not n.done and not any(
            abs(other.due - n.due) < 0.045 and len(other.seen) >= max(8, 2 * len(n.seen))
            for other in tracks
        )), key=lambda n: n.due)

    def _wheel(self, t: float, g: np.ndarray) -> None:
        """Something to spin: a large ring that closes in on the middle, where no note is."""
        high, wide = g.shape
        unit = min(high, wide)
        best = None
        for down in (0.0, 0.016):            # osu! has its field a little below the middle
            x, y = wide / 2, high / 2 + down * unit
            if any((n.x / self.step - x) ** 2 + (n.y / self.step - y) ** 2 < (0.06 * unit) ** 2 for n in self.notes if n.sure):
                self.wheel = []
                return
            for ring in around(g, x, y, np.arange(unit * 0.12, unit * 0.48, 1.0, dtype=np.float32), 3, 6):
                if best is None or ring[3] > best[3]:
                    best = ring
                self.wheel.append((t, ring[2]))
        self.wheel = [w for w in self.wheel if w[0] > t - 0.7]
        if best is None or not self.wheel or len({w[0] for w in self.wheel}) < 10:
            return
        found = self._closing(self.wheel)
        # The ring of a note is quicker, and it is not seen from so far out.
        if found and max(w[1] for w in self.wheel) > 0.2 * unit and (not self.speed or found[0] < 0.75 * self.speed or found[2] > self.FAR * self.radius):
            self.spin = best[0] * self.step, best[1] * self.step, t + max(found[2] / found[0] * 0.95, 0.2)

    def _spinning(self, t: float, g: np.ndarray, x: float, y: float) -> bool:
        """This place belongs to a spinner. Its ring closes in too, and the trail of our own pointer draws a circle there: that is no note."""
        spin, unit = (self.teacher or self).spin, min(g.shape)
        return bool(spin) and t < spin[2] + 0.3 and np.hypot(x - spin[0] / self.step, y - spin[1] / self.step) < 0.08 * unit

    # --- a ball to follow -------------------------------------------------------------------
    def hold(self, t: float, x: float, y: float) -> None:
        """A note was pressed here. If it is a slider, a ball now runs away from it."""
        self.path = [(t, x / self.step, y / self.step)]

    def ball(self, t: float) -> tuple[float, float] | None:
        """Where the ball is in the newest frame. None while nothing moves there."""
        if not self.path or len(self.old) < 2 or not self.radius:
            return None
        g, r = self.now, self.radius
        before = next((f for when, f in reversed(self.old) if t - when > 0.03), None)
        if before is None:
            return None
        t0, x0, y0 = self.path[-1]
        vx, vy = self._pace()
        ahead = min(max(t - t0, 0.0), 0.12)
        x, y = x0 + vx * ahead, y0 + vy * ahead
        reach = int(r * 3.2)
        l, u = max(int(x) - reach, 0), max(int(y) - reach, 0)
        part, was = g[u:int(y) + reach, l:int(x) + reach], before[u:int(y) + reach, l:int(x) + reach]
        if min(part.shape) < r:
            return None
        e = edges(part, 12, 6000, np.abs(part - was) > 10, only=True)
        if len(e[0]) < 25:
            return None
        half, small = (e[0] / 2, e[1] / 2, e[2], e[3]), (part.shape[0] // 2 + 1, part.shape[1] // 2 + 1)
        # Ball and ring around it have one middle, whatever their sizes are. What stands still or runs straight does not add up.
        field_ = sum(np.minimum(votes(half, r * k / 2, small), 0.6) for k in (0.65, 0.8, 0.9, 1.0, 1.3, 1.6, 2.0, 2.4))
        ys, xs = np.mgrid[:small[0], :small[1]]
        far = np.hypot(2 * xs + l - x, 2 * ys + u - y)
        field_ = field_ * np.clip(1.25 - far / (1.7 * r), 0, 1)
        away = lambda px, py: np.clip((np.hypot(2 * xs + l - px, 2 * ys + u - py) / r - self.BURST[0]) / (self.BURST[1] - self.BURST[0]), 0, 1)
        if t - self.path[0][0] < 0.35:       # the circle that was hit bursts around its own middle, stronger than a quick ball that leaves it
            field_ = field_ * away(*self.path[0][1:])
            for n in self.notes:             # those that were hit just before still fade
                if n.done and n.sure and n.due > t - 0.35:
                    field_ = field_ * (0.15 + 0.85 * away(n.x / self.step, n.y / self.step))
        for n in self.coming()[:4]:          # and the rings of the next notes close in around theirs
            field_ = field_ * (0.4 + 0.6 * away(n.x / self.step, n.y / self.step))
        k = int(field_.argmax())
        if field_.ravel()[k] < 0.45:
            return None
        found = peaks(field_, float(field_.max()) * 0.999, r, 1)[0]
        x, y = 2 * found[0] + l, 2 * found[1] + u
        self.path.append((t, x, y))
        return x * self.step, y * self.step

    def _pace(self) -> tuple[float, float]:
        """How fast the ball moves now, in small pixels per second."""
        late = self.path[-5:]
        if len(late) < 2 or late[-1][0] - late[0][0] < 0.02:
            return 0.0, 0.0
        when, x, y = np.array(late, np.float64).T
        return float(np.polyfit(when - when[0], x, 1)[0]), float(np.polyfit(when - when[0], y, 1)[0])

    def _radii(self, r: float) -> tuple[np.ndarray, int]:
        line = max(2, round(r * 0.09))
        return np.arange(r * 1.0, r * self.FAR + 2 * line, 1.0, dtype=np.float32), line

    def _watch(self, t: float, g: np.ndarray, new: np.ndarray) -> None:
        e = edges(g, 9, new=new)
        r = self.radius
        # The rim of a circle has several edges, and the speed of a picture at half the size is enough to find the place.
        half, small = (e[0] / 2, e[1] / 2, e[2], e[3]), (g.shape[0] // 2 + 1, g.shape[1] // 2 + 1)
        rim = sum(votes(half, r * k / 2, small) for k in (0.88, 0.94, 1.0))
        places = [(2 * x, 2 * y) for x, y, _ in peaks(rim, 1.0, r * 0.15, 16)]
        for n in self.notes:                 # a circle under a slider or another circle is not always found again
            if not n.done and n.due > t and not any((n.x / self.step - x) ** 2 + (n.y / self.step - y) ** 2 < (0.3 * r) ** 2 for x, y in places):
                places.append((n.x / self.step, n.y / self.step))
        for n in self.coming()[:4]:          # notes on one heap: each lies a tenth of its size beside the one before
            for k in (-0.1, 0.1):
                places.append((n.x / self.step + k * r, n.y / self.step + k * r))
        radii, line = self._radii(r)
        rings: list[tuple[float, float, float, float]] = []
        for x, y in places:
            for ring in around(g, x, y, radii, line, 4):
                if ring[2] > r * 1.12 and not any(abs(ring[0] - o[0]) < 2 and abs(ring[1] - o[1]) < 2 and abs(ring[2] - o[2]) < 2 for o in rings):
                    rings.append(ring)
        for x, y, size, _ in rings:
            self._add(t, x * self.step, y * self.step, size)
        self._refine(t, g, e)

    def _refine(self, t: float, g: np.ndarray, e: tuple[np.ndarray, ...]) -> None:
        """The first note gives only a rough size and speed. Every later one makes them better."""
        life = 3 * self.radius / self.speed
        for n in self.coming()[:3]:
            if n.due - t > 0.3 * life and len(self.sizes) < 40:      # its ring is still far away from the circle
                high = int(self.radius * 1.3)
                line = self._outline(e, n.x / self.step, n.y / self.step, high)
                line[:int(self.radius * 0.7)] = 0
                top = np.flatnonzero((line[1:-1] >= line[:-2]) & (line[1:-1] >= line[2:]) & (line[1:-1] > 0.5 * line.max())) + 1
                if line.max() > 12 and len(top):
                    self.sizes.append(float(top.max()))
            when, size = np.array(n.seen, np.float64).T
            if len(when) >= 10 and len(when) % 5 == 0 and when[-1] - when[0] > 0.3 * life and len(self.speeds) < 40:
                m, c = np.polyfit(when - when[0], size, 1)
                if np.abs(size - c - m * (when - when[0])).max() < 2 and abs(-m / self.speed - 1) < 0.2:
                    self.speeds.append(-float(m))
        if len(self.sizes) >= 5:
            self.radius = float(np.median(self.sizes))
        if len(self.speeds) >= 2:
            self.speed = float(np.median(self.speeds))
        for n in self.notes:
            n.due = self._due(n)

    def _due(self, n: Note) -> float:
        return float(np.median([when + (size - self.radius) / self.speed for when, size in n.seen[-12:]]))

    def _add(self, t: float, x: float, y: float, size: float) -> None:
        reach, due = 0.4 * self.radius * self.step, t + (size - self.radius) / self.speed
        same = [n for n in self.notes if (n.x - x) ** 2 + (n.y - y) ** 2 < reach * reach and abs(n.due - due) < 0.045]
        if not same:
            self.notes.append(Note(x, y, due, seen=[(t, size)]))
            return
        n = min(same, key=lambda n: abs(n.due - due))
        if n.seen[-1][0] == t:
            return
        n.seen.append((t, size))
        k = min(len(n.seen), 20)
        n.x, n.y, n.due = n.x + (x - n.x) / k, n.y + (y - n.y) / k, self._due(n)
        if not n.sure and len(n.seen) >= 4 and t - n.seen[0][0] > 0.04:
            # A circle that stands still would be due later with every frame. This one must close in about as fast as the others.
            when, sizes = np.array(n.seen, np.float64).T
            n.sure = n.due - n.seen[0][0] > 0.9 * self.radius / self.speed and bool(abs(-np.polyfit(when - when[0], sizes, 1)[0] / self.speed - 1) < 0.35)

    # --- the first note ---------------------------------------------------------------------
    def _learn(self, t: float, g: np.ndarray, new: np.ndarray) -> None:
        """Find a circle that stays as it is, with a ring around it that closes in steadily."""
        e = edges(g, 9, 16_000, new, only=True)
        if len(e[0]) < 60:
            return
        high, small = min(g.shape), (g.shape[0] // 2 + 1, g.shape[1] // 2 + 1)
        half = e[0] / 2, e[1] / 2, e[2], e[3]
        # A third of the sizes in every frame: a circle stays for many frames, and each frame that is missed costs more than that.
        self.turn = (self.turn + 1) % 3
        for r in np.geomspace(high * 0.035, high * 0.13, 12)[self.turn::3]:
            for x, y, _ in peaks(votes(half, r / 2, small), 0.8, r / 2, 6):
                x, y = 2 * x, 2 * y
                p = next((p for p in self.trail if (p["x"] - x) ** 2 + (p["y"] - y) ** 2 < 25), None)
                if p is None:
                    p = {"x": x, "y": y, "seen": 0, "rings": [], "still": [], "last": t}
                    self.trail.append(p)
                p["seen"] += p["last"] != t or not p["seen"]
                p["last"] = t
        self.trail = [p for p in self.trail if p["last"] > t - 0.2 and not self._spinning(t, g, p["x"], p["y"])]
        radii = np.arange(high * 0.03, high * 0.45, 1.0, dtype=np.float32)
        most = int(high * 0.15)
        for p in sorted(self.trail, key=lambda p: -p["seen"])[:10]:
            rings = around(g, p["x"], p["y"], radii, 3, 4)
            if rings and p["seen"] < 6:      # the middle of the ring is the exact middle of the circle
                p["x"], p["y"] = rings[0][:2]
            p["rings"] = [x for x in p["rings"] if x[0] > t - 1.2] + [(t, x[2]) for x in rings]
            l, u = max(int(p["x"]) - most - 3, 0), max(int(p["y"]) - most - 3, 0)        # only what lies around this place
            near = edges(g[u:int(p["y"]) + most + 4, l:int(p["x"]) + most + 4], 9)
            p["still"] = p["still"][-9:] + [self._outline(near, p["x"] - l, p["y"] - u, most)]
            found = self._closing(p["rings"], opening=True)
            if not found or len(p["still"]) < 5:
                continue
            speed, at, size = found
            stays = np.quantile(np.stack(p["still"][-7:]), 0.25, axis=0)         # the closing ring is somewhere else in every frame
            stays[:int(high * 0.03)] = 0
            stays[max(int(size * 0.95), 0):] = 0
            top = np.flatnonzero((stays[1:-1] >= stays[:-2]) & (stays[1:-1] >= stays[2:]) & (stays[1:-1] > 0.65 * stays.max())) + 1
            if stays.max() < 8 or not len(top):
                continue
            r = float(top.max())             # the outer edge, not that of the number or the rim inside
            if not 0.25 < 3 * r / speed < 2.1 or max(x[1] for x in p["rings"]) < 1.6 * r or size - r < 0.6 * r:
                continue                     # a circle that shows up only when the ring is nearly closed is no note
            self.radius, self.speed = r, speed
            for when, ring in p["rings"]:
                if abs(ring - (size + speed * (at - when))) < 0.08 * r:
                    self._add(when, p["x"] * self.step, p["y"] * self.step, ring)
            self.trail = []
            return

    @staticmethod
    def _outline(e: tuple[np.ndarray, ...], x: float, y: float, most: int) -> np.ndarray:
        """For every radius up to `most`: how strong an edge runs around there, if it runs around most of the way."""
        dx, dy = e[0] - x, e[1] - y
        far = np.hypot(dx, dy)
        along = (far < most + 1) & (np.abs(dx * e[2] + dy * e[3]) > 0.95 * np.maximum(far, 1))
        size = (far[along] + 0.5).astype(int)
        turn = ((np.arctan2(dy[along], dx[along]) / (2 * np.pi) + 0.5) * _ANGLES).astype(int) % _ANGLES
        seen = np.zeros((most + 3, _ANGLES), np.float32)
        np.maximum.at(seen, (size, turn), e[4][along])
        return np.where((seen > 0).mean(axis=1) > 0.55, seen.mean(axis=1), 0)

    @staticmethod
    def _closing(rings: list[tuple[float, float]], opening: bool = False) -> tuple[float, float, float] | None:
        """The speed of a ring that gets smaller all the time, and one moment with its size then."""
        minimum = 5 if opening else 7
        if len(rings) < minimum:
            return None
        t, r = np.array(rings, np.float64).T
        i, j = np.triu_indices(len(t), 1)
        ok = t[j] - t[i] > 0.07
        i, j = i[ok][:4000], j[ok][:4000]
        if not len(i):
            return None
        speed = (r[i] - r[j]) / (t[j] - t[i])
        good = speed > 15
        i, speed = i[good], speed[good]
        if not len(i):
            return None
        error = np.abs(r[None, :] - (r[i][:, None] - speed[:, None] * (t[None, :] - t[i][:, None])))
        # Display refresh and capture can fall on different clocks. Allow
        # about half a display frame of jitter for a fast opening ring.
        tolerance = np.clip(0.6 + 0.012 * speed[:, None], 1.6, 3.8) if opening else 1.6
        off = error < tolerance
        count = off.sum(axis=1)
        best = int(count.argmax())
        if opening and minimum <= count[best] < 7:
            # The number and rim can tie the actual ring on a short track.
            tied = np.flatnonzero(count == count[best])
            best = int(tied[np.argmin((error[tied] * off[tied]).sum(axis=1))])
        mine = off[best]
        frames = len(set(t[mine]))
        if frames < minimum or t[mine].max() - t[mine].min() < 0.09 or t[mine].max() < t.max() - 0.05:
            return None
        since = np.unique(t[t >= t[mine].min()])
        if len(np.unique(t[mine])) < 0.7 * len(since):
            return None                      # a real ring is there in nearly every frame
        slope, start = np.polyfit(t[mine] - t[-1], r[mine], 1)
        # At 20–25 Hz a fast note can have only five usable frames.
        # Require continuous, tightly linear motion over a large distance.
        if frames < 7 and (frames != len(since) or r[mine].max() < 1.3 * r[mine].min()
                           or np.max(np.abs(r[mine] - start - slope * (t[mine] - t[-1]))) > min(3, 0.6 + abs(slope) * 0.01)):
            return None
        if slope > -15 or r[mine].max() < 1.12 * r[mine].min():
            return None
        return -float(slope), float(t[-1]), float(start)


class Lanes:
    """Notes that slide down side by side. It learns where the columns are, how fast the notes come, and where the line is."""

    def __init__(self, count: int):
        self.count = count
        self.step = 0
        self.speed = 0.0                     # small pixels per second
        self.line = 0.0                      # where a note is due
        self.tall = 0.0                      # the usual height of a note
        self.columns: list[tuple[float, float]] = []       # middle and width
        self.notes: list[Note] = []
        self.ground: np.ndarray | None = None
        self.old: deque = deque(maxlen=24)
        self.boxes: list = []                # of the frame before
        self.moves: list = []                # x, width, height, speed of boxes that slide down
        self.speeds: deque = deque(maxlen=30)        # of whole notes, better than from two frames
        self.heights: deque = deque(maxlen=200)
        self.painted = self.looked = 0.0

    def feed(self, t: float, img: np.ndarray) -> list[Note]:
        self.step = self.step or max(1, round(min(img.shape[0], img.shape[1]) / 500))
        g = grey(img, self.step)
        if self.speed:
            self._watch(t, g)
        else:
            self._learn(t, g)
        self.notes = [n for n in self.notes if max(n.due, n.end) > t - 0.3 and (n.sure or n.seen[-1][0] > t - 0.2)]
        return self.coming()

    def coming(self) -> list[Note]:
        return sorted((n for n in self.notes if n.sure and not n.done), key=lambda n: n.due)

    def _learn(self, t: float, g: np.ndarray) -> None:
        if not self.old or t - self.old[-1][0] > 0.09:
            self.old.append((t, g))
        if len(self.old) < 8:
            return
        if self.ground is None or t - self.painted > 0.8:           # what is there most of the time is the ground
            self.painted = t
            self.ground = np.median(np.stack([f for _, f in list(self.old)[::-2]]), axis=0)
        if t - self.looked < 0.014:          # on a fast screen the notes move by less than a pixel from frame to frame
            return
        self.looked = t
        high, wide = g.shape
        now = []
        for _, l, u, r, b, pixels, _, _ in spots((np.abs(g[::2, ::2] - self.ground[::2, ::2]) > 24).astype(np.uint8)):
            w, h = 2 * (r - l), 2 * (b - u)
            if 0.015 * wide < w < 0.3 * wide and h > 5 and 4 * pixels > 0.4 * w * h and u > 0 and 2 * b < high - 2:
                now.append((t, l + r, float(w), float(h), 2.0 * b))
        for _, x, w, h, b in now:
            for t0, x0, w0, h0, b0 in self.boxes:
                if abs(x - x0) <= 4 and abs(w - w0) <= 6 and abs(h - h0) <= 6 and 1 < b - b0 < 0.12 * high:
                    self.moves.append((x, w, h, (b - b0) / (t - t0), b0))
        self.boxes = now
        self.moves = self.moves[-400:]
        if len(self.moves) < 6 * self.count:
            return
        m = np.array(self.moves)
        speed = float(np.median(m[:, 3]))
        m = m[np.abs(m[:, 3] / speed - 1) < 0.35]
        width = float(np.median(m[:, 1]))
        xs = np.sort(m[np.abs(m[:, 1] - width) < 0.3 * width][:, 0])
        groups = [c for c in np.split(xs, np.flatnonzero(np.diff(xs) > 0.4 * width) + 1) if len(c) >= 3]
        if len(groups) != self.count:
            return
        self.columns = [(float(np.median(c)), width) for c in groups]
        self.tall = float(np.quantile(m[:, 2], 0.3))
        line = self._find_line(high)
        if not line:
            return
        self.line, self.speed = line, speed

    def _find_line(self, high: int) -> float:
        """A row, or a band of keys, that crosses every column in the lower part of the ground."""
        rows = []
        for x, w in self.columns:
            part = self.ground[:, int(x - 0.3 * w):int(x + 0.3 * w) + 1].mean(axis=1)
            jump = np.abs(np.concatenate(([0, 0], part[4:] - part[:-4], [0, 0])))
            rows.append(jump)
        across = np.min(np.stack(rows), axis=0)
        across[:int(0.45 * high)] = 0
        across[int(0.985 * high):] = 0
        if across.max() < 8:
            return 0.0
        strong = np.flatnonzero(across > 0.5 * across.max())
        first = strong[0]                    # the upper edge; its lower edge follows when it is a band of keys
        band = strong[strong < first + max(2.5 * self.tall, 12)]
        return float((band[0] + band[-1]) / 2)

    def _watch(self, t: float, g: np.ndarray) -> None:
        high = g.shape[0]
        for lane, (x, w) in enumerate(self.columns):
            l, r = max(int(x - 0.25 * w), 0), int(x + 0.25 * w) + 1
            there = np.abs(g[:, l:r] - self.ground[:, l:r]).mean(axis=1) > 18
            there[int(self.line - 0.3 * self.tall):] = False      # keys light up there
            edge = np.flatnonzero(np.diff(np.concatenate(([0], there.astype(np.int8), [0]))))
            for top, bottom in zip(edge[::2], edge[1::2]):
                if bottom - top < 0.4 * self.tall:
                    continue
                cut = bottom >= int(self.line - 0.3 * self.tall)       # it has reached the line, so its lower end cannot be seen
                self._add(t, lane, x, float(top), None if cut else float(bottom), high)

    def _add(self, t: float, lane: int, x: float, top: float, bottom: float | None, high: int) -> None:
        end = t + (self.line - top - self.tall / 2) / self.speed
        if bottom is None:
            for n in self.notes:             # a long note that is held now: only its upper end still tells something
                if n.lane == lane and n.end and (n.end - end > 3 or abs(n.end - end) < 0.15) and top > 0:
                    n.end = end
            return
        if top > 0:                          # it is on the screen from end to end
            self.heights.append(bottom - top)
            if len(self.heights) >= 20:
                self.tall = float(np.quantile(self.heights, 0.3))
        # The same note as in the frame before is where its speed has brought it since.
        same = [n for n in self.notes if n.lane == lane and 0 <= t - n.seen[-1][0] < 0.2]
        far = lambda n: abs(n.seen[-1][1] + self.speed * (t - n.seen[-1][0]) - bottom)
        n = min(same, key=far, default=None)
        if n and far(n) < max(0.8 * self.tall, 0.025 * self.speed):
            if n.seen[-1][0] == t:
                return
            n.seen.append((t, bottom))
        else:
            n = Note(x * self.step, self.line * self.step, 0.0, lane, [(t, bottom)])
            self.notes.append(n)
        if len(n.seen) >= 3 and t - n.seen[0][0] > 0.02:
            (t0, y0), (t1, y1) = n.seen[0], n.seen[-1]
            n.sure = n.sure or abs((y1 - y0) / (t1 - t0) / self.speed - 1) < 0.35
            if len(n.seen) % 10 == 0 and t1 - t0 > 0.12:
                when, y = np.array(n.seen, np.float64).T
                m = float(np.polyfit(when - when[0], y, 1)[0])
                if abs(m / self.speed - 1) < 0.35:
                    self.speeds.append((m, t1 - t0))
                    longest = sorted(self.speeds, key=lambda v: -v[1])[:9]
                    self.speed = float(np.median([v[0] for v in longest]))
        n.due = float(np.median([when + (self.line - y + self.tall / 2) / self.speed for when, y in n.seen[-12:]]))
        if bottom - top > 1.8 * self.tall:
            n.end = end if top > 0 else end + 5       # its upper end is not on the screen yet
