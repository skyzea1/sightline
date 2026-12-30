"""The small programs that Sightline writes for itself to play a game, and what runs them on this PC for every new picture.

The AI model writes one after it has watched the game; the user never sees or writes any. Such a program can look at the picture of the game, do sums,
press a few harmless keys and use the mouse inside the game. Everything else is refused before it runs: `Program` allows only the parts of Python
that are listed here, so no files, no other programs, no network, and no way round that through attributes. It is also stopped when it takes too long.
"""
from __future__ import annotations

import ast
import math
import time
from collections import deque
from dataclasses import dataclass, field
from types import SimpleNamespace

import numpy as np

KEYS = {"space", "enter", "up", "down", "left", "right", *"abcdefghijklmnopqrstuvwxyz0123456789"}     # no Esc, no combinations, no system keys
LONGEST = 24_000                 # characters in a program
STEP = 0.5                       # seconds that one step may take
PLAN = 6.0                       # and all steps that took long, together, in 10 seconds

GUIDE = '''The program is written in a small part of Python. It must define step(t), which the PC calls for every new picture, 24 to 60 times a second; t is the time in seconds since the
round began. Variables at the top of the program keep their values between steps (write `global name` in a function to change one). Never wait or loop until something happens:
look, decide, act, return. There are no imports, classes, try, with, files, getattr, hasattr, globals, type or print. Keep what you know in plain variables, lists and dicts.
Places are pixels of the play area: x from 0 to W to the right, y from 0 to H downwards. Colours are (red, green, blue).
Seeing:
  find((r,g,b), near=30, area=(x1,y1,x2,y2), least=20, most=None, merge=0, name=None)   every patch of that colour, the biggest first. near: how far each of r, g, b may be off. least, most: pixels in it.
      merge: joins patches so many pixels apart. Each has .x .y (middle) .left .top .right .bottom .w .h .size, and, by following it from picture to picture, .vx .vy (pixels per second), .id (stays the same) and .age (seconds).
      Give calls that look for different things in the same colour different names.
  moving(area=None, least=30, merge=6, name=None)   the same for everything that has just changed, whatever its colour
  colour(x, y)   the (r,g,b) there.      like(x, y, (r,g,b), near=30)   True or False
  count((r,g,b), near=30, area=None)     how many pixels have that colour
  mask((r,g,b), near=30, area=None)      the same as a table of True and False, for np
  img   the picture, a table [y][x][r,g,b];  before(seconds)   the picture so long ago (up to 1 second)
Acting:
  hold("left", "space")     these keys are down until the next step; keys not named are let go. Call it once in a step, with all of them. Without it, no key stays down.
  tap("space", 0.06)        presses a key for so long, once. While it is still down, or was let go less than 0.05 s ago, nothing happens and it returns False.
  point(x, y)               moves the mouse there.      click(x, y)   moves there and clicks.
  grab(x, y)                moves there and presses the button, which stays down: then point(...) in later steps drags, and drop() lets go. holding() tells whether it is down.
  note("words", value)      writes to a log that you read after the round. Note what the program saw and why it acted, when that changes: it is how you find mistakes.
Sums: math, np (array, zeros, abs, where, nonzero, argmax, argmin, argsort, unique, median, mean, sum, any, all, clip, minimum, maximum, diff, arange, stack, hypot, sqrt, sign, percentile, linspace, polyfit, cumsum, roll, flipud, fliplr, rot90, full, ones, copy, count_nonzero),
  random() from 0 to 1, dist(a, b) between two things, heappush, heappop, deque, and the usual range, len, min, max, sorted, sum, abs, round, enumerate, zip, int, float, list, dict, set, tuple, str, any, all, reversed, divmod, pow, map, filter.
Speed: a step should take under 15 ms. find over the whole picture takes about 1 ms, loops over single pixels take far too long: use mask and np. A plan may take up to 0.4 s now and then.'''


class Refused(ValueError):
    """Not a program that may run. The words tell the model what to put right."""


class TooSlow(RuntimeError):
    pass


_NODES = (ast.Module, ast.FunctionDef, ast.arguments, ast.arg, ast.Return, ast.Assign, ast.AugAssign, ast.AnnAssign, ast.For, ast.While, ast.If, ast.Expr, ast.Pass, ast.Break, ast.Continue,
          ast.Global, ast.Nonlocal, ast.BoolOp, ast.NamedExpr, ast.BinOp, ast.UnaryOp, ast.Lambda, ast.IfExp, ast.Dict, ast.Set, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp,
          ast.comprehension, ast.Compare, ast.Call, ast.keyword, ast.Constant, ast.Attribute, ast.Subscript, ast.Starred, ast.Name, ast.List, ast.Tuple, ast.Slice, ast.JoinedStr, ast.FormattedValue,
          ast.expr_context, ast.boolop, ast.operator, ast.unaryop, ast.cmpop, ast.Delete)
_MATHS = ("pi", "inf", "e", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sqrt", "hypot", "floor", "ceil", "exp", "log", "degrees", "radians", "copysign", "dist", "isfinite", "fabs", "fmod")
_NUMPY = ("array", "zeros", "abs", "where", "nonzero", "argmax", "argmin", "argsort", "unique", "median", "mean", "sum", "any", "all", "clip", "minimum", "maximum", "diff", "arange", "stack", "hypot",
          "sqrt", "sign", "percentile", "linspace", "polyfit", "cumsum", "roll", "flipud", "fliplr", "rot90", "full", "ones", "copy", "count_nonzero", "max", "min", "sort", "round", "floor", "ceil",
          "logical_and", "logical_or", "logical_not", "concatenate", "array_equal", "std", "var", "dot", "argwhere", "flatnonzero", "asarray", "zeros_like", "ones_like", "isin", "interp", "arctan2", "sin", "cos",
          "exp", "log", "square", "outer", "tile", "repeat", "convolve", "bincount", "inf", "pi", "nan", "isnan", "uint8", "int16", "int32", "int64", "float32", "float64", "bool_")
for _kind in (bool, np.uint8, np.float64):               # numpy loads a part of itself at the first use of these, which a program's own space does not allow
    for _way in ("any", "all", "sum", "mean", "max", "min", "std", "var", "cumsum", "round", "argsort", "nonzero"):
        getattr(np.ones((2, 2), _kind), _way)()
    np.ones((2, 2), _kind).any(axis=0), np.ones(3, _kind).clip(0, 1), np.percentile(np.ones(3), 50), np.median(np.ones(3))
_THING = ("x", "y", "left", "top", "right", "bottom", "w", "h", "size", "vx", "vy", "id", "age")
_METHODS = ("append", "pop", "popleft", "appendleft", "extend", "insert", "remove", "sort", "reverse", "index", "count", "clear", "copy", "get", "items", "keys", "values", "update", "setdefault", "add",
            "discard", "union", "intersection", "difference", "issubset", "join", "split", "startswith", "endswith", "lower", "upper", "strip", "shape", "T", "astype", "sum", "mean", "max", "min", "any", "all",
            "argmax", "argmin", "reshape", "ravel", "flatten", "tolist", "nonzero", "std", "ndim", "cumsum", "clip", "transpose", "argsort", "round", "item", "real")
_ATTRIBUTES = {*_MATHS, *_NUMPY, *_THING, *_METHODS}
_RESERVED = {"tick", "power", "times"}


class _Guard(ast.NodeTransformer):
    """Every loop and function looks at the clock, and sums cannot grow without end."""

    @staticmethod
    def _tick():
        return ast.Expr(ast.Call(ast.Name("_tick", ast.Load()), [], []))

    def _body(self, node):
        self.generic_visit(node)
        node.body.insert(0, self._tick())
        return node

    visit_For = visit_While = visit_FunctionDef = _body

    def visit_comprehension(self, node):
        self.generic_visit(node)
        node.ifs.insert(0, ast.Call(ast.Name("_tick", ast.Load()), [], []))
        return node

    def visit_Lambda(self, node):
        self.generic_visit(node)
        node.body = ast.IfExp(ast.Call(ast.Name("_tick", ast.Load()), [], []), node.body, ast.Constant(None))
        return node

    def visit_BinOp(self, node):
        self.generic_visit(node)
        name = {ast.Pow: "_power", ast.Mult: "_times"}.get(type(node.op))
        return ast.Call(ast.Name(name, ast.Load()), [node.left, node.right], []) if name else node

    def visit_AugAssign(self, node):
        if isinstance(node.op, ast.LShift):
            raise Refused("<<= is not allowed")
        self.generic_visit(node)
        return node


def _power(a, b):
    if isinstance(a, int) and isinstance(b, int) and (abs(b) > 64 or abs(a) > 10 ** 6):
        raise ValueError("the power is too big")
    return a ** b


def _times(a, b):
    for many, thing in ((a, b), (b, a)):
        if isinstance(many, int) and isinstance(thing, (list, tuple, str)) and many * len(thing) > 10 ** 6:
            raise ValueError("the list is too long")
    if isinstance(a, int) and isinstance(b, int) and max(abs(a), abs(b)) > 2 ** 256:
        raise ValueError("the number is too big")
    return a * b


def inspect(source: str) -> ast.Module:
    """The program as a tree, when every part of it is allowed. Raises Refused with the line otherwise."""
    if not isinstance(source, str) or not source.strip():
        raise Refused("there is no program")
    if len(source) > LONGEST:
        raise Refused(f"the program is longer than {LONGEST} characters")
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
        raise Refused(f"it is not valid: {e}") from None
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if not isinstance(node, _NODES):
            raise Refused(f"line {line}: {type(node).__name__} is not allowed")
        if isinstance(node, ast.Attribute) and node.attr not in _ATTRIBUTES:
            raise Refused(f"line {line}: .{node.attr} is not allowed")
        for name in ([node.id] if isinstance(node, ast.Name) else [node.name] if isinstance(node, ast.FunctionDef) else [node.arg] if isinstance(node, (ast.arg, ast.keyword)) and node.arg
                     else node.names if isinstance(node, (ast.Global, ast.Nonlocal)) else []):
            if name.startswith("_") and name != "_":
                raise Refused(f"line {line}: names that begin with _ are not allowed")
        if isinstance(node, ast.FunctionDef) and node.decorator_list:
            raise Refused(f"line {line}: decorators are not allowed")
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.LShift, ast.MatMult)):
            raise Refused(f"line {line}: this sum is not allowed")
        if isinstance(node, ast.FormattedValue) and node.format_spec is not None:
            for part in node.format_spec.values:
                if not isinstance(part, ast.Constant) or len(str(part.value)) > 6 or any(int(n) > 40 for n in "".join(c if c.isdigit() else " " for c in str(part.value)).split()):
                    raise Refused(f"line {line}: this format is not allowed")
    if not any(isinstance(n, ast.FunctionDef) and n.name == "step" and len(n.args.args) == 1 for n in tree.body):
        raise Refused("it must define step(t)")
    return tree


@dataclass(slots=True)
class Thing:
    x: float
    y: float
    left: int
    top: int
    right: int
    bottom: int
    w: int
    h: int
    size: int
    vx: float = 0.0
    vy: float = 0.0
    id: int = 0
    age: float = 0.0

    def __repr__(self) -> str:
        return f"({self.x:.0f},{self.y:.0f} {self.w}x{self.h} v{self.vx:.0f},{self.vy:.0f})"


class _Trail:
    """Follows the things of one kind from picture to picture."""

    def __init__(self):
        self.old: list[tuple[Thing, deque]] = []
        self.t, self.next = -1.0, 1

    def follow(self, now: list[Thing], t: float) -> None:
        if t == self.t:                                  # the same question twice in one picture
            for thing in now:
                same = next((o for o, _ in self.old if o.left == thing.left and o.top == thing.top and o.size == thing.size), None)
                if same:
                    thing.vx, thing.vy, thing.id, thing.age = same.vx, same.vy, same.id, same.age
            return
        gap = t - self.t
        old = self.old if gap < 0.4 else []
        pairs = []
        for i, (o, _) in enumerate(old):
            for j, n in enumerate(now[:80]):
                far = math.hypot(o.x + o.vx * gap - n.x, o.y + o.vy * gap - n.y)
                if far <= max(30, 0.9 * max(n.w, n.h, o.w, o.h)) or math.hypot(o.x - n.x, o.y - n.y) <= max(14, 0.6 * max(n.w, n.h)):
                    pairs.append((far + 40 * abs(math.log((n.size + 1) / (o.size + 1))), i, j))
        pasts: dict[int, tuple[int, deque]] = {}
        used = set()
        for _, i, j in sorted(pairs):
            if i not in used and j not in pasts:
                used.add(i)
                pasts[j] = old[i][0].id, old[i][1]
        kept = []
        for j, n in enumerate(now[:80]):
            if j in pasts:
                n.id, past = pasts[j]
            else:
                n.id, past, self.next = self.next, deque(maxlen=16), self.next + 1
            past.append((t, n.x, n.y))
            first = next(p for p in past if t - p[0] <= 0.14)
            if t - first[0] > 0.015:
                n.vx, n.vy = (n.x - first[1]) / (t - first[0]), (n.y - first[2]) / (t - first[0])
            n.age = t - past[0][0] if len(past) < 16 else max(t - past[0][0], self.ages.get(n.id, 0) + gap)
            kept.append((n, past))
        self.ages = {n.id: n.age for n, _ in kept}
        self.old, self.t = kept, t

    ages: dict = {}


@dataclass
class Wish:
    """What a step wants done."""
    hold: tuple[str, ...] = ()
    taps: list = field(default_factory=list)             # (key, seconds)
    mouse: list = field(default_factory=list)            # ("point" | "click" | "grab" | "drop", x, y), in order


class Program:
    """One program with its memory. see(img, t) runs a step and returns what it wants done."""

    def __init__(self, source: str, size: tuple[int, int] = (768, 768)):
        self.source = source
        tree = inspect(source)
        code = compile(ast.fix_missing_locations(_Guard().visit(inspect(source))), "<program>", "exec")
        self.W, self.H = size
        self.img, self.t = np.zeros((self.H, self.W, 3), np.uint8), 0.0
        self.past: deque = deque(maxlen=64)
        self.log: list[tuple[float, str]] = []
        self.wish, self.trails, self.down, self._until = Wish(), {}, False, 0.0
        self.tapped: dict[str, float] = {}               # key -> when it may be pressed again
        self.slow: deque = deque()
        self.worst = self.spent = 0.0
        self.steps = 0
        self.found: list[tuple] = []                      # what this step saw: (name, x1, y1, x2, y2)
        self.space = self._space()
        given = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)} | {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)} \
            | {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)} | set(self.space) | set(self.space["__builtins__"])
        if odd := sorted({n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - given):
            raise Refused(f"these names do not exist: {', '.join(odd)[:200]}")
        self._until = time.perf_counter() + 2.0
        try:
            exec(code, self.space)
        except TooSlow:
            raise Refused("the lines outside of step take too long") from None
        except Exception as e:
            raise Refused(f"it fails before the first step: {self.where(e)}") from None

    @staticmethod
    def where(e: BaseException) -> str:
        line, tb = 0, e.__traceback__
        while tb:
            if tb.tb_frame.f_code.co_filename == "<program>":
                line = tb.tb_lineno
            tb = tb.tb_next
        return f"{type(e).__name__} in line {line}: {str(e)[:200]}"

    def _tick(self) -> bool:
        if time.perf_counter() > self._until:
            raise TooSlow("a step took too long")
        return True

    def _space(self) -> dict:
        import heapq
        import random
        safe = {n: __builtins__[n] if isinstance(__builtins__, dict) else getattr(__builtins__, n) for n in
                ("len", "min", "max", "sorted", "sum", "abs", "round", "enumerate", "zip", "int", "float", "list", "dict", "set", "tuple", "str", "any", "all", "reversed", "divmod", "map", "filter", "bool",
                 "True", "False", "None", "isinstance", "iter", "next")}

        def few(*a):
            r = range(*a)
            if len(r) > 5_000_000:
                raise ValueError("the range is too long")
            return r
        def room(make):
            def made(shape, *a, **k):
                if int(np.prod(shape)) > 20_000_000:
                    raise ValueError("the table is too big")
                return make(shape, *a, **k)
            return made
        table = {n: getattr(np, n) for n in _NUMPY}
        table.update({n: room(table[n]) for n in ("zeros", "ones", "full")})
        return {"__builtins__": safe, "_tick": self._tick, "_power": _power, "_times": _times, "range": few, "pow": _power, "random": random.random, "deque": deque,
                "heappush": heapq.heappush, "heappop": heapq.heappop, "math": SimpleNamespace(**{n: getattr(math, n) for n in _MATHS}), "np": SimpleNamespace(**table),
                "dist": lambda a, b: math.hypot(a.x - b.x, a.y - b.y), "W": self.W, "H": self.H, "img": self.img, "find": self.find, "moving": self.moving, "colour": self.colour, "color": self.colour,
                "like": self.like, "count": self.count, "mask": self.mask, "before": self.before, "hold": self.hold, "tap": self.tap, "point": self.point, "click": self.click, "grab": self.grab,
                "drop": self.drop, "holding": lambda: self.down, "note": self.note}

    # --- seeing ---
    def _box(self, area) -> tuple[int, int, int, int]:
        if area is None:
            return 0, 0, self.W, self.H
        l, t, r, b = (int(round(float(v))) for v in area)
        return min(max(l, 0), self.W), min(max(t, 0), self.H), min(max(r, 0), self.W), min(max(b, 0), self.H)

    def _mask(self, colour, near, box) -> np.ndarray:
        import cv2
        l, t, r, b = box
        if r <= l or b <= t:
            return np.zeros((0, 0), np.uint8)
        low = np.array([min(max(int(c) - int(near), 0), 255) for c in tuple(colour)[:3]], np.uint8)
        high = np.array([min(max(int(c) + int(near), 0), 255) for c in tuple(colour)[:3]], np.uint8)
        return cv2.inRange(np.ascontiguousarray(self.img[t:b, l:r]), low, high)

    def _patches(self, mask: np.ndarray, box, least, most, merge, key) -> list[Thing]:
        import cv2
        out: list[Thing] = []
        if mask.size:
            joined = cv2.dilate(mask, np.ones((int(merge) + 1, int(merge) + 1), np.uint8)) if merge else mask
            many, labels, stats, middle = cv2.connectedComponentsWithStats(joined, connectivity=8)
            order = np.argsort(-stats[1:, 4])[:400] + 1
            if merge:
                sizes = np.bincount(labels[mask > 0], minlength=many)
            for n in order:
                l, t, w, h, size = (int(v) for v in stats[n])
                x, y = float(middle[n][0]), float(middle[n][1])
                if merge:
                    size, grown = int(sizes[n]), int(merge) // 2
                    l, t, w, h = l + grown, t + grown, max(w - 2 * grown, 1), max(h - 2 * grown, 1)
                if size < least or most is not None and size > most:
                    continue
                out.append(Thing(box[0] + x, box[1] + y, box[0] + l, box[1] + t, box[0] + l + w, box[1] + t + h, w, h, size))
        out.sort(key=lambda o: -o.size)
        self.trails.setdefault(key, _Trail()).follow(out, self.t)
        if len(self.trails) > 200:
            self.trails.pop(next(iter(self.trails)))
        if len(self.found) < 24:
            label = key if isinstance(key, str) else ",".join(map(str, key)) if isinstance(key, tuple) else str(key)
            self.found += [(label[:16], o.left, o.top, o.right, o.bottom) for o in out[:4]]
        return out

    def find(self, colour, near=30, area=None, least=20, most=None, merge=0, name=None) -> list[Thing]:
        box = self._box(area)
        return self._patches(self._mask(colour, near, box), box, least, most, merge, name or tuple(int(c) for c in tuple(colour)[:3]))

    def moving(self, area=None, least=30, merge=6, name=None) -> list[Thing]:
        import cv2
        box = l, t, r, b = self._box(area)
        old = self.before(0.05)
        if r <= l or b <= t:
            return []
        gone = cv2.absdiff(np.ascontiguousarray(self.img[t:b, l:r]), np.ascontiguousarray(old[t:b, l:r])).max(axis=2)
        return self._patches((gone > 24).astype(np.uint8), box, least, None, merge, name or "moving")

    def before(self, seconds=0.05) -> np.ndarray:
        return min(self.past, key=lambda p: abs(self.t - float(seconds) - p[0]))[1] if self.past else self.img

    def colour(self, x, y) -> tuple[int, int, int]:
        return tuple(int(v) for v in self.img[min(max(int(y), 0), self.H - 1), min(max(int(x), 0), self.W - 1)])

    def like(self, x, y, colour, near=30) -> bool:
        return all(abs(a - int(b)) <= near for a, b in zip(self.colour(x, y), colour))

    def count(self, colour, near=30, area=None) -> int:
        return int(np.count_nonzero(self._mask(colour, near, self._box(area))))

    def mask(self, colour, near=30, area=None) -> np.ndarray:
        return self._mask(colour, near, self._box(area)) > 0

    # --- acting ---
    @staticmethod
    def _key(key) -> str:
        key = {" ": "space", "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right"}.get(str(key).lower(), str(key).lower())
        if key not in KEYS:
            raise ValueError(f"the key {key[:20]!r} is not allowed")
        return key

    def hold(self, *keys) -> None:
        if len(keys) == 1 and isinstance(keys[0], (list, tuple, set)):
            keys = tuple(keys[0])
        self.wish.hold = tuple(dict.fromkeys((*self.wish.hold, *(self._key(k) for k in keys if k))))

    def tap(self, key, seconds=0.06) -> bool:
        key, seconds = self._key(key), min(max(float(seconds), 0.02), 3.0)
        if self.t < self.tapped.get(key, -1.0):
            return False
        self.tapped[key] = self.t + seconds + 0.05
        self.wish.taps.append((key, seconds))
        return True

    def _spot(self, x, y) -> tuple[float, float]:
        x, y = float(x), float(y)
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError("this is no place")
        return min(max(x, 1), self.W - 2), min(max(y, 1), self.H - 2)

    def _mouse(self, what: str, x, y) -> None:
        if len(self.wish.mouse) < 60:
            self.wish.mouse.append((what, *self._spot(x, y)))

    def point(self, x, y) -> None:
        self._mouse("point", x, y)

    def click(self, x, y) -> None:
        self._mouse("click", x, y)
        self.down = False

    def grab(self, x, y) -> None:
        self._mouse("grab", x, y)
        self.down = True

    def drop(self) -> None:
        if self.down:
            self.wish.mouse.append(("drop", 0, 0))
        self.down = False

    def note(self, *words) -> None:
        said = " ".join(f"{w:.1f}" if isinstance(w, float) else str(w) for w in words)[:240]
        if not self.log or self.log[-1][1] != said:
            self.log.append((self.t, said))
            if len(self.log) > 1500:
                del self.log[200:700]

    # --- running ---
    def see(self, img: np.ndarray, t: float) -> Wish:
        """One new picture. Raises what the program raises; Program.where tells the line."""
        self.img, self.t, self.wish, self.found = img, t, Wish(), []
        self.space["img"] = img
        began = time.perf_counter()
        self._until = began + STEP
        try:
            self.space["step"](t)
        finally:
            took = time.perf_counter() - began
            self.steps, self.spent, self.worst = self.steps + 1, self.spent + took, max(self.worst, took)
            self.past.append((t, img))
            while self.past and t - self.past[0][0] > 1.05:
                self.past.popleft()
        if took > 0.1:
            self.slow.append((t, took))
        while self.slow and t - self.slow[0][0] > 10:
            self.slow.popleft()
        if sum(s for _, s in self.slow) > PLAN:
            raise TooSlow("the steps take too long: under 15 ms is needed")
        return self.wish
