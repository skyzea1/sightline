"""Aim trainers such as Aim Lab: the game holds the pointer in the middle, and moving the mouse turns the view instead.

So nothing is ever "at x,y". Every target gets a direction in the world, in radians, and the mouse is moved by the counts that turn the view there.
How far one count turns depends on the game's sensitivity. That is measured first, with a few small moves. Only for aim trainers, never for games
against people.
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from functools import lru_cache
from math import atan2, cos, hypot, pi, sin
from pathlib import Path
from typing import NamedTuple

import numpy as np

TRAINERS = {"aimlab_tb.exe", "aimlab.exe", "aimlabs.exe", "fpsaimtrainer.exe", "fpsaimtrainer-win64-shipping.exe"}
_HUES = {"red": ((0, 7), (172, 180)), "orange": ((8, 21),), "yellow": ((22, 34),), "green": ((35, 80),), "cyan": ((81, 99),),
         "blue": ((100, 128),), "purple": ((129, 148),), "pink": ((149, 171),)}
_PLAIN = {"black": (0, 0, 0), "white": (255, 255, 255), "grey": (128, 128, 128)}         # these have no hue


def trainer(window) -> bool:
    return bool(window) and window.exe.lower() in TRAINERS


_GAME_WORDS = set("""i i'm im want need you to can could would will play playing this the that a an it its it's is game training round aim lab labs aimlab aimlabs trainer
    please and beat right as fast faster quick quickly possible okay ok now hey yo listen so uh um mean not click clicking just keep shooting shoot shot at
    ball balls target targets properly correctly well finish start starting begin go on continue them all every hit hitting for me again do doing what are with
    from until ends end over sight line sightline first person one same then way better come let's lets try carry""".split())
_GAME_ORDER = re.compile(r"\b(?:play\w*|shoot\w*|start\w*|begin|finish|continue|hit\w*|faster|fast|aim(?! ?labs?\b)|go on|carry on|keep)\b")
_NO_ORDER = re.compile(r"\b(?:don't|do not|not|stop|never) (?:\w+ )?(?:play|shoot|start|begin|hit|aim)")


def requested(task: str) -> bool:
    """"Play this game", "keep shooting at the balls": to play what is open. Not when another training, or anything else, is named."""
    text = " ".join(re.sub(r"[^a-z0-9' ]+", " ", task.lower().replace("\u2019", "'")).split())
    return bool(text) and set(text.split()) <= _GAME_WORDS and bool(_GAME_ORDER.search(text)) and not _NO_ORDER.search(text)


_STAY = re.compile(r"\b(?:don'?t|do not|never|stop|without|no) (?:\w+ ){0,2}?(?:look|turn|mov|shoot|go|spin|aim)(?:e|ing)? (?:the view |the camera |it )?(?:up|down|away|around|else\w*|any\w*|some\w*|every\w*|180|360|(?:at|to|in|into) the (?:sky|ceiling|floor|pillars?|walls?))\b"
                   r"|\b(?:only|just|stay|keep|remain|shoot|play|hit|aim|here)\b[^.!?]{0,30}\b(?:in|inside|within|on|at) (?:the |that |this )?(?:\w+ )?(?:cent(?:er|re|ral)|middle|square|box|region|area)\b", re.I)


def stays(task: str) -> bool:
    """"Only in the square, don't look around": the view is not to leave the place where the targets come up."""
    return bool(_STAY.search(task.replace("\u2019", "'")))


_ROAM = re.compile(r"\b(?:180|360)\b|\bbehind (?:me|you|us|the player)\b|\ball around\b|\bon (?:all|every) sides?\b|\b(?:every|all) directions?\b"
                   r"|\b(?:look|turn|spin)(?:ing)? (?:all )?(?:around|everywhere)\b", re.I)
_NOT = re.compile(r"\b(?:don'?t|do not|never|stop|without|no|not|isn'?t|aren'?t|why|keeps?|shouldn'?t|doesn'?t|it'?s|you'?re|still)\b", re.I)


def roams(task: str) -> bool:
    """Targets come up all around the player, as in Spidershot 180. Nearly everywhere else they stay in front, so only the user or the name of the
    training opens the view. "Don't turn 360" does not."""
    task = task.replace("\u2019", "'")
    if stays(task):
        return False
    return any(_ROAM.search(part) and not _NOT.search(part) for part in re.split(r"[.!?]", task))


_SOMETHING_ELSE = re.compile(r"\W*(?:next task|start training)\W*", re.I)
_ANY_WILL_DO = re.compile(r"\b(?:next|another|more|several|any\w*|random|routine|playlist|all|every|different|other|some\w*|few|start training|two|three|four|five|six games|\d+ (?:games|trainings|tasks))\b", re.I)


def strays(task: str, name: str | None) -> bool:
    """A button that begins whichever training comes next, while the user asked for a certain one."""
    return bool(name and _SOMETHING_ELSE.fullmatch(name)) and not _ANY_WILL_DO.search(task)


@dataclass
class Blob:
    x: float                     # from the middle of the picture, right and down
    y: float
    wide: float
    high: float
    full: float = 0.785          # how much of its box it fills

    @property
    def half(self) -> float:
        return min(self.wide, self.high) / 2


class Look(NamedTuple):
    """How the targets look. Without a hue, every shade of the colour will do."""
    colour: str
    dark: int = 165              # how dark their dark side is
    hue: int | None = None
    strong: int = 120            # how pale it may get
    rgb: tuple[int, int, int] | None = None      # the very colour, when it is known
    near: int = 0                # above 0: found by that colour, at most so far off, because the hue does not tell it from the rest
    form: int = 0                # 0: discs, rings and bodies. 1: also boxes, triangles and the like. 2: any shape, such as a star. 3: figures with a head, to be shot in the head
    back: tuple[int, int, int] | None = None     # for balls of a few pixels: the colour of the wall that they are on
    size: float = 0.0            # and how many pixels wide they are
    lit: bool = False            # a ball that has this colour only on top, where the light falls: its shaded half is hardly told from the wall

    @property
    def exact(self) -> bool:
        """Found by more than its colour, so nothing else is taken for it."""
        return bool(self.back) or self.lit or self.form == 3

    @property
    def plain(self) -> bool:
        """Black, white, grey, or nearly so."""
        return not self.exact and (self.colour in _PLAIN or bool(self.rgb) and max(self.rgb) - min(self.rgb) < 60)

    def like(self, other: "Look") -> bool:
        if self.form == 3 or other.form == 3:
            return self.form == other.form
        if self.lit or other.lit:
            return self.lit and other.lit and _off(self.rgb, other.rgb) <= 30
        if self.back or other.back:
            return bool(self.back and other.back) and _off(self.back, other.back) <= 30 and _off(self.rgb, other.rgb) <= 30
        if bool(self.near) != bool(other.near):      # one found by its colour, the other by its hue
            exact, other = (self, other) if self.near else (other, self)
            strong = max(exact.rgb) - min(exact.rgb) > 0.4 * max(exact.rgb)
            return strong and (_apart(_hue_of(exact.rgb), other.hue) <= 5 if other.hue is not None else exact.colour == other.colour)
        if self.near:
            return bool(self.rgb and other.rgb) and _off(self.rgb, other.rgb) <= min(max(min(self.near or 30, other.near or 30), 8), 40)
        if self.hue is None or other.hue is None:
            return self.colour == other.colour
        return _apart(self.hue, other.hue) <= 3  # 99 is called cyan and 100 blue, and yet they are one


def _hue_of(rgb) -> int:
    import cv2
    return int(cv2.cvtColor(np.uint8([[rgb]]), cv2.COLOR_RGB2HSV)[0, 0, 0])


def _off(one, two) -> int:
    return max(abs(a - b) for a, b in zip(one, two))


def _apart(a: int, b: int) -> int:
    return abs((a - b + 90) % 180 - 90)


def look_of(rgb) -> Look:
    """How targets look that were given this colour."""
    import cv2
    rgb = tuple(int(c) for c in rgb)
    hue, strong, light = (int(v) for v in cv2.cvtColor(np.uint8([[rgb]]), cv2.COLOR_RGB2HSV)[0, 0])
    name = next(n for n, ranges in _HUES.items() if any(low <= hue <= high for low, high in ranges))
    if strong >= 120 and light >= 100:
        return Look(name, 165 if light >= 200 else 90, hue, max(100, strong // 2), rgb)
    if max(rgb) - min(rgb) < 25:
        name = "black" if light < 60 else "white" if light > 200 else "grey"
    return Look(name, rgb=rgb, near=30)


def named_look(name: str) -> Look | None:
    return look_of(_PLAIN[name]) if name in _PLAIN else Look(name) if name else None


SETTINGS = Path.home() / "AppData/LocalLow/Statespace/aimlab_tb/Users"


def set_colour(window, folder: Path | None = None) -> Look | None:
    """The colour that the user gave the targets in Aim Lab's own settings. A training may still have its own, so this is only where to begin."""
    if not window or not window.exe.lower().startswith("aimlab"):
        return None
    try:
        users = folder or SETTINGS
        name = "WindowsPlayer_PlayerSettingsData.json"
        # Signed-out rounds update UserDefault, leaving the last account's file in Users unchanged.
        files = [*users.parent.glob(f"UserDefault/{name}"), *users.glob(f"*/{name}")]
        file = max(files, key=lambda f: f.stat().st_mtime_ns)
        c = re.search(r'"target"\s*:\s*\{\s*"TargetColor"\s*:\s*(\{[^{}]*\})', file.read_text("utf-8", "replace"))
        c = json.loads(c[1])
        rgb = [float(c[k]) for k in "rgb"]
        rgb = [v if max(rgb) > 1 else 255 * v for v in rgb]          # it writes both 1.0 and 255.0
        return look_of([min(max(round(v), 0), 255) for v in rgb])
    except (OSError, ValueError, KeyError, TypeError):               # none there, or another version of the game
        return None


def playfield(img: np.ndarray, aimlab: bool, overlays, gun: bool = True, begins: bool = False) -> np.ndarray:
    """Hide the score, and the swaying weapon too when `gun`. That covers places where targets come up, and not every training has the same weapon in the
    same place, so it is only for targets as grey or black as a weapon is. `begins`: also "Click to begin" and the big digits that count down there."""
    if not aimlab and not overlays:
        return img
    import cv2
    field = img.copy()
    # Neutral areas joined to the picture edge are too large to be targets, even for grey.
    if aimlab:
        h, w = field.shape[:2]
        field[:round(0.105 * h)] = 127
        if begins:
            field[:round(0.35 * h), round(w / 2 - 0.16 * h):round(w / 2 + 0.16 * h)] = 127
        # The weapon is anchored to the crosshair and scales with the height of the view.
        if gun:
            there = np.array([(0.08, 0.055), (0.32, 0.055), (0.54, 0.5), (0.045, 0.5)])
            cv2.fillConvexPoly(field, np.int32(there * h + (w / 2, h / 2)), (127, 127, 127))
    for l, t, r, b in overlays:
        field[t:b, l:r] = 127
    return field


_AROUND = np.linspace(0, 2 * np.pi, 12, endpoint=False)


def dots(img: np.ndarray, rgb, near: int = 70) -> list[tuple[Blob, tuple[int, int, int]]]:
    """Balls of a few pixels that have this colour where the light falls on them, and the colour of the even ground around each."""
    import cv2
    mask = cv2.inRange(img, tuple(max(c - near, 0) for c in rgb), tuple(min(c + near, 255) for c in rgb))
    s = cv2.connectedComponentsWithStats(mask, connectivity=8)[2][1:]
    w, h = s[:, 2], s[:, 3]
    s = s[(w >= 4) & (w <= 18) & (h >= 2) & (h <= 1.3 * w + 1) & (s[:, 4] > 0.55 * w * h)]
    if not len(s):
        return []
    tall, wide = mask.shape
    w = s[:, 2].astype(float)
    x, y = s[:, 0] + w / 2, s[:, 1] + w / 2      # the lower half is in the shade, so only the width tells its size
    r = (w / 2 + 4)[:, None]
    ring = img[np.clip((y[:, None] + r * np.sin(_AROUND)).astype(int), 0, tall - 1), np.clip((x[:, None] + r * np.cos(_AROUND)).astype(int), 0, wide - 1)].astype(int)
    back = np.median(ring, axis=1)
    # A health bar above it may be in the way of the ring.
    good = ((np.abs(ring - back[:, None]).max(axis=2) < 30).mean(axis=1) >= 0.7) & (np.abs(back - np.array(rgb)).max(axis=1) > near + 20)
    return [(Blob(float(x[n] - wide / 2), float(y[n] - tall / 2), float(w[n]), float(w[n])), tuple(int(v) for v in back[n])) for n in np.flatnonzero(good)]


def bars(img: np.ndarray, found: list[Blob]) -> list[bool]:
    """Which of these have a health bar above them: a thin level line, green to red. Such a target takes many hits."""
    import cv2
    tall, wide = img.shape[:2]
    out = []
    for b in found:
        x, y, r = b.x + wide / 2, b.y + tall / 2, b.wide / 2
        x0, x1 = max(int(x - 1.6 * r - 3), 0), min(int(x + 1.6 * r + 4), wide)
        y0, y1 = max(int(y - 2.2 * r - 9), 0), max(int(y - r), 0)
        if x1 - x0 < 6 or y1 - y0 < 3:
            out.append(False)
            continue
        hsv = cv2.cvtColor(img[y0:y1, x0:x1].copy(), cv2.COLOR_RGB2HSV)
        line = ((hsv[..., 0] <= 75) | (hsv[..., 0] >= 172)) & (hsv[..., 1] > 130) & (hsv[..., 2] > 80)
        rows = line.sum(axis=1)
        thick = int((rows >= 3).sum())
        out.append(bool(rows.max() >= max(3, 0.25 * r) and 1 <= thick <= max(4, 0.5 * r)))
    return out


def under(img: np.ndarray, look: Look) -> Blob | None:
    """The tiny ball that the crosshair lies on. The white cross runs into the white ball, so it is found by all that is neither cross nor wall."""
    import cv2
    tall, wide = img.shape[:2]
    n = int(look.size + 16)
    part = img[tall // 2 - n:tall // 2 + n, wide // 2 - n:wide // 2 + n]
    at = np.arange(2 * n) - n + 0.5
    part = part.astype(np.int16)
    off = np.abs(part - np.array(look.back, np.int16)).max(axis=2)
    lit = np.abs(part - np.array(look.rgb, np.int16)).max(axis=2) < _off(look.rgb, look.back) - 25       # not the dark lines of the cross
    cross = (np.abs(at)[None, :] < 2) & (np.abs(at)[:, None] < 14) | (np.abs(at)[:, None] < 2) & (np.abs(at)[None, :] < 14)
    cross &= (np.abs(at)[None, :] > 2) | (np.abs(at)[:, None] > 2)
    bar = part.max(axis=2) - part.min(axis=2) > _off(look.back, (sum(look.back) // 3,) * 3) + 45
    # The lit half says where it is. The shaded one is hardly darker than the next tile of the wall, so it says nothing.
    ball = np.where(cross | bar, 0.0, np.where(lit, 1.0, np.where(off < 14, -1.0, 0.0))).astype(np.float32)
    if (ball > 0).sum() < 0.08 * look.size ** 2 or (ball > 0).sum() > 3 * look.size ** 2:
        return None
    k = int(look.size) + 2 | 1
    ys, xs = np.mgrid[:k, :k] - k // 2
    disc = (np.hypot(xs, ys) <= look.size / 2).astype(np.float32)
    fits = cv2.filter2D(ball, -1, disc, borderType=cv2.BORDER_CONSTANT)
    best = float(fits.max())
    if best < 0.1 * disc.sum():
        return None
    ys, xs = np.nonzero(fits >= best - 0.5)
    return Blob(float(at[xs].mean()), float(at[ys].mean()), look.size, look.size)


def tiny(img: np.ndarray, want: Look | None) -> Look | None:
    """The look of balls that are only a few pixels wide: three or more of one size, on one wall in front, or fewer when each has a health bar.
    Stars and glints are of all sizes, and on anything."""
    if not want or not want.rgb:
        return None
    tall, wide = img.shape[:2]
    found = [(b, c) for b, c in dots(img, want.rgb) if hypot(b.x / wide, b.y / tall) < 0.46]
    best = None
    found = [(b, c) for b, c in found if max(c) >= 45]       # not the stars of a black sky
    for _, back in sorted(found, key=lambda one: hypot(one[0].x, one[0].y))[:40]:
        same = [b for b, c in found if _off(c, back) <= 25]
        if not 3 <= len(same) <= 25 and not (len(same) < 3 and all(bars(img, same))) or max(b.wide for b in same) > 1.8 * min(b.wide for b in same):
            continue
        score = sum(1 - hypot(b.x / wide, b.y / tall) for b in same)
        if best is None or score > best[0]:
            best = score, back, float(np.median([b.wide for b in same]))
    return Look(want.colour, want.dark, want.hue, want.strong, want.rgb, 70, 0, *best[1:]) if best else None


@lru_cache(maxsize=256)
def _cap(size: int) -> np.ndarray:
    """What belongs to the lit cap of a ball so many half pixels wide (1), and what lies right around it (-1)."""
    r = size / 4
    n = int(r + 3)
    ys, xs = np.mgrid[-n:n + 1, -n:n + 1].astype(float)
    far, low = np.hypot(xs, ys), -0.28 * r       # so far down it has the colour. A little further it depends on the light
    return np.where((far <= r - 0.3) & (ys <= low), 1.0, np.where((far > r + 0.7) & (far <= r + 3) & (ys <= low), -1.0, 0.0)).astype(np.float32)


def _at_cross(img: np.ndarray, rgb, near: int, size: float = 0.0) -> Blob | None:
    """The lit ball that the crosshair lies on or touches. What the cross hides counts neither for it nor against it."""
    import cv2
    tall, wide = img.shape[:2]
    reach, most = (34, min(round(1.25 * size) + 1, 64)) if size else (46, 56)
    n = reach + most // 2 + 4
    if tall < 2 * n or wide < 2 * n:
        return None
    part = img[tall // 2 - n:tall // 2 + n, wide // 2 - n:wide // 2 + n]
    mask = cv2.inRange(part, tuple(max(c - near, 0) for c in rgb), tuple(min(c + near, 255) for c in rgb))
    is_ = np.where(mask > 0, 1.0, -1.0).astype(np.float32)
    is_[n - 14:n + 14, n - 3:n + 3] = 0
    is_[n - 3:n + 3, n - 14:n + 14] = 0
    if (is_ > 0).sum() < 6:
        return None
    known = np.abs(is_)
    sizes = [size * k for k in (0.8, 0.9, 1.0, 1.1, 1.25)] if size else [11 * 1.16 ** k for k in range(12)]
    best = None
    for d in sorted({min(max(round(2 * d), 22), 2 * most) for d in sizes}):
        k = _cap(d)
        full, body = np.abs(k), np.maximum(k, 0)
        got = cv2.filter2D(is_, -1, k, borderType=cv2.BORDER_CONSTANT)[n - reach:n + reach, n - reach:n + reach]
        of = cv2.filter2D(known, -1, full, borderType=cv2.BORDER_CONSTANT)[n - reach:n + reach, n - reach:n + reach]
        seen = cv2.filter2D(known, -1, body, borderType=cv2.BORDER_CONSTANT)[n - reach:n + reach, n - reach:n + reach]
        good = (got > 0.74 * of) & (of > 0.35 * full.sum()) & (seen > 0.25 * body.sum())
        if not good.any():
            continue
        score = np.where(good, got * (got / np.maximum(of, 1)) ** 3, 0)       # all around it must fit, or a larger one would do as well
        top = float(score.max())
        if best is None or top > best[0]:
            ys, xs = np.nonzero(score >= 0.97 * top)
            best = top, float(xs.mean()) - reach + 0.5, float(ys.mean()) - reach + 0.5, d / 2
    if not best:
        return None
    b = Blob(best[1], best[2], best[3], best[3])
    ys, xs = np.mgrid[-n:n, -n:n] + 0.5
    cap = (np.hypot(xs - b.x, ys - b.y) < b.half - 0.5) & (is_ > 0)
    light = part.max(axis=2)[cap]
    return b if len(light) >= 6 and np.percentile(light, 90) - np.percentile(light, 10) > 22 else None      # a bright spot on the floor is evenly bright


def lit_balls(img: np.ndarray, rgb, least: int = 11, close: bool = False, size: float = 0.0) -> list[Blob]:
    """Balls that are lit from above. Only the cap has their colour, brightest at the top, and it tells how big the whole ball is.
    `close`: only around the crosshair, which is quick. `size`: how big it was a moment ago."""
    import cv2
    tall, wide = img.shape[:2]
    if close and tall > 520 and wide > 720:
        t, l = tall // 2 - 220, wide // 2 - 320
        return lit_balls(img[t:t + 440, l:l + 640], rgb, least, size=size)
    if tall < 100 or wide < 100:
        return []
    out: list[Blob] = []
    for near in (100, 60):                       # the lower half may be as bright as this as well, or the wall
        if out:
            break
        if here := _at_cross(img, rgb, near, size):
            out.append(here)
        mask = cv2.inRange(img, tuple(max(c - near, 0) for c in rgb), tuple(min(c + near, 255) for c in rgb))
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=4)
        w, h = stats[:, 2], stats[:, 3]
        for n in np.flatnonzero((w >= least) & (w <= 160) & (h >= 0.18 * w) & (h <= 0.95 * w) & (h >= 3)):
            if not n:
                continue
            x, y, w_, h_, _ = (int(v) for v in stats[n])
            whole = float(w_) if h_ >= w_ / 2 else w_ * w_ / (4 * h_) + h_
            if whole > 1.6 * w_:
                continue
            cap = labels[y:y + h_, x:x + w_] == n
            ys, xs = np.mgrid[:h_, :w_] + 0.5
            ideal = np.hypot(xs - w_ / 2, ys - whole / 2) <= whole / 2
            if (cap & ideal).sum() < 0.7 * (cap | ideal).sum():
                continue
            light = img[y:y + h_, x:x + w_].max(axis=2).astype(float)
            third = max(h_ // 3, 1)
            top, low = light[:third + 1][cap[:third + 1]], light[-third:][cap[-third:]]
            if not len(top) or not len(low) or top.mean() - low.mean() < 12:
                continue                         # evenly bright: a sign, a letter, a lamp
            b = Blob(x + w_ / 2 - wide / 2, y + whole / 2 - tall / 2, whole, whole)
            if all(hypot(b.x - o.x, b.y - o.y) > max(b.wide, o.wide) / 2 for o in out):
                out.append(b)
    return out


def lit(img: np.ndarray, want: Look | None) -> Look | None:
    """The look of balls lit from above, when some are there, of one size and not far from the middle."""
    if not want or not want.rgb:
        return None
    tall, wide = img.shape[:2]
    found = [b for b in lit_balls(img, want.rgb) if hypot(b.x / wide, b.y / tall) < 0.46]
    if not 1 <= len(found) <= 12 or max(b.wide for b in found) > 2.5 * min(b.wide for b in found):
        return None
    return Look(want.colour, want.dark, want.hue, want.strong, want.rgb, lit=True)


def heads(img: np.ndarray, rgb, least: int = 30) -> list[tuple[Blob, bool]]:
    """The heads of all figures of this strong colour, and whether the whole figure below can be told. They walk in groups and hide one another,
    so each bump on top of a group is a head. Their shaded side has the same hue and is as strong, which nothing painted on the houses is."""
    import cv2
    hue = _hue_of(rgb)
    hsv = cv2.cvtColor(img, cv2.COLOR_RGB2HSV)
    mask = cv2.inRange(hsv, (max(hue - 7, 0), 180, 90), (min(hue + 7, 179), 255, 255))
    if hue < 7 or hue > 172:
        mask |= cv2.inRange(hsv, ((hue - 7) % 180, 180, 90) if hue < 7 else (0, 180, 90), (179, 255, 255) if hue < 7 else ((hue + 7) % 180, 255, 255))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 1), np.uint8))        # a head may float a few pixels above its body
    tall, wide = mask.shape
    mid = np.s_[tall // 2 - 20:tall // 2 + 20, wide // 2 - 20:wide // 2 + 20]
    mask[mid] = cv2.morphologyEx(mask[mid], cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))       # what the crosshair hides
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=4)
    out: list[tuple[Blob, bool]] = []
    for n in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[n])
        if area < least or h < 0.8 * w and w < 30 or h < 7 or w < 4:
            continue
        body = labels[y:y + h, x:x + w] == n
        top = np.where(body.any(axis=0), body.argmax(axis=0), h).astype(int)
        free = np.ones(w, bool)
        for _ in range(8):
            if not free.any():
                break
            at = np.where(free, top, h + 1)
            low = int(at.min())
            if low >= h:
                break
            cols = np.flatnonzero(at == low)
            col = int(cols[len(cols) // 2])
            rim = [c for c in (int(cols[0]) - 1, int(cols[-1]) + 1) if 0 <= c < w and not free[c]]
            if rim:                              # only the slope of the one beside it
                free[cols] = False
                continue
            spans = []                           # how wide it is, row by row, from the top down
            c = col
            for row in body[low:]:
                if not row[c]:
                    break
                gaps = np.flatnonzero(~row)
                at_ = int(np.searchsorted(gaps, c))
                a = int(gaps[at_ - 1]) + 1 if at_ else 0
                b = int(gaps[at_]) if at_ < len(gaps) else w
                spans.append((a, b))
                if len(spans) < 4:
                    c = (a + b) // 2
            widths = np.array([b - a for a, b in spans])
            neck = next((i for i in range(3, len(widths) - 2) if widths[i] < 0.92 * widths[:i].max() and widths[i] <= widths[i + 1:i + 4].min()
                         and widths[i:i + 3 * i].max() > 1.12 * widths[i]), None)
            if neck and neck < 1.6 * widths[:neck].max():
                a, b = spans[int(widths[:neck].argmax())]
                high, size = neck, b - a
            else:                                # too far away for a neck: the head is the top fifth
                high = max(0.2 * len(widths), 3.0)
                a, b = spans[min(int(high / 2), len(spans) - 1)]
                size, neck = min(b - a, 1.4 * high), None
            if len(spans) >= 5 and size >= 3:
                blob = Blob(x + (a + b) / 2 - wide / 2, y + low + high / 2 - tall / 2, float(size), float(min(high, size)))
                whole = bool(neck) and len(widths) > 3 * neck and widths[neck:].max() > 1.2 * size and len(widths) > 2.2 * widths[neck:].max()
                out.append((blob, whole))
            free[max(int((a + b) / 2 - 0.85 * size), 0):int((a + b) / 2 + 0.85 * size) + 1] = False
            free[cols] = False
    return out


def figures(img: np.ndarray, want: Look | None) -> Look | None:
    """The look of figures with a head and a body, when some are there."""
    if not want or not want.rgb or max(want.rgb) - min(want.rgb) < 120:
        return None
    if not any(whole for _, whole in heads(img, want.rgb)):
        return None
    return Look(want.colour, want.dark, want.hue, want.strong, want.rgb, form=3)


def see(img: np.ndarray, look: Look) -> list[Blob]:
    if look.form == 3:
        return [b for b, _ in heads(img, look.rgb)]
    if look.lit:
        return lit_balls(img, look.rgb)
    if look.back:
        near = look.size / 2 + 14                # there the crosshair spoils it
        found = [b for b, back in dots(img, look.rgb, look.near) if _off(back, look.back) <= 30 and hypot(b.x, b.y) > near]
        here = under(img, look)
        return found + [here] if here and all(hypot(b.x - here.x, b.y - here.y) > look.size for b in found) else found
    if look.near:
        import cv2
        low, high = tuple(max(c - look.near, 0) for c in look.rgb), tuple(min(c + look.near, 255) for c in look.rgb)
        return shaped(cv2.inRange(img, low, high), look.form)
    if look.form:
        return shaped(_mask(img, look.colour, look.dark, look.hue, None, look.strong), look.form)
    return blobs(img, look.colour, dark=look.dark, hue=look.hue, strong=look.strong)


def _mask(img: np.ndarray, colour: str, dark: int, hue: int | None, hsv: np.ndarray | None, strong: int) -> np.ndarray:
    import cv2
    hsv = cv2.cvtColor(img, cv2.COLOR_RGB2HSV) if hsv is None else hsv
    mask = None
    ranges = _HUES[colour]
    if hue is not None:                          # signs and houses often have nearly the colour of the targets
        low, high = hue - 5, hue + 5
        ranges = ((0, high), (low + 180, 180)) if low < 0 else ((low, 180), (0, high - 180)) if high > 180 else ((low, high),)
    for low, high in ranges:
        part = cv2.inRange(hsv, (low, strong, dark), (high, 255, 255))     # brighter than the sky behind
        mask = part if mask is None else mask | part
    return mask


def blobs(img: np.ndarray, colour: str, least: int = 7, dark: int = 165, hue: int | None = None, hsv: np.ndarray | None = None, strong: int = 120) -> list[Blob]:
    """The solid things of this colour, and thick rings. Letters, frames, the logo and the thin ring of a target that was hit are neither."""
    import cv2
    mask = _mask(img, colour, dark, hue, hsv, strong)
    if cv2.countNonZero(mask) < least * least // 3:
        return []
    count, labels, stats, middle = cv2.connectedComponentsWithStats(mask, connectivity=4)
    tall, wide = mask.shape
    out = []
    for n in range(1, count):
        x, y, w, h, pixels = stats[n]
        if min(w, h) < least or w > 0.5 * wide or h > 0.8 * tall or not 0.2 < w / h < 3:
            continue
        if pixels < 0.58 * w * h:
            cx, cy = x + w // 2, y + h // 2
            ring = (min(w, h) >= 16 and 0.8 < w / h < 1.25 and pixels > 0.33 * w * h
                    and hypot(middle[n][0] - x - w / 2, middle[n][1] - y - h / 2) < 0.08 * w
                    and not (labels[cy - h // 8:cy + h // 8 + 1, cx - w // 8:cx + w // 8 + 1] == n).any())
            if not ring:
                continue
        cx, cy, full = middle[n][0], middle[n][1], pixels / (w * h)
        if 0.58 <= full < 0.74 and min(w, h) >= 10:
            part = (labels[y:y + h, x:x + w] == n).astype(np.uint8)
            cv2.drawContours(part, cv2.findContours(part, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], -1, 1, -1)       # without the hole of the crosshair
            if part.mean() < 0.74:               # a leaning figure, two that overlap, or half behind something: aim where it is thickest
                (px, py) = cv2.minMaxLoc(cv2.distanceTransform(cv2.copyMakeBorder(part, 1, 1, 1, 1, cv2.BORDER_CONSTANT), cv2.DIST_L2, 5))[3]
                cx, cy = x + px - 1, y + py - 1
        out.append(Blob(cx - wide / 2, cy - tall / 2, float(w), float(h), full))
    return out


def _form(contour, least: int, tall: int) -> tuple | None:
    """The box of an outline, how much of it is filled, and what form it has: see Look.form. None for lines, frames and thin letters."""
    import cv2
    x, y, w, h = cv2.boundingRect(contour)
    if min(w, h) < least or max(w, h) > 0.35 * tall or not 0.2 < w / h < 3:
        return None
    area, hull = cv2.contourArea(contour), cv2.contourArea(cv2.convexHull(contour))
    full = area / ((w - 1) * (h - 1))            # an outline runs through the middle of its pixels
    if not hull or full < 0.28 or area / hull < 0.4:
        return None
    return x, y, w, h, full, 2 if area / hull < 0.88 or full < 0.42 else 0 if 0.68 < full < 0.93 and 0.25 < w / h < 1.3 else 1


def shaped(mask: np.ndarray, form: int, least: int = 7) -> list[Blob]:
    """The things in a mask that have this form or a plainer one."""
    import cv2
    tall, wide = mask.shape
    out = []
    for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]:
        got = _form(c, least, tall)
        if not got or got[5] > form:
            continue
        x, y, w, h, full, kind = got
        if form < 2 and mask[y:y + h, x:x + w].mean() / 255 < 0.6 * full:    # an O is a disc with a hole
            continue
        cx, cy = x + w / 2, y + h / 2
        if kind:                                 # the middle of the box of a star or an L may be beside it: aim where it is thickest
            part = np.zeros((h + 2, w + 2), np.uint8)
            cv2.drawContours(part, [c - (x - 1, y - 1)], -1, 1, -1)
            deep = cv2.distanceTransform(part, cv2.DIST_L2, 5)
            ys, xs = np.nonzero(deep >= deep.max() - 0.5)
            n = np.argmin(np.hypot(xs - w / 2, ys - h / 2))
            cx, cy = x + xs[n] - 0.5, y + ys[n] - 0.5
        out.append(Blob(float(cx - wide / 2), float(cy - tall / 2), float(w), float(h), float(full)))
    return out


class Thing(NamedTuple):
    """Something in the picture that has one colour and an edge all around, whatever it is."""
    blob: Blob
    rgb: tuple[int, int, int]
    gap: int                     # how far its colour is from what is behind it
    form: int
    new: bool                    # it was not there a moment ago, or it moves


def things(img: np.ndarray, least: int = 9, before: np.ndarray | None = None, faint: bool = False) -> list[Thing]:
    """Everything of one colour that stands out from what is behind it, `faint`: even a little. `before`: a picture from the same view a moment ago."""
    import cv2
    tall, wide = img.shape[:2]
    t, l = int(0.08 * tall), int(0.05 * wide)
    part = img[t:tall - t, l:wide - l]
    moved = cv2.absdiff(part, before[t:tall - t, l:wide - l]).max(axis=2) > 5 if before is not None and before.shape == img.shape else None
    out: list[Thing] = []
    edges = cv2.Canny(cv2.GaussianBlur(part, (3, 3), 0), 8, 20) if faint else cv2.Canny(part, 40, 100)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8))                 # the edge of a corner has a gap. So outlines come out 2 pixels too wide or too narrow
    lines = []
    for c in cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)[0]:
        if len(c) >= 3 * least and (moved is None or moved[c[:, 0, 1], c[:, 0, 0]].mean() > 0.3 or not faint):
            got = _form(c, least, tall)
            if got:
                lines.append((got, c))
    # A wall with a pattern has very many of them, all of one size. Those come last, and only the first are looked at closely.
    sizes = Counter((got[2] // 3, got[3] // 3) for got, _ in lines)
    for got, c in sorted(lines, key=lambda one: (sizes[one[0][2] // 3, one[0][3] // 3] > 24, -one[0][2] * one[0][3]))[:300]:
        x, y, w, h, full, form = got
        if any(abs(o.blob.x + wide / 2 - l - x - w / 2) < 4 and abs(o.blob.y + tall / 2 - t - y - h / 2) < 4 for o in out):
            continue                         # the inner side of the same edge
        edge = max(3, min(w, h) // 6)
        out_, skin = edge + 4, np.ones((9, 9), np.uint8)
        x1, y1 = max(x - out_, 0), max(y - out_, 0)
        piece = part[y1:y + h + out_, x1:x + w + out_]
        body = np.zeros(piece.shape[:2], np.uint8)
        cv2.drawContours(body, [c - (x1, y1)], -1, 1, -1)
        inner = cv2.erode(body, np.ones((5, 5), np.uint8), borderValue=0) > 0
        outer = (cv2.dilate(body, np.ones((2 * out_ + 1, 2 * out_ + 1), np.uint8)) > 0) & (cv2.dilate(body, skin) == 0)
        if inner.sum() < 20 or outer.sum() < 20:
            continue
        inside, around = piece[inner].astype(int), piece[outer].astype(int)
        rgb = np.median(inside, axis=0)
        off = np.abs(around - rgb).max(axis=1)
        gap = int(np.percentile(off, 15))    # to nearly everything around it
        if gap < (5 if faint else 25) or (np.abs(inside - rgb).max(axis=1) <= max(gap // 2, 3)).mean() < 0.8:
            continue
        new = moved is not None and bool(moved[y1:y1 + piece.shape[0], x1:x1 + piece.shape[1]][inner].mean() > 0.3)
        out.append(Thing(Blob(l + x + w / 2 - wide / 2, t + y + h / 2 - tall / 2, float(w), float(h), full), tuple(int(v) for v in rgb), gap, form, new))
    return out


def _look_at(img: np.ndarray, thing: Thing) -> Look | None:
    """The plainest look by which just this thing is found again."""
    look, b = look_of(thing.rgb), thing.blob
    close = max(min(thing.gap // 2, 30), 3)
    # A narrow colour range can cut a shaded disc into irregular pieces. Try to
    # recover its outline before accepting less regular shapes elsewhere.
    ways = ([look] if not look.near else []) + [look._replace(near=n) for n in sorted({min(8, close), min(15, close), close})]

    def matches(o):
        return hypot(o.x - b.x, o.y - b.y) < 0.4 * max(b.wide, b.high) and 0.7 < o.half / b.half < 1.4

    def similar(o):
        return 0.6 < o.wide / b.wide < 1.6 and 0.6 < o.high / b.high < 1.6

    for form in range(thing.form, 3):
        for way in ways:
            way = way._replace(form=form)
            seen = see(img, way)                 # so many of them are a pattern on the wall
            if len(seen) <= 20 and any(map(matches, seen)):
                like = [o for o in seen if similar(o)]
                if not way.near and len(like) < len(seen):               # signs of the same hue, but of another shade
                    exact = way._replace(near=min(15, close))
                    # A sign can also swallow a target. The count alone can stay the same.
                    clean = see(img, exact)
                    if len(like) <= len(clean) <= 20 and any(map(matches, clean)) and all(map(similar, clean)):
                        return exact
                return way
    return None


def arrival(img: np.ndarray, before: np.ndarray, want: Look | None = None, skip=()) -> Look | None:
    """The look of a solid thing that has just come up in front of a view that stood still. Scenery was there before; a target was not."""
    tall, wide = img.shape[:2]
    came = [o for o in things(img, before=before) if o.new and o.form < 2 and hypot(o.blob.x / wide, o.blob.y / tall) < 0.4
            and (not want or _off(o.rgb, want.rgb) <= 60) and not any(s.rgb and not s.back and _off(o.rgb, s.rgb) <= 12 for s in skip)]
    for o in sorted(came, key=lambda o: (o.form, -o.blob.half))[:3]:
        if look := _look_at(img, o):
            # A sign may have the same hue. Its very colour is hardly the same, and it was there before.
            ways = [look, *(look_of(o.rgb)._replace(near=n, form=look.form) for n in (30, 15, 8))]
            return next((w for w in ways if not see(before, w) and any(hypot(b.x - o.blob.x, b.y - o.blob.y) < 0.4 * b.wide for b in see(img, w))), look)
    return None


def _known(img: np.ndarray, want: Look) -> Look | None:
    """How the targets are found whose colour is known: the plainest form first, and more exactly where the wall has nearly the same colour."""
    tall, wide = img.shape[:2]
    ways = ([] if want.near else [want, want._replace(dark=90)]) + [want._replace(near=n) for n in ((12, 30, 5) if want.near else (12, 5))]
    for form in range(3):
        for way in ways:
            way = way._replace(form=form)
            seen = see(img, way)
            if len(seen) <= 20 and any(b.half >= 4.5 and hypot(b.x / wide, b.y / tall) < 0.46 for b in seen):
                return way
    return None


def _other(img: np.ndarray, coloured: Look | None, skip, before, faint: bool) -> Look | None:
    """What stands out clearly comes first, and what hardly does only when there is nothing else."""
    return _guess(img, coloured, skip, before, None, False) or (None if coloured or not faint else _guess(img, None, skip, before, None, True))


def _guess(img: np.ndarray, coloured: Look | None, skip, before, want: Look | None, faint: bool) -> Look | None:
    """The look of something that is found by its edge: of any colour and any shape. None when `coloured`, found by its hue, is the better guess."""
    tall, wide = img.shape[:2]
    found = [o for o in things(img, before=before, faint=faint) if hypot(o.blob.x / wide, o.blob.y / tall) < 0.46]
    if want:
        found = [o for o in found if _off(o.rgb, want.rgb) <= 45]
    found = [o for o in found if not any(s.rgb and not s.back and _off(o.rgb, s.rgb) <= 12 for s in skip)]
    looks = [look_of(o.rgb) for o in found]
    news = any(o.new for o in found)
    if coloured and not news and any(o.form == 0 and not look.near and look.like(coloured) for o, look in zip(found, looks)):
        return None

    many = [sum(_off(o.rgb, p.rgb) <= 12 and 0.6 < o.blob.half / p.blob.half < 1.6 and o.form == p.form for p in found) for o in found]

    def score(n: int) -> float:
        o, alike = found[n], many[n]
        return (1.0 * o.new + (0.6, 0.25, 0.0)[o.form] + (0.15 * min(alike, 4) if alike <= 12 else -1) - hypot(o.blob.x / wide, o.blob.y / tall)
                + min(o.blob.half, 30) / 100 + min(o.gap, 160) / 80)
    for n in sorted(range(len(found)), key=score, reverse=True)[:6]:
        if coloured and not found[n].new and found[n].form and not 2 <= many[n] <= 12:
            continue                             # one box somewhere is no better guess
        look = _look_at(img, found[n])
        if look and not any(look.like(o) for o in skip):
            return look
    return None


def pick(img: np.ndarray, first: str = "", darks: tuple[int, ...] = (165, 90), skip=(), want: Look | None = None, any_: int = 0,
         before: np.ndarray | None = None) -> Look | None:
    """How the targets look. They are round, or as tall as a person, and not far from the middle. `skip`: looks that are no targets.
    `want`: only things of this look, to learn its exact shade. `any_`: 1 for also what has no hue or another shape, 2 for even what has nearly the colour of the wall.
    `before`: a picture from the same view a moment ago. What is new in this one, or moves, is a target rather than the wall."""
    import cv2
    if want and (want.near or any_ and want.rgb):
        if any_ and (look := _guess(img, None, skip, before, want, False)):
            return look
        if any_ < 2:
            return _known(img, want)
        # For neutral colours a broad tolerance can pick up whole wall tiles.
        # For saturated ones the hue is more reliable than faint shading inside a target.
        if want.near:
            return _guess(img, None, skip, before, want, True) or _known(img, want)
        return _known(img, want) or _guess(img, None, skip, before, want, True)
    tall, wide = img.shape[:2]
    best, hsv = None, cv2.cvtColor(img, cv2.COLOR_RGB2HSV)
    aside = None                                 # the same nearer to the edge, for when the middle is empty
    for colour in [want.colour] if want else sorted(_HUES, key=lambda c: c != first):
        for dark in darks:
            for b in blobs(img, colour, 9, dark, hsv=hsv, hue=want.hue if want else None, strong=want.strong if want else 120):
                off = hypot(b.x / wide, b.y / tall)
                shape = b.wide / b.high
                round_ = 0.8 < shape < 1.25 and (0.7 < b.full < 0.86 or b.full < 0.58)       # a disc or a ring
                body = 0.25 < shape < 0.6 and b.full > 0.6 and b.high > 30
                if off > 0.46 or max(b.wide, b.high) > 0.35 * tall or not (round_ or body):
                    continue
                score = (1.0 if round_ else 0.5) - off + 0.4 * (colour == first) + 0.15 * (dark > 100) + min(b.half, 30) / 100
                if (aside if off > 0.38 else best) is None or score > (aside if off > 0.38 else best)[0]:
                    look = Look(colour, dark, *_hue(img, b, colour, dark))
                    if any(look.like(o) for o in skip):
                        continue
                    if off > 0.38:
                        aside = score, look
                    else:
                        best = score, look
    best = best or aside
    look = best[1] if best else None
    if want and (look or not want.rgb):
        return look
    return (_other(img, look, skip, before, any_ > 1) if any_ else None) or look


def _hue(img: np.ndarray, b: Blob, colour: str, dark: int) -> tuple[int, int]:
    """The very hue of this thing, and how pale it may get: the sky may have its hue, but not so strongly."""
    import cv2
    tall, wide = img.shape[:2]
    x, y = int(b.x + wide / 2), int(b.y + tall / 2)
    w, h = int(b.wide / 2) + 1, int(b.high / 2) + 1
    part = cv2.cvtColor(img[max(y - h, 0):y + h, max(x - w, 0):x + w].copy(), cv2.COLOR_RGB2HSV).reshape(-1, 3).astype(int)
    middle = 0 if colour == "red" else sum(_HUES[colour][0]) // 2
    off = (part[:, 0] - middle + 90) % 180 - 90
    good = (part[:, 1] >= 120) & (part[:, 2] >= dark) & (abs(off) < 25)
    if not good.any():
        return middle, 120
    return int((middle + np.median(off[good])) % 180), max(120, int(0.65 * np.median(part[good, 1])))


def recolour(img: np.ndarray, colour: str, skip=()) -> Look | None:
    """The new look of a target that has just lost its own, such as one that is green only while the aim is on it. Only near the middle, to be quick."""
    tall, wide = img.shape[:2]
    return pick(img[tall * 3 // 10:tall * 7 // 10, wide * 3 // 10:wide * 7 // 10], colour, (165,), skip)


@dataclass
class Lens:
    """How the picture and the mouse belong together."""
    turn: float                  # radians per count of the mouse
    far: float                   # distance of the picture from the eye, in pixels
    tilt: float = 0.0            # how far up it looked when counting began

    def place(self, x: float, y: float, view: tuple[float, float]) -> tuple[float, float]:
        """The direction, in the world, of a point in the picture."""
        up = self.tilt - view[1] * self.turn
        ahead, rise = self.far * cos(up) + y * sin(up), self.far * sin(up) - y * cos(up)
        return view[0] * self.turn + atan2(x, ahead), atan2(rise, hypot(x, ahead))

    def counts(self, place: tuple[float, float]) -> tuple[float, float]:
        """Where the mouse must have gone to, all in all, so that this direction is in the middle."""
        return place[0] / self.turn, (self.tilt - place[1]) / self.turn


def fit(pairs: list[tuple], far: float) -> tuple[Lens, float] | None:
    """The lens for which things stand still while the view turns, without the few that run about or were taken for one another."""
    got, off = _fit(pairs, far) or (None, None)
    if got and len(pairs) >= 8:
        for _ in range(2):
            keep = [p for p, o in zip(pairs, off) if o <= 2 * float(np.median(off)) + 5e-4]
            if len(keep) < max(6, 0.5 * len(pairs)):
                break
            got, off = _fit(keep, far) or (got, off)
            if len(keep) == len(pairs):
                break
            pairs = keep
    return (got, float(np.mean(off))) if got else None


def _fit(pairs: list[tuple], far: float) -> tuple[Lens, list[float]] | None:
    """The lens for which things stand still while the view turns. `pairs`: view and point before, view and point after, seconds between.
    `far` is where to look for it; a slow, steady movement of the things themselves is allowed for."""
    tried = []
    for part in np.linspace(0.55, 1.6, 22):
        for tilt in np.linspace(-0.3, 0.3, 7):
            rows, want = [], []
            for (vx1, vy1), (x1, y1), (vx2, vy2), (x2, y2), gap in pairs:
                turn = 1e-9              # only the angles inside the picture; what the mouse did is solved for
                one, two = Lens(turn, far * part, tilt).place(x1, y1, (0, 0)), Lens(turn, far * part, tilt).place(x2, y2, (0, 0))
                rows += [(vx2 - vx1, gap, 0), (-(vy2 - vy1), 0, gap)]
                want += [one[0] - two[0], one[1] - two[1]]
            a, b = np.array(rows, float), np.array(want, float)
            scale = np.maximum(np.abs(a).max(axis=0), 1e-9)
            got = np.linalg.lstsq(a / scale, b, rcond=None)[0] / scale
            if got[0] > 0:
                off = np.abs(a @ got - b)
                tried.append((float(off.mean()), part, float(tilt), float(got[0]), off.reshape(-1, 2).mean(axis=1).tolist()))
    if not tried:
        return None
    # The less the pictures agree, as with one target that runs about, the less they say about the lens: stay with the usual one.
    doubt = 4e-4 + 6 * min(o[0] for o in tried)
    _, part, tilt, turn, off = min(tried, key=lambda o: o[0] + 2e-3 * abs(o[2]) + doubt * abs(o[1] - 1))
    return Lens(turn, far * part, tilt), off


@dataclass
class Track:
    place: tuple[float, float]
    half: float                  # half its size, in radians
    seen: float
    past: deque = field(default_factory=lambda: deque(maxlen=12))
    shot: float = 0.0
    tries: int = 0
    dead: bool = False           # does not react to anything
    rest: float = 0.0            # until when it is left alone for that
    deaths: int = 0
    fresh: bool = False          # it came up in plain view, so it is no scenery
    since: float = 0.0           # when it was first followed with the button down

    def speed(self, span: float = 0.12) -> tuple[float, float]:
        new = self.past[-1] if self.past else None
        old = next((p for p in self.past if new[0] - p[0] < span), None)
        if not old or new[0] - old[0] < 0.03:
            return 0.0, 0.0
        gap = new[0] - old[0]
        vx, vy = (new[1] - old[1]) / gap, (new[2] - old[2]) / gap
        return (vx, vy) if hypot(vx, vy) * gap > 0.15 * self.half else (0.0, 0.0)

    def at(self, when: float, span: float = 0.12) -> tuple[float, float]:
        vx, vy = self.speed(span)
        ahead = min(max(when - self.seen, 0), 0.2)
        return self.place[0] + vx * ahead, self.place[1] + vy * ahead


class Scenery:
    """Corners of the walls in one picture. They stand still, so where they are in a later one tells how far the view has turned, whatever the targets do."""

    def __init__(self, img: np.ndarray):
        import cv2
        self.grey = cv2.resize(cv2.cvtColor(img, cv2.COLOR_RGB2GRAY), None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        self.size = img.shape[1], img.shape[0]

    def differs(self, other: "Scenery") -> bool:
        """The view has turned, even when no corner could be found again."""
        return float((np.abs(self.grey.astype(np.int16) - other.grey) > 24).mean()) > 0.04

    def corners(self) -> np.ndarray | None:
        import cv2
        return cv2.goodFeaturesToTrack(self.grey, 160, 0.02, 18)

    def went(self, corners: np.ndarray | None, now: "Scenery") -> list[tuple[Blob, Blob]]:
        """Which corner is where now. What has not moved is left out: the gun and the score."""
        import cv2
        if corners is None or len(corners) < 12:
            return []
        how = dict(winSize=(31, 31), maxLevel=4)
        there, ok, _ = cv2.calcOpticalFlowPyrLK(self.grey, now.grey, corners, None, **how)
        back, ok2, _ = cv2.calcOpticalFlowPyrLK(now.grey, self.grey, there, None, **how)       # and the way back must lead to the same corner
        sure = (ok.ravel() == 1) & (ok2.ravel() == 1) & (np.abs(back - corners).reshape(-1, 2).max(axis=1) < 0.5)
        at = lambda p: Blob(2 * float(p[0]) + 0.5 - self.size[0] / 2, 2 * float(p[1]) + 0.5 - self.size[1] / 2, 9, 9)
        pairs = [(at(a), at(b)) for a, b in zip(corners.reshape(-1, 2)[sure], there.reshape(-1, 2)[sure])]
        pairs = [(a, b) for a, b in pairs if hypot(b.x - a.x, b.y - a.y) > 3]
        if len(pairs) < 12:
            return []
        # Those that go along with most of the others. Near the edge of the picture everything goes further than in the middle.
        dx, dy = (float(np.median([b.x - a.x for a, b in pairs])), float(np.median([b.y - a.y for a, b in pairs])))
        same = [(a, b) for a, b in pairs if hypot(b.x - a.x - dx, b.y - a.y - dy) < 6 + 0.8 * hypot(dx, dy)]
        return same if len(same) >= 12 and len(same) > 0.6 * len(pairs) else []


class Aimer:
    """Decides from one frame after the other. `turn(dx, dy)`, `press(down)` and `sleep(s)` are the hand."""
    SPECK = 0.008                # half the size, in radians, of what may be a star or the end of a sign as well
    LATE = 0.045                 # seconds from a move to the first picture that shows it, until it is measured
    REST = 0.055                 # seconds between two shots
    LEAD = 0.026                 # seconds until the view that is ordered now is on the screen, for one that is followed
    FADE = 0.09                  # a target that was hit is still on the screen for so long

    def __init__(self, size: tuple[int, int], hand, mode: str = "auto", lens: Lens | None = None, clock=time.perf_counter, stay: bool = False):
        self.size, self.hand, self.mode, self.lens, self.clock = size, hand, mode, lens, clock
        self.stay = stay                         # never look elsewhere for targets
        self.patience = 1.2                      # so long nothing is seen before it looks elsewhere
        self.roamed, self.next = False, 0.0      # it had to look elsewhere, and when the next look is due
        self.far = size[0] / 2 / 1.257           # a view of 103 degrees, as in most of these games
        self.late, self.view = self.LATE, (0.0, 0.0)
        self.moves: deque = deque([(-1e9, 0.0, 0.0)], maxlen=200)       # when the view was turned, and where to
        self.tracks: list[Track] = []
        self.fixed: list[tuple[float, float]] = []                      # painted on the glass: the gun, the score
        self.settled = None                                             # the last quiet frame: view and blobs
        self.kills = self.shots = self.misses = 0
        self.follows, self.held = mode == "track", False
        self.fired = self.began = 0.0            # the last shot, and the first
        self.pressed, self.target, self.quick = 0.0, None, 0
        self.ghosts: deque = deque(maxlen=6)     # the last that went
        self.stood: deque = deque(maxlen=80)     # where things were seen lately, and when
        self.hold = False                        # only watch
        self.many = False                        # they have health bars: stay on one with the button down until it is gone
        self.least = 0.0                         # and nothing smaller than this is one
        self.bars = [0, 0]                       # pictures with health bars, and without
        self.painted: deque = deque(maxlen=10)   # for tiny ones: the last different views, and what was seen where on the screen
        self.big = 0.0                           # half the size of the biggest that came up in plain view
        self.acts = 0.0                          # when it could first shoot
        self.last_view = None                    # the view of the last certain picture
        self.saw, self.glances = 0.0, 0
        self.proven: Lens | None = None          # it hit ten targets
        self.doubts = self.since = 0
        self.halves: list[float] = []            # how big the first targets were
        self.went: deque = deque(maxlen=40)      # where targets were hit
        self._test: dict = {}
        self.scene: Scenery | None = None        # the picture that the next call of frame is about, for measuring
        self.sure = False                        # the lens was measured from the walls, so misses say nothing against it
        self.failed = 0                          # times that the walls did not agree
        self.last = None                         # where the one that was followed went out of sight, and to which side it ran
        self.crowd = False                       # figures that walk up to the player: the nearest first, each shot in the head
        self.led = False                         # a target that it followed may lead the view anywhere
        self.stones: list[tuple[float, float]] = []      # where something stands that no shot has changed, again and again

    # --- the hand ---------------------------------------------------------------------------
    FENCE = (0.75, 0.5)          # with `stay`, the view never turns further than this from where the round began, whatever it takes for a target
    BLIND = 600                  # and before it knows how far the mouse turns the view, no further than so many counts

    ALONG = 1.0                  # seconds that it must have followed one target, before that may lead the view out of the fence

    def walkers(self) -> None:
        """The targets are figures that come nearer from all sides. They are told by their shape, so nothing about place or size speaks against one."""
        self.crowd, self.FENCE, self.SPECK = True, (2.0, 0.8), 0.0
        self.mode = "shoot" if self.mode == "auto" else self.mode
        self.follows = self.mode == "track"
        self._hold(False)
        self.tracks, self.halves, self.fixed, self.stones, self.target = [], [], [], [], None
        self.went.clear()
        self.ghosts.clear()

    def _fence(self) -> tuple[float, float]:
        """A target that runs on around the player is followed to wherever it goes, but no further up or down."""
        t = self.target
        led = self.follows and t is not None and t.since and t.seen - t.since > self.ALONG and any(t.speed())
        self.led = self.led or bool(led)
        return (1e9 if self.led else self.FENCE[0]), self.FENCE[1]

    def _within(self, place) -> bool:
        wide, high = self._fence()
        return abs(place[0]) <= wide and abs(place[1] - self.lens.tilt) <= high

    def _turn(self, dx: float, dy: float) -> None:
        if self.stay:
            most = [f / self.lens.turn for f in self._fence()] if self.lens else (self.BLIND, 0.4 * self.BLIND)       # the floor and the sky tell nothing
            dx, dy = (min(max(at + d, -m), m) - at for at, d, m in zip(self.view, (dx, dy), most))
        x, y = round(self.view[0] + dx) - self.view[0], round(self.view[1] + dy) - self.view[1]
        if x or y:
            self.hand.turn(int(x), int(y))
            self.view = self.view[0] + x, self.view[1] + y
            self.moves.append((self.clock(), *self.view))

    def _hold(self, down: bool) -> None:
        if down != self.held:
            self.hand.press(down)
            self.held = down

    def _shoot(self, t: Track) -> None:
        self.hand.sleep(0.009)                   # the game must have turned the view before it hears of the shot
        self.hand.press(True)
        self.hand.sleep(0.014)
        self.hand.press(False)
        self.shots += 1
        t.tries += 1
        t.shot = self.fired = self.clock()
        self.began = self.began or t.shot

    def let_go(self) -> None:
        self._hold(False)

    # --- the eye ----------------------------------------------------------------------------
    def _view_at(self, when: float) -> tuple[tuple[float, float], bool]:
        """How the view stood in a frame of that time, and whether that is certain."""
        shown = when - self.late
        view = next(((x, y) for t, x, y in reversed(self.moves) if t <= shown), (0.0, 0.0))
        # A crawl hardly matters. A jump that may or may not be in the picture does.
        near = [(x, y) for t, x, y in self.moves if abs(t - shown) < 0.014]
        # While something is followed, the view turns in every picture, and none would be certain. A part of its own size does no harm then.
        most = max(6 / self.lens.far, 0.8 * self.target.half if self.follows and self.target else 0) if self.lens else 0
        return view, not self.lens or all(hypot(x - view[0], y - view[1]) * self.lens.turn < most for x, y in near)

    def frame(self, when: float, found: list[Blob]) -> bool:
        """One new picture. True when there was something to aim at."""
        found = [b for b in found if not any(abs(b.x - x) < 5 and abs(b.y - y) < 5 for x, y in self.fixed)]
        if self.lens is None:
            self._measure(when, found)
            return bool(found)
        found = self.likely(self.real(found), when)
        view, sure = self._view_at(when)
        if not self.SPECK and not self.crowd:
            found = self._gleams(view, found)
        if sure:
            if not self.crowd:
                self._glass(view, found)
            self._follow(when, view, found)
        if found:
            self.roamed = self.glances > self.NEAR or self.roamed and when - self.saw < 0.5
            self.saw, self.glances = when, 0
        elif self.lens and not self.hold and (self.shots and when - self.saw > (0.3 if self.patience > 0.5 else 0.2) or self.sure and when - self.saw > 1.5):
            self._search(when)
        return bool(self.lens and self._act()) or bool(found)

    def real(self, found: list[Blob]) -> list[Blob]:
        """Without the specks: stars in the sky are far smaller than the targets."""
        if not self.lens or self.crowd or not (self.halves or self.big):
            return found
        least = max(0.25 * float(np.median(self.halves)) if self.halves else 0, 0.2 * self.big)
        return [b for b in found if b.half * self.lens.turn_per_pixel(b.x, b.y) >= least]

    # Where to look for targets that are out of sight, in radians from where they usually come up. To the sides first: hardly any come from the sky.
    GLANCES = ((0.9, 0.0), (-0.9, 0.0), (1.8, 0.0), (2.7, 0.0), (3.6, 0.0), (4.5, 0.0), (0.0, 0.35), (0.0, -0.35))
    SWEEP = (0.3, 1.0, 0.3, -0.5)                # and for figures that walk up
    PEEK = (0.33, -0.2)          # to see what the gun hides, with all the rest still in the picture
    NEAR = 3                     # the first looks: back to the usual place, the peek, and back again
    REGION = 0.35                # so far from earlier targets another one may come up

    @staticmethod
    def _between(a, b) -> float:
        return hypot((a[0] - b[0] + pi) % (2 * pi) - pi, a[1] - b[1])

    def _rest(self) -> tuple[float, float]:
        """Where most targets came up. Before the first few, where the game itself had the player look when the round began."""
        if len(self.went) < 3:
            return self.lens.place(0, 0, (0, 0))
        best = max(self.went, key=lambda p: sum(self._between(p, o) < self.REGION for o in self.went))
        near = [o for o in self.went if self._between(best, o) < self.REGION]
        return best[0] + float(np.mean([(o[0] - best[0] + pi) % (2 * pi) - pi for o in near])), float(np.mean([o[1] for o in near]))

    def _face(self, place) -> bool:
        """Turn there the short way. False when it looks there already."""
        here = self.lens.place(0, 0, self.view)
        if self._between(place, here) < 0.02:
            return False
        to = self.lens.counts((here[0] + (place[0] - here[0] + pi) % (2 * pi) - pi, place[1]))
        self._turn(to[0] - self.view[0], to[1] - self.view[1])
        return True

    def _search(self, when: float) -> None:
        """Nothing is in sight. The next target nearly always comes up where the others did, so wait there, and look elsewhere only when none comes."""
        if self.glances and when < self.next or self.follows and self.target and when - self.saw < 0.35:
            return
        rest = self._rest()
        if self.crowd:                           # they come from everywhere in front, so look to all sides in turn
            self._face((self.SWEEP[self.glances % len(self.SWEEP)], self.lens.tilt - 0.12))
            self.glances, self.next = self.glances + 1, when + 0.3
        elif self.led and self.last:               # it runs around the player, so it is not awaited where the round began
            (x, y), way = self.last
            off = (0.0, 0.8, -0.8, 1.6, -1.6, 2.4, pi)[self.glances % 7]
            self._face((x + (way or 1) * off, 0.5 * (y + rest[1])))
            self.glances, self.next = self.glances + 1, when + 0.16
        elif self.glances == 0:
            turned = self._face(rest)
            self.glances = 1 if self.patience > 0.5 else self.NEAR
            self.next = when + (0.0 if not turned and self.glances == self.NEAR else 0.2)
        elif self.stay:
            self._face(rest)
            self.next = when + 0.5               # that is where they come up. Nothing is worth looking elsewhere
        elif self.glances < self.NEAR:
            self._face((rest[0] + self.PEEK[0], rest[1] + self.PEEK[1]) if self.glances == 1 else rest)
            self.glances, self.next = self.glances + 1, when + 0.25
        elif when - self.saw >= self.patience:
            n, places = self.glances - self.NEAR, []
            for p in reversed(self.went):        # first where others came up before, and there first where none has been for longest
                if self._between(p, rest) > 0.6 and all(self._between(p, o) > 0.6 for o in places):
                    places.append(p)
            places.reverse()
            places += [(rest[0] + dx, rest[1] + dy) for dx, dy in self.GLANCES]
            if n < len(places):
                self._face(places[n])
                self.glances, self.next = self.glances + 1, when + 0.2
            else:                                # nothing all around: perhaps they have another size now
                self._face(rest)
                self.halves, self.big, self.glances, self.next = [], 0.0, 1, when + 0.25
                self.patience, self.saw = min(2 * max(self.patience, 0.6), 5), when

    def likely(self, found: list[Blob], when: float) -> list[Blob]:
        """Without what lies where no target has ever come up: the sky, the pillars. While it looks around for want of any, everything counts."""
        if not self.lens or not found:
            return found
        view, _ = self._view_at(when)
        if self.stay:
            found = [b for b in found if self._within(self.lens.place(b.x, b.y, view))]
        if self.follows or self.crowd or self.glances > self.NEAR:
            return found
        spots = list(self.went) if len(self.went) >= 4 else [*self.went, self._rest()]
        reach = 0.6 if self.stay else 0.75
        if len(self.went) >= 4:                  # the closer together they come up, the surer it is that another place is none of theirs
            reach = self.REGION if max(self._between(self.went[0], o) for o in self.went) < 0.6 else 2 * self.REGION
        runs = [t.at(when) for t in self.tracks if any(t.speed())]       # one that runs may leave the place
        places = [(b, self.lens.place(b.x, b.y, view)) for b in found]
        return [b for b, p in places if any(self._between(p, o) < reach for o in spots) or any(self._between(p, o) < 0.1 for o in runs)]

    def scenery(self) -> bool:
        """It shoots specks that flicker, and they are there again each time: the same few places over and over. Targets come up in new ones."""
        last, spots = list(self.went)[-8:], []
        if len(last) < 8 or not self.halves or float(np.median(self.halves)) > 0.015:
            return False
        for p in last:
            if not any(self._between(p, o) < 0.01 for o in spots):
                spots.append(p)
        return len(spots) <= 5

    def forget(self) -> None:
        """What was shot were no targets: begin again, with the view where the round began."""
        self.kills = self.misses = self.since = self.glances = 0
        self.big, self.acts = 0.0, 0.0
        self.tracks, self.halves, self.target, self.patience = [], [], None, 1.2
        self.ghosts.clear()
        self.went.clear()
        self.stones.clear()
        if self.lens:
            self._face(self._rest())

    def alike(self, found: list[Blob]) -> list[Blob]:
        """Only what is about as big as the targets were."""
        if not self.lens or not self.halves:
            return found
        usual = float(np.median(self.halves))
        return [b for b in found if 0.4 < b.half * self.lens.turn_per_pixel(b.x, b.y) / usual < 2.5]

    def takes_many(self, img: np.ndarray, found: list[Blob]) -> None:
        """What kind of game is this? Health bars tell it before the first shot."""
        if self.many or not found or self.mode == "shoot" or sum(self.bars) > 60:
            return
        with_, without = self.bars
        self.bars = [with_ + 1, without] if 2 * sum(bars(img, found)) >= len(found) else [with_, without + 1]
        if self.bars[0] >= 3 and self.bars[0] > self.bars[1]:
            self.many = self.follows = True
            self.least = 0.65 * max(b.wide for b in found)       # these do not change their size, so a speck is not one
            for t in self.tracks:
                t.dead, t.tries, t.shot = False, 0, 0.0

    def _gleams(self, view, found: list[Blob]) -> list[Blob]:
        """Without the glints on the gun. It sways a little, but they come along with the view, while a ball stays where it is."""
        found = [b for b in found if b.wide >= self.least]
        far = self.lens.turn * self.lens.far
        if all(hypot(view[0] - v[0], view[1] - v[1]) * far > 40 for v, _ in self.painted):
            self.painted.append((view, [(b.x, b.y) for b in found]))
        if len(self.painted) < 4:
            return found
        # In most of the last views, not only in some: balls come up everywhere, and in a minute they have been in each place.
        return [b for b in found if hypot(b.x, b.y) < 40 or
                sum(any(abs(b.x - x) < 18 and abs(b.y - y) < 18 for x, y in there) for _, there in self.painted) < 0.6 * len(self.painted)]

    def _glass(self, view, found: list[Blob]) -> None:
        """What stays on its pixel while the view turns is no target."""
        if self.settled and hypot(view[0] - self.settled[0][0], view[1] - self.settled[0][1]) * self.lens.turn * self.lens.far > 60:
            before = self.settled[1]
            self.fixed += [(b.x, b.y) for b in found if hypot(b.x, b.y) > 40 and any(abs(b.x - o.x) < 1.5 and abs(b.y - o.y) < 1.5 and abs(b.wide - o.wide) < 3 for o in before)]
            self.settled = view, found
        elif not self.settled:
            self.settled = view, found

    def _follow(self, when: float, view, found: list[Blob]) -> None:
        free = list(self.tracks)
        spots = [(self.lens.place(b.x, b.y, view), b.half * self.lens.turn_per_pixel(b.x, b.y)) for b in found]
        ways = sorted(((hypot(t.at(when)[0] - p[0], t.at(when)[1] - p[1]), i, n) for i, (p, _) in enumerate(spots) for n, t in enumerate(self.tracks)))
        same: dict[int, Track] = {}
        for gap, i, n in ways:                   # the nearest first
            t, half = self.tracks[n], spots[i][1]
            # One that runs, or that only just came up, may have turned round since the last picture.
            runs = (len(t.past) < 4 or hypot(*t.speed()) > 0.25) and 0.6 < half / max(t.half, 1e-9) < 1.6
            if i not in same and t in free and gap <= max(1.6 * max(half, t.half), 0.012, 2.5 * min(when - t.seen, 0.05) if runs else 0):
                same[i] = t
                free.remove(t)
        for i, (place, half) in enumerate(spots):
            t = same.get(i)
            if t is None:
                g = next((g for n, g in enumerate(reversed(self.ghosts)) if hypot(g.at(when)[0] - place[0], g.at(when)[1] - place[1])
                          < (max(half, g.half) + 0.3 * (when - g.seen) if not n and when - g.seen < 0.25 else 0.15 * half if when - g.seen < 0.6 else 0)), None)
                if g:
                    t = g                        # it had not gone, it only changed its look or flickers
                    self.ghosts.remove(g)
                    self.kills, self.quick = max(self.kills - 1, 0), 0
                    if g.place in self.went:
                        self.went.remove(g.place)
                else:
                    t = Track(place, half, when)
                    t.fresh = (half > self.SPECK and self.last_view is not None and self._in_sight(t, self.last_view)
                               and not any(when - at < 3 and hypot(x - place[0], y - place[1]) < max(0.3 * half, 0.004) for x, y, at in self.stood))
                    if any(hypot(x - place[0], y - place[1]) < 0.3 * half for x, y in self.stones):
                        t.dead, t.rest = True, when + 8
                self.tracks.append(t)
            t.place, t.half, t.seen = place, half, when
            if self.follows and t is self.target:
                self.last = place, (1 if t.speed()[0] > 0 else -1)
            if t.fresh and half < 0.15:
                self.big = max(self.big, half)
            t.past.append((when, *place))
        self.last_view = view
        for t in self.tracks:
            if t.seen == when and len(t.past) % 6 == 1:
                self.stood.append((*t.place, when))
        for t in free:                           # not in this picture any more
            if when - t.seen < (0.1 if self.many or self.follows and (t is self.target or t.since) else 0.03) or not self._in_sight(t, view):
                if when - t.seen < 1.5:
                    continue
            elif self.follows and self._goes_on(t):
                pass                             # it turned round while it could not be seen, and is followed on already
            elif t.shot and when > t.shot or self.follows and (t is self.target or t.since):
                self._gone(t)
            self.tracks.remove(t)
        for t in self.tracks:                    # shot, and still there
            if t.dead and when > t.rest:         # it may only need many hits
                t.dead, t.tries = False, 3
            if t.shot and t.seen > t.shot + self.late + self.FADE:
                t.shot = 0.0
                x, y = self.lens.counts(t.place)
                if hypot(x - view[0], y - view[1]) * self.lens.turn > t.half:
                    self.misses += 1
                    if self.sure and self.mode != "shoot" and t.tries >= 6 and hypot(*t.speed()) > 0.25:
                        self.follows = True      # it runs, and no shot was enough: stay on it with the button down
                    continue
                # Aimed well, and it stays. Before the first hit that may be the countdown, in which no shot counts.
                live = [o for o in self.tracks if not o.dead]
                if self.mode != "shoot" and all(o.tries >= (2 if len(live) == 1 else 4) for o in live) and (self.kills or len(live) == 1 or when - self.began > 5):
                    self.follows = True          # it wants to be followed, not hit once
                elif t.tries >= 6 and self.kills:
                    t.dead, t.rest, t.deaths = True, when + 2 * 2 ** t.deaths, t.deaths + 1
                    if t.deaths == 2 and not any(t.speed()):
                        self.stones.append(t.place)
        if self.sure and self.misses < 40:
            pass                                 # the targets are only hard to hit
        elif self.misses >= 7 and not self.follows and self.lens is self.proven and self.doubts < 2:
            self.misses, self.doubts = 0, self.doubts + 1        # it was right for many targets: these are only hard to hit
        elif self.misses >= 7 and not self.follows:
            self.proven, self.doubts, self.since, self.sure = None, 0, 0, False
            self.stones = []
            self.ghosts.clear()
            self.stood.clear()
            self.last_view, self.big = None, 0.0
            self.went.clear()                    # those directions were reckoned with the wrong lens
            self.lens, self._test, self.misses, self.tracks, self.settled = None, {}, 0, [], None        # measured wrongly, or the user changed it

    def _goes_on(self, t: Track) -> bool:
        """The one that is followed now came up right where this one was lost."""
        o = self.target
        if not t.since or o is None or o is t or not o.past:
            return False
        at, x, y = o.past[0]
        return 0 < at - t.seen < 0.15 and self._between((x, y), t.place) < 1.5 * t.half + 0.5 * (at - t.seen)

    def _gone(self, t: Track) -> None:
        self.kills += 1
        self.misses = 0
        self.since += 1
        if self.since % 10 == 0:
            self.proven, self.doubts = self.lens, 0
        self.ghosts.append(t)
        if t.half <= self.SPECK and self.big:    # it only flickers. That says nothing about where or how big the targets are
            self.stones.append(t.place)
            return
        if t.fresh:
            self.acts = max(self.acts, self.clock())
        if len(self.halves) < 9:
            self.halves.append(t.half)
        if self.roamed and self._between(t.place, self._rest()) > 0.6:
            self.patience = 0.2                  # in this training they do come up elsewhere
        self.went.append(t.place)
        for o in self.tracks:                    # what did not react during the countdown may do so now
            o.tries, o.dead = (0, False) if self.kills == 1 and o is not t else (o.tries, o.dead)
        if self.follows and self.mode == "auto" and not self.many and not self.led:
            self.quick = self.quick + 1 if t.tries <= 1 and t.seen < self.pressed + self.late + 0.1 else 0
            if self.quick >= (4 if self.sure else 2):                  # one press was enough each time, so these are to be shot
                self.follows, self.quick = False, 0
                self._hold(False)

    def _in_sight(self, t: Track, view) -> bool:
        x, y = t.place[0] - view[0] * self.lens.turn, t.place[1] - (self.lens.tilt - view[1] * self.lens.turn)
        return abs(x) < 0.8 * atan2(self.size[0] / 2, self.lens.far) and abs(y) < 0.8 * atan2(self.size[1] / 2, self.lens.far)

    # --- what to do -------------------------------------------------------------------------
    def _act(self) -> bool:
        now = self.clock()
        if self.hold:
            return False
        here = self.lens.place(0, 0, self.view)
        todo = [t for t in self.tracks if not t.dead and not t.shot and now - t.seen < 0.35]
        self.acts = self.acts or now
        if now - self.acts < 2:                  # specks that were always there: wait for a ball first
            todo = [t for t in todo if t.fresh or t.half > self.SPECK]
        if not todo:
            if self.follows and not any(now - t.seen < 0.08 for t in self.tracks):
                self._hold(False)
            return False
        if self.follows and len(todo) > 1:       # one that turned round is where it was seen last, not where it would have gone
            last = max(t.seen for t in todo)
            todo = [t for t in todo if t.seen == last]
        big = max(t.half for t in todo)
        # Until it has hit a few, what has just come up goes before what stands there, and a ball before a speck.
        new = len(self.went) < 4
        t = min(todo, key=lambda t: hypot(t.place[0] - here[0], t.place[1] - here[1]) + 0.05 * t.tries - (40 * t.half if self.crowd else 0) + (new and not self.crowd and (0.6 * (not t.fresh) + 0.6 * (t.half < 0.4 * big))))
        if self.many and any(t is self.target for t in todo):
            t = self.target                      # to the end, instead of a little of each
        if self.follows:
            to = self.lens.counts(t.at(now + self.LEAD, 0.075))      # it may turn round at any moment, so only the last pictures count
            self._turn(to[0] - self.view[0], to[1] - self.view[1])
            # Some count only a new press, and a press in the countdown may be lost. One that has not gone after a few is to be held on: no more tapping.
            again = 5.0 if self.led or t.tries >= 4 else 1.5 if self.many else 0.4
            if self.held and self.led and t is not self.target and now - self.pressed < again:
                t.since, self.target = self.target.since, t      # the same one, lost for a moment: do not let go
            if self.held and (t is not self.target or now - self.pressed > again):
                self._hold(False)
                self.hand.sleep(0.01)
            if not self.held:
                self._hold(True)
                self.pressed, self.target = self.clock(), t
                t.since = t.since or self.pressed
                self.shots += 1
                t.tries += 1
            return True
        if now - self.fired < (self.REST if self.kills else 0.12):
            return True
        moving = any(t.speed())
        if (moving or t.tries) and len(t.past) < 4:
            return True                          # first see where it is going
        to = self.lens.counts(t.at(now + 0.02))
        way = hypot(to[0] - self.view[0], to[1] - self.view[1]) * self.lens.turn
        last = self.moves[-1][0]
        self._turn(to[0] - self.view[0], to[1] - self.view[1])
        # A long turn to a small target is not exact enough: look once more on the way.
        if way * 0.02 > 0.5 * t.half or t.tries and way > 0.3 * t.half and now - last > self.late:
            return True
        self._shoot(t)
        return True

    # --- the first moves --------------------------------------------------------------------
    PLAN = ((1, 0), (-1, 0), (0, 0.6), (0, -0.6), (-1, 0.4), (1, -0.4))

    def _measure(self, when: float, found: list[Blob]) -> bool:
        """Turn a little to and fro, and see how far everything goes."""
        s = self._test
        if not s:
            s.update(step=16.0, n=-1, pairs=[], still=[], start=None, sent=0.0, lag=[], sizes=[])
        if s["start"] is None:
            if not found and not self.scene:
                return False
            if when - s["sent"] < 0.1 and s["sent"]:
                return True                      # until the view stands still
            s["start"], s["from"], s["when"] = found, self.view, when
            s["scene"], s["corners"] = self.scene, self.scene and self.scene.corners()
            dx, dy = (1, 0) if s["n"] < 0 else self.PLAN[s["n"]]
            self._turn(dx * s["step"], dy * s["step"])
            s["sent"] = self.clock()
            s["moved"] = 0.0
            return True
        shift = self._shift(s["start"], found)
        alone = shift[1] if shift else []
        still = s["scene"].went(s["corners"], self.scene) if s["scene"] and self.scene and (not s["moved"] or when - s["sent"] >= 0.11) else []
        if len(alone) >= 3 and hypot(*shift[0]) > 5:
            pass                                 # so many go together: that is exact, while a wall with a pattern looks the same one tile further
        elif still:                              # better than the targets, which may run about by themselves
            shift = (float(np.median([b.x - a.x for a, b in still])), float(np.median([b.y - a.y for a, b in still]))), []
        elif s["scene"] and s["corners"] is not None and s["still"]:
            shift = None                         # nothing of the walls has moved yet
        if not s["moved"] and shift and hypot(*shift[0]) > 5:
            s["moved"] = when
        if when - s["sent"] < 0.11:
            return True
        far = hypot(*shift[0]) if shift else 0.0
        start, s["start"] = s["start"], None
        if s["n"] < 0:                           # how much is enough?
            if far < 5 and s["scene"] and self.scene and s["scene"].differs(self.scene):
                # It has turned so far that nothing is found again. More would end in the sky.
                self._turn(-self.view[0], -self.view[1])
                s["sent"], s["step"], s["most"] = self.clock(), max(s["step"] / 3, 1), s["step"] / 1.5
            elif far < 60 and s["step"] < 4000:
                s["step"] *= min(max(110 / max(far, 14), 1.6), 6)
                if not found and far < 3:
                    s["step"] = min(s["step"], 500)      # the view may still be locked
                s["step"] = min(s["step"], s.get("most", 4000))
            else:
                s["step"] *= min(max(110 / max(far, 1), 0.2), 2)
                s["n"] = 0
                self._turn(-self.view[0], -self.view[1])         # and from there to and fro
                s["sent"] = self.clock()
            return True
        if shift:
            if s["moved"]:
                s["lag"].append(s["moved"] - s["sent"])
            s["pairs"] += [(s["from"], (a.x, a.y), self.view, (b.x, b.y), when - s["when"]) for a, b in alone if hypot(b.x - a.x, b.y - a.y) > 3]
        if still:
            spread = still[::max(len(still) // 14, 1)]
            s["still"] += [(s["from"], (a.x, a.y), self.view, (b.x, b.y), when - s["when"]) for a, b in spread]
        s["n"] += 1
        if s["n"] < len(self.PLAN):
            return True
        got = fit(s["pairs"], self.far) if len(s["pairs"]) >= 12 else None      # many balls that stand still say it best
        got = got if got and got[1] < 0.0015 else fit(s["still"], self.far) if len(s["still"]) >= 36 else None
        self.sure = bool(got and got[1] < 0.002)
        if not self.sure and got and self.failed < 3:
            self.failed, self._test = self.failed + 1, {}        # once more, before the targets are trusted
            return True
        if not self.sure:
            got = fit(s["pairs"], self.far) if len(s["pairs"]) >= 4 else None
        if got and got[1] < 0.012:
            self.lens = got[0]
            self.saw = when
            if s["lag"]:
                self.late = min(max(float(np.percentile(s["lag"], 25)), 0.008), 0.12)
        self._test = {}
        return True

    @staticmethod
    def _shift(before: list[Blob], now: list[Blob]) -> tuple[tuple[float, float], list] | None:
        """How far most things have gone together, and which is which."""
        best = None
        for a in before:
            for b in now:
                if not 0.6 < b.half / a.half < 1.6:
                    continue
                dx, dy = b.x - a.x, b.y - a.y
                reach, same = 8 + 0.2 * hypot(dx, dy), []
                for o in before:
                    n = min(now, key=lambda n: hypot(n.x - o.x - dx, n.y - o.y - dy))
                    if hypot(n.x - o.x - dx, n.y - o.y - dy) < reach:
                        same.append((o, n))
                rank = len(same), -hypot(dx, dy)
                if best is None or rank > best[0]:
                    best = rank, (dx, dy), same
        return best[1:] if best else None


def _per_pixel(self: Lens, x: float, y: float) -> float:
    return self.far / (self.far ** 2 + x * x + y * y)


Lens.turn_per_pixel = _per_pixel


def colour_from(text: str) -> str:
    m = re.search(r"\b(" + "|".join([*_HUES, *_PLAIN, "gray"]) + r")\b", text, re.I)
    return m[1].lower().replace("gray", "grey") if m else ""
