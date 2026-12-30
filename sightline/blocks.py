"""The safe blocks that a learned game skill is made of, and the player that runs one many times a second.

A skill is data, not a program: which things to look for, and rules such as "when a cactus will be here within 0.2 s, press space".
It can press a few harmless keys and use the mouse inside the game, and nothing else. `check` refuses whatever is not a block.

Places run from 0 to 1000 across the play area, both ways. Speeds are in the same units per second.
"""
from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from math import hypot

import numpy as np

KEYS = {"space", "enter", "up", "down", "left", "right", *"abcdefghijklmnopqrstuvwxyz0123456789"}     # no Esc, no combinations, no system keys
WIDE = 960                       # the picture is made this small before anything is looked for
MOST_THINGS, MOST_RULES, MOST_STEPS = 8, 16, 8

BLOCKS = '''A skill is one JSON object:
{"kind": "rules", "goal": "...", "length": 60,
 "things": {"NAME": {"colour": [r,g,b], "near": 40, "area": [x1,y1,x2,y2], "least": [w,h], "most": [w,h], "merge": 0}},
 "rules": [{"name": "...", "when": [CONDITION, ...], "do": ACTION, "rest": 0.1}],
 "start": [STEP, ...], "again": [STEP, ...], "over": {"still": 2, "when": [CONDITION, ...]}}
All places and sizes run from 0 to 1000 across the play area, x to the right and y down. Times are in seconds.
things: found by colour. "near": how far a colour may be off, 5 to 120. "area", "least", "most" and "merge" (joins parts that are so close) are optional.
  Things of the same colour are told apart by area and size. At most 8 things.
CONDITION, all in one "when" must hold, and an empty "when" always holds:
  {"see": "NAME", "in": [x1,y1,x2,y2], "count": 1}      at least so many are there; "in" and "count" are optional
  {"none": "NAME", "in": [x1,y1,x2,y2]}                 there is none
  {"arrives": "NAME", "x": 200, "within": 0.25}         the front of one that moves gets to that x (or "y") within so long; it copes with any speed.
      To act LATER on something that comes from the right, make x SMALLER or "within" shorter. To act EARLIER, make x larger or "within" longer.
      From the left it is the other way round for x, and from above a larger y is later.
  {"beside": "NAME", "to": "OTHER", "x": [a,b], "y": [c,d]}   the middle of NAME minus the middle of OTHER lies in these ranges; one of x and y may be left out
ACTION:
  {"tap": "space", "hold": 0.05}                        press a key and let go after so long
  {"keep": "down"}                                      the key stays down as long as the rule holds
  {"click": "NAME", "lead": 0.0}                        click one, aiming so many seconds ahead of its movement
  {"point": "NAME", "axis": "both", "lead": 0.0}        the pointer goes along with it; axis x, y or both
  {"steer": "ME", "to": "NAME", "keys": ["left","right"], "axis": "x", "slack": 20, "away": false}    keys that move ME towards NAME, or away from it
  Clicks, points and steers use the NAME nearest to "from": [x,y] when that is given, otherwise the lowest one.
"rest": so long the rule waits before it may act again. Rules are tried in order in each picture; at most 16.
STEP, for "start" (from the first screen) and "again" (from the screen after a round): {"tap": "space"}, {"at": [x,y]} for a click, {"wait": 0.5}. At most 8.
over: the round has ended when the picture stands still for so long, or when its conditions hold. While they hold, no rule acts. Give conditions when a key of the
  rules would also start the next round.
Keys: space enter up down left right a-z 0-9.
For an aim trainer in which the mouse turns the view, the whole skill is {"kind": "aim", "goal": "...", "length": 90, "colour": "" or a colour name, "mode": "auto", "shoot" or "track"}:
  shoot fires single shots, track holds the button on a target, auto finds out.'''


class Bad(ValueError):
    """Not a skill. The words tell the model what to put right."""


def _number(v, low: float, high: float, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high:
        raise Bad(f"{what} must be a number from {low:g} to {high:g}, not {str(v)[:40]!r}")
    return float(v)


def _numbers(v, many: int, low: float, high: float, what: str) -> list[float]:
    if not isinstance(v, (list, tuple)) or len(v) != many:
        raise Bad(f"{what} must be a list of {many} numbers")
    return [_number(x, low, high, what) for x in v]


def _box(v, what: str) -> list[float]:
    x1, y1, x2, y2 = _numbers(v, 4, 0, 1000, what)
    if x2 <= x1 or y2 <= y1:
        raise Bad(f"{what} must be [left, top, right, bottom]")
    return [x1, y1, x2, y2]


def _only(d, allowed: str, what: str) -> dict:
    if not isinstance(d, dict):
        raise Bad(f"{what} must be an object")
    if odd := set(d) - set(allowed.split()):
        raise Bad(f"{what}: unknown {', '.join(sorted(map(str, odd)))[:80]}")
    return d


def _key(v) -> str:
    if not isinstance(v, str) or v.lower() not in KEYS:
        raise Bad(f"the key {str(v)[:20]!r} is not allowed")
    return v.lower()


def _conditions(v, things: dict, what: str) -> list[dict]:
    if not isinstance(v, list) or len(v) > 6:
        raise Bad(f"{what} must be a list of at most 6 conditions")
    out = []
    for c in v:
        kinds = [k for k in ("see", "none", "arrives", "beside") if isinstance(c, dict) and k in c]
        if len(kinds) != 1:
            raise Bad(f"{what}: each condition is one of see, none, arrives, beside")
        kind = kinds[0]
        _only(c, {"see": "see in count", "none": "none in", "arrives": "arrives x y within in", "beside": "beside to x y"}[kind], what)
        for name in [c[kind], *([c.get("to")] if kind == "beside" else [])]:
            if name not in things:
                raise Bad(f"{what}: there is no thing called {str(name)[:40]!r}")
        got = {"kind": kind, "name": c[kind]}
        if "in" in c:
            got["in"] = _box(c["in"], f"{what} in")
        if kind == "see":
            got["count"] = int(_number(c.get("count", 1), 1, 99, f"{what} count"))
        elif kind == "arrives":
            if ("x" in c) == ("y" in c):
                raise Bad(f"{what}: arrives needs either x or y")
            got["axis"] = 0 if "x" in c else 1
            got["at"] = _number(c.get("x", c.get("y")), 0, 1000, f"{what} x or y")
            got["within"] = _number(c.get("within", 0.2), 0, 5, f"{what} within")
        elif kind == "beside":
            got["to"] = c["to"]
            for axis in ("x", "y"):
                if axis in c:
                    got[axis] = sorted(_numbers(c[axis], 2, -1000, 1000, f"{what} {axis}"))
            if "x" not in got and "y" not in got:
                raise Bad(f"{what}: beside needs x or y")
        out.append(got)
    return out


def _action(a, things: dict, what: str) -> dict:
    kinds = [k for k in ("tap", "keep", "click", "point", "steer") if isinstance(a, dict) and k in a]
    if len(kinds) != 1:
        raise Bad(f"{what}: do is one of tap, keep, click, point, steer")
    kind = kinds[0]
    _only(a, {"tap": "tap hold", "keep": "keep", "click": "click lead from", "point": "point axis lead from", "steer": "steer to keys axis slack away from"}[kind], what)
    if kind in ("tap", "keep"):
        return {"kind": kind, "key": _key(a[kind]), "hold": _number(a.get("hold", 0.05), 0.01, 2, f"{what} hold")}
    names = [a[kind], *([a.get("to")] if kind == "steer" else [])]
    for name in names:
        if name not in things:
            raise Bad(f"{what}: there is no thing called {str(name)[:40]!r}")
    got = {"kind": kind, "name": a[kind], "lead": _number(a.get("lead", 0), 0, 2, f"{what} lead")}
    if "from" in a:
        got["from"] = _numbers(a["from"], 2, 0, 1000, f"{what} from")
    if kind != "click":
        got["axis"] = a.get("axis", "both" if kind == "point" else "x")
        if got["axis"] not in (("x", "y", "both") if kind == "point" else ("x", "y")):
            raise Bad(f"{what}: axis is x or y" + (" or both" if kind == "point" else ""))
    if kind == "steer":
        if not isinstance(a.get("keys"), list) or len(a["keys"]) != 2:
            raise Bad(f"{what}: steer needs two keys")
        got.update(to=a["to"], keys=[_key(k) for k in a["keys"]], slack=_number(a.get("slack", 20), 0, 500, f"{what} slack"), away=a.get("away") is True)
    return got


def _steps(v, what: str) -> list[dict]:
    if not isinstance(v, list) or len(v) > MOST_STEPS:
        raise Bad(f"{what} must be a list of at most {MOST_STEPS} steps")
    out = []
    for s in v:
        if not isinstance(s, dict) or len(s) != 1 or next(iter(s)) not in ("tap", "at", "wait"):
            raise Bad(f"{what}: each step is one of tap, at, wait")
        kind, value = next(iter(s.items()))
        out.append({kind: _key(value) if kind == "tap" else _numbers(value, 2, 0, 1000, f"{what} at") if kind == "at" else _number(value, 0, 10, f"{what} wait")})
    return out


def check(raw) -> dict:
    """The skill with everything filled in. Raises Bad for anything that is not made of the blocks."""
    if not isinstance(raw, dict):
        raise Bad("the skill must be one JSON object")
    kind = raw.get("kind", "rules")
    length = _number(raw.get("length", 60), 3, 300, "length")
    if kind == "aim":
        from .aim import colour_from
        _only(raw, "kind goal length colour mode", "the skill")
        colour, mode = raw.get("colour") or "", raw.get("mode", "auto")
        if colour and (not isinstance(colour, str) or colour_from(colour) != colour.lower()):
            raise Bad("colour must be the name of a colour, or empty")
        if mode not in ("auto", "shoot", "track"):
            raise Bad("mode is auto, shoot or track")
        return {"kind": "aim", "goal": str(raw.get("goal", ""))[:300], "length": length, "colour": colour.lower(), "mode": mode}
    if kind != "rules":
        raise Bad("kind is rules or aim")
    _only(raw, "kind goal length things rules start again over", "the skill")
    named = raw.get("things")
    if not isinstance(named, dict) or not 0 < len(named) <= MOST_THINGS:
        raise Bad(f"things must have 1 to {MOST_THINGS} entries")
    things = {}
    for name, t in named.items():
        _only(t, "colour near area least most merge", f"thing {name}")
        things[name] = {"colour": _numbers(t.get("colour"), 3, 0, 255, f"{name} colour"), "near": _number(t.get("near", 40), 5, 120, f"{name} near"),
                        "area": _box(t.get("area", [0, 0, 1000, 1000]), f"{name} area"), "least": _numbers(t.get("least", [4, 4]), 2, 0, 1000, f"{name} least"),
                        "most": _numbers(t.get("most", [1000, 1000]), 2, 1, 1000, f"{name} most"), "merge": _number(t.get("merge", 0), 0, 100, f"{name} merge")}
    listed = raw.get("rules")
    if not isinstance(listed, list) or not 0 < len(listed) <= MOST_RULES:
        raise Bad(f"rules must have 1 to {MOST_RULES} entries")
    rules = []
    for n, r in enumerate(listed, 1):
        what = f"rule {n}"
        _only(r, "name when do rest", what)
        rules.append({"name": str(r.get("name", what))[:60], "when": _conditions(r.get("when", []), things, what), "do": _action(r.get("do"), things, what),
                      "rest": _number(r.get("rest", 0.1), 0, 10, f"{what} rest")})
    over = _only(raw.get("over", {}), "still when", "over")
    return {"kind": "rules", "goal": str(raw.get("goal", ""))[:300], "length": length, "things": things, "rules": rules,
            "start": _steps(raw.get("start", []), "start"), "again": _steps(raw.get("again", raw.get("start", [])), "again"),
            "over": {"still": _number(over.get("still", 2), 0.3, 20, "still"), "when": _conditions(over.get("when", []), things, "over")}}


# --- the eye --------------------------------------------------------------------------------
@dataclass
class Spot:
    x: float                     # its middle
    y: float
    w: float
    h: float
    vx: float = 0.0
    vy: float = 0.0
    past: deque = field(default_factory=lambda: deque(maxlen=12), repr=False)

    def stopped(self, axis: int) -> bool:
        """It has just frozen, as everything does when the round is over. A key pressed then would start the next one at once."""
        if len(self.past) < 2:
            return False
        a, b, speed = self.past[-2], self.past[-1], (self.vx, self.vy)[axis]
        due = abs(speed) * (b[0] - a[0])
        return due > 3 and abs(b[1 + axis] - a[1 + axis]) < 0.2 * due

    def inside(self, box) -> bool:
        return box[0] <= self.x <= box[2] and box[1] <= self.y <= box[3]


def shrink(img: np.ndarray) -> np.ndarray:
    step = max(round(img.shape[1] / WIDE), 1)
    return img[::step, ::step]


def find(small: np.ndarray, thing: dict) -> list[Spot]:
    """Everything of this colour and size."""
    import cv2
    tall, wide = small.shape[:2]
    kx, ky = 1000 / wide, 1000 / tall
    l, t, r, b = (int(round(v)) for v in (thing["area"][0] / kx, thing["area"][1] / ky, thing["area"][2] / kx, thing["area"][3] / ky))
    part = small[t:b, l:r]
    if part.size == 0:
        return []
    part = np.ascontiguousarray(part)
    low = [max(c - thing["near"], 0) for c in thing["colour"]]
    high = [min(c + thing["near"], 255) for c in thing["colour"]]
    mask = joined = cv2.inRange(part, np.array(low, np.uint8), np.array(high, np.uint8))
    if thing["merge"]:
        joined = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((max(int(thing["merge"] / ky), 1), max(int(thing["merge"] / kx), 1)), np.uint8),
                                  borderType=cv2.BORDER_CONSTANT, borderValue=0)
    count, _, stats, middle = cv2.connectedComponentsWithStats(joined, connectivity=8)
    out = []
    for n in range(1, min(count, 400)):
        x, y, w, h, _ = stats[n]
        if thing["least"][0] <= w * kx <= thing["most"][0] and thing["least"][1] <= h * ky <= thing["most"][1]:
            out.append(Spot((l + x + w / 2) * kx, (t + y + h / 2) * ky, w * kx, h * ky))
    return out


def palette(img: np.ndarray, most: int = 30) -> list[dict]:
    """The things in a picture that stand out from its background, with their real colours and places. A model cannot read these off a picture exactly."""
    import cv2
    small = np.ascontiguousarray(shrink(img))
    tall, wide = small.shape[:2]
    coarse = (small // 32).astype(np.int32)
    code = coarse[..., 0] * 64 + coarse[..., 1] * 8 + coarse[..., 2]
    codes, counts = np.unique(code, return_counts=True)
    out = []
    for c in codes[np.argsort(-counts)][:24]:
        mask = (code == c).astype(np.uint8)
        share = mask.mean()
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        for n in np.argsort(-stats[1:, 4])[:6] + 1:
            x, y, w, h, pixels = stats[n]
            if pixels < 12:
                break
            colour = np.median(small[y:y + h, x:x + w][labels[y:y + h, x:x + w] == n], axis=0)
            out.append({"colour": [int(v) for v in colour], "box": [round(x * 1000 / wide), round(y * 1000 / tall), round((x + w) * 1000 / wide), round((y + h) * 1000 / tall)],
                        "share": round(float(pixels / mask.size), 4), "all of that colour": round(float(share), 4)})
    out.sort(key=lambda o: -o["share"])
    return out[:most]


# --- the player -----------------------------------------------------------------------------
class Player:
    """Runs the rules of one skill. `hand` has down(key), up(key), move(x, y) and click(x, y), with places from 0 to 1000."""

    def __init__(self, skill: dict, hand):
        self.skill, self.hand = skill, hand
        self.spots: dict[str, list[Spot]] = {n: [] for n in skill["things"]}
        self.last = [-1e9] * len(skill["rules"])         # when each rule acted
        self.acted = [0] * len(skill["rules"])           # how often
        self.held: dict[int, float] = {}                 # tapped keys: rule -> when to let go
        self.down: dict[str, int] = {}                   # key -> how many rules want it down
        self.kept: dict[int, str] = {}                   # keep and steer: rule -> its key
        self.pictures, self.seen = 0, dict.fromkeys(skill["things"], 0)
        self.log: list[tuple[float, str]] = []

    # keys may be wanted by several rules at once
    def _press(self, key: str) -> None:
        self.down[key] = self.down.get(key, 0) + 1
        if self.down[key] == 1:
            self.hand.down(key)

    def _release(self, key: str) -> None:
        self.down[key] = self.down.get(key, 1) - 1
        if self.down[key] <= 0:
            self.down.pop(key)
            self.hand.up(key)

    def let_go(self) -> None:
        for key in list(self.down):
            self.hand.up(key)
        self.down, self.held, self.kept = {}, {}, {}

    def look(self, img: np.ndarray, t: float) -> None:
        small = shrink(img)
        self.pictures += 1
        for name, thing in self.skill["things"].items():
            now, before = find(small, thing), list(self.spots[name])
            self.seen[name] += bool(now)
            pairs = sorted((hypot(a.x + a.vx * (t - a.past[-1][0]) - b.x, a.y + a.vy * (t - a.past[-1][0]) - b.y), i, j)
                           for i, a in enumerate(before) for j, b in enumerate(now))
            taken_a, taken_b = set(), set()
            for far, i, j in pairs:
                if i in taken_a or j in taken_b or far > max(60, 1.5 * max(now[j].w, now[j].h)):
                    continue
                taken_a.add(i)
                taken_b.add(j)
                now[j].past = before[i].past
            for s in now:
                s.past.append((t, s.x, s.y))
                old = next((p for p in s.past if t - p[0] < 0.15), None)
                if old and t - old[0] >= 0.025:
                    s.vx, s.vy = (s.x - old[1]) / (t - old[0]), (s.y - old[2]) / (t - old[0])
            self.spots[name] = now

    def true(self, c: dict) -> bool:
        spots = [s for s in self.spots[c["name"]] if "in" not in c or s.inside(c["in"])]
        if c["kind"] == "see":
            return len(spots) >= c["count"]
        if c["kind"] == "none":
            return not spots
        if c["kind"] == "arrives":
            for s in spots:
                place, speed, half = (s.x, s.vx, s.w / 2) if c["axis"] == 0 else (s.y, s.vy, s.h / 2)
                if abs(speed) < 5 or s.stopped(c["axis"]):
                    continue
                way = (c["at"] - (place + half * (1 if speed > 0 else -1))) / speed      # seconds until its front is there
                if way <= c["within"] and (c["at"] - (place - half * (1 if speed > 0 else -1))) / speed > 0:       # and its end is not past it
                    return True
            return False
        return any(all(axis not in c or c[axis][0] <= getattr(a, axis) - getattr(b, axis) <= c[axis][1] for axis in "xy")
                   for a in spots for b in self.spots[c["to"]] if a is not b)

    def _one(self, name: str, a: dict) -> Spot | None:
        spots = self.spots[name]
        if "from" in a:
            return min(spots, key=lambda s: hypot(s.x - a["from"][0], s.y - a["from"][1]), default=None)
        return max(spots, key=lambda s: s.y, default=None)

    def step(self, img: np.ndarray, t: float) -> None:
        """One new picture."""
        self.look(img, t)
        for n in [n for n, until in self.held.items() if t >= until]:
            del self.held[n]
            self._release(self.skill["rules"][n]["do"]["key"])
        ended = self.skill["over"]["when"]
        ended = bool(ended) and all(self.true(c) for c in ended)         # then nothing is pressed any more
        for n, r in enumerate(self.skill["rules"]):
            a, want = r["do"], None
            holds = not ended and all(self.true(c) for c in r["when"])
            if a["kind"] in ("keep", "steer"):
                if holds and a["kind"] == "keep":
                    want = a["key"]
                elif holds:
                    me, to = self._one(a["name"], {}), self._one(a["to"], a)
                    if me and to:
                        gap = getattr(to, a["axis"]) + getattr(to, "v" + a["axis"]) * a["lead"] - getattr(me, a["axis"])
                        if a["away"] or abs(gap) > a["slack"]:
                            want = a["keys"][int(bool(gap > 0) != a["away"])]
                if want != self.kept.get(n):
                    if n in self.kept:
                        self._release(self.kept.pop(n))
                    if want:
                        self.kept[n] = want
                        self._press(want)
                        self._note(n, t, want)
                continue
            if not holds or t - self.last[n] < r["rest"] or n in self.held:
                continue
            if a["kind"] == "tap":
                self._press(a["key"])
                self.held[n] = t + a["hold"]
                self._note(n, t, a["key"])
            else:
                s = self._one(a["name"], a)
                if not s:
                    continue
                x, y = min(max(s.x + s.vx * a["lead"], 0), 1000), min(max(s.y + s.vy * a["lead"], 0), 1000)
                if a["kind"] == "click":
                    self.hand.click(x, y)
                    self._note(n, t, f"{x:.0f},{y:.0f}")
                else:
                    self.hand.move(x if a["axis"] != "y" else None, y if a["axis"] != "x" else None)
                    self.last[n] = t
                    self.acted[n] += 1

    def _note(self, n: int, t: float, what: str) -> None:
        self.last[n] = t
        self.acted[n] += 1
        self.log.append((t, f"{self.skill['rules'][n]['name']}: {what}"))
        del self.log[:-400]


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "game"
