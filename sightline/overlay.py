"""Draws on top of the screen with a pen: circles, arrows, lines, sketches and words. Clicks go straight through it.

It runs in its own process, so drawing never delays a click. It is left out of screen captures, so
Sightline's own checks and screenshots do not see the drawings.
"""
from __future__ import annotations

import math
import multiprocessing as mp
import os
import threading
import time
from dataclasses import dataclass, field

from . import bg_win, ink
from .system import desktop

Rect = desktop.Rect
SHAPES = ("circle", "box", "underline", "highlight", "cross", "tick", "arrow", "line", "path", "text")


@dataclass
class Drawing:
    """One thing drawn for the user, in screen pixels."""
    shape: str = "circle"
    rect: Rect | None = None                 # what it is drawn around, or the area it fills
    points: list = field(default_factory=list)
    text: str = ""
    colour: str = "orange"
    size: float = 1.0                        # 1 is normal, 1.7 is big or thick
    id: int = 0                              # a new id is drawn stroke by stroke; a known one just moves
    point: bool = True                       # an arrow from the words to the thing


def hide_from_capture(hwnd: int) -> None:
    if os.environ.get("SIGHTLINE_SHOW_IN_CAPTURE") != "1":  # set only by the tests that photograph the marks
        desktop.hide_from_capture(hwnd)


def _overlap(a: Rect, b: Rect) -> int:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def place_label(box: Rect, size: tuple[int, int], screen: Rect, avoid: list[Rect], gap: int = 56) -> Rect:
    """Where the label goes: on screen, near the box, and not on top of any marked control or other label."""
    w, h = size
    l, t, r, b = box
    cx, cy = (l + r) // 2, (t + b) // 2
    best = None
    for far in (gap, gap * 2, gap * 4):
        spots = [(r + far, cy - h // 2), (l - far - w, cy - h // 2), (cx - w // 2, b + far), (cx - w // 2, t - far - h),
                 (r + far, b + far), (l - far - w, b + far), (r + far, t - far - h), (l - far - w, t - far - h)]
        for order, (x, y) in enumerate(spots):
            fx = min(max(x, screen[0] + 8), screen[2] - w - 8)
            fy = min(max(y, screen[1] + 8), screen[3] - h - 8)
            spot = (fx, fy, fx + w, fy + h)
            cost = (sum(_overlap(spot, a) for a in [box, *avoid]), abs(fx - x) + abs(fy - y) + far + order)
            if best is None or cost < best[0]:
                best = (cost, spot)
        if best[0][0] == 0:
            break
    return best[1]


def edge_point(box: Rect, toward: tuple[float, float]) -> tuple[float, float]:
    """The point on the edge of the box nearest to the straight line from its centre towards a point."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    dx, dy = toward[0] - cx, toward[1] - cy
    if not dx and not dy:
        return cx, cy
    scale = min((box[2] - box[0]) / 2 / abs(dx) if dx else math.inf, (box[3] - box[1]) / 2 / abs(dy) if dy else math.inf)
    return cx + dx * min(scale, 1), cy + dy * min(scale, 1)


class _Painter:
    PEN = 900                            # pen speed: milliseconds for 1000 pixels, within the limits below
    TRAIL, WISP = 0.32, 130              # the wisp behind the pointer: seconds until it is gone, and its length
    # Whole lines on top of each other, each shorter and wider: thin and faint at the end, without seams. The light green
    # ones underneath show it on a dark window, the dark ones on a light one. Share of the length, width, colour, alpha.
    VENOM = ((1, 5.5, 0x8CF07A, 60), (0.75, 8, 0x8CF07A, 60), (0.45, 10.5, 0x8CF07A, 70),
             (1, 1.8, 0x0B0D0C, 60), (0.75, 3, 0x0B0D0C, 70), (0.5, 4.2, 0x0B0D0C, 80), (0.28, 5.4, 0x0B0D0C, 80))

    def __init__(self):
        vs = desktop.virtual_screen()
        self.canvas = ink.Canvas(*vs, topmost=True)
        self.glow_canvas = ink.Canvas(*vs, topmost=False) if hasattr(ink.Canvas, "place_above") else None
        self.unit = desktop.scale()
        self.items: list[Drawing] = []
        self.born: dict[int, float] = {}
        self.ripple: tuple | None = None
        self.ghost: dict | None = None       # persistent gliding Mirage ghost cursor state for UIA mode
        self.glow_hwnd: int = 0              # controlled window HWND receiving pulsing cyan-violet border glow
        self.glow_started: float = 0.0
        self.glow_shown = False
        self.trail: list[tuple] = []     # where Sightline moved the pointer: x, y, when
        self.shown = False
        self.moving = False              # fast animation (cursor glide / ripple)
        self.glow_only = False           # slow breathing glow (low FPS to keep dwm.exe GPU < 3%)

    def _plan(self, d: Drawing, taken: list[Rect], number: int):
        """Everything a drawing consists of: its strokes, its words and where they go."""
        u = self.unit
        lines = [] if d.shape in ("text", "highlight") else ink.strokes(d.shape, d.rect, d.points, u, d.id)
        words = (f"{number}. " if number else "") + d.text if d.text or number else ""
        size, plate = round(16 * u * (1 + (d.size - 1) * 0.5)), None
        if d.shape == "text":
            size, words = round(30 * u * d.size), d.text
            x, y = d.points[0]
            screen = desktop.monitor_rect(int(x), int(y))
            wide, high = self.canvas.measure(words, size, min(900 * u, screen[2] - screen[0] - 40))
            x, y = min(max(x - wide / 2, screen[0] + 8), screen[2] - wide - 8), min(max(y - high / 2, screen[1] + 8), screen[3] - high - 8)
            plate = (round(x), round(y), round(x + wide), round(y + high))
        elif words:
            m = round(9 * u)
            wide, high = self.canvas.measure(words, size, 300 * u)
            box = d.rect or _bounds(d.points[:1] if d.shape in ("arrow", "line") else d.points)
            if lines and d.rect:
                box = _bounds([q for stroke in lines for q in stroke])
            around = tuple(round(v) for v in box)
            screen = desktop.monitor_rect((around[0] + around[2]) // 2, (around[1] + around[3]) // 2)
            pointed = d.point and d.shape not in ("arrow", "line", "path")
            plate = place_label(around, (wide + 2 * m, high + round(1.2 * m)), screen, taken, round((46 if pointed else 12) * u))
            if pointed:
                centre = ((plate[0] + plate[2]) / 2, (plate[1] + plate[3]) / 2)
                tip = edge_point(around, centre)
                gone = math.dist(tip, centre) or 1
                tip = (tip[0] + (centre[0] - tip[0]) / gone * 5 * u, tip[1] + (centre[1] - tip[1]) / gone * 5 * u)
                lines = lines + ink.arrow(edge_point(plate, tip), tip, u, 0.2 if d.id % 2 else -0.2)
        return lines, words, size, plate

    def _venom(self, now: float) -> None:
        """A dark wisp with a light edge right behind the pointer. It draws in as soon as the pointer rests."""
        self.trail = [p for p in self.trail if now - p[2] < self.TRAIL]
        if not self.trail:
            return
        u, (x, y, t) = self.unit, self.trail[-1]
        whole = left = self.WISP * u * (1 - (now - t) / self.TRAIL)
        wisp = [(x, y)]                          # from the pointer backwards
        for x0, y0, t0 in reversed(self.trail[:-1]):
            long = math.dist((x0, y0), (x, y))
            if t - t0 > 0.12 or left <= 0:       # it stood still in between, or this is long enough
                break
            steps = max(1, math.ceil(long / (5 * u)))
            for n in range(1, steps + 1):
                gone = whole - left + long * n / steps
                if not long or gone > whole:
                    break
                sway = math.sin(gone / (12 * u)) * 2.4 * u * gone / whole
                wisp.append((x + (x0 - x) * n / steps - (y0 - y) / long * sway, y + (y0 - y) * n / steps + (x0 - x) / long * sway))
            left -= long
            x, y, t = x0, y0, t0
        for share, wide, colour, alpha in self.VENOM:
            self.canvas.line(wisp[:max(2, round(len(wisp) * share))], colour, wide * u, alpha)

    def draw(self) -> None:
        c, u, now = self.canvas, self.unit, time.perf_counter()
        c.clear()
        self.moving = False
        taken = [tuple(d.rect) for d in self.items if d.rect]
        steps = [d.id for d in self.items if d.text and d.point and d.shape not in ("text", "arrow", "line", "path")]
        count = 0
        for d in self.items:
            labelled = len(steps) > 1 and d.id in steps
            count += labelled
            lines, words, size, plate = self._plan(d, taken, count if labelled else 0)
            if plate:
                taken.append(plate)
            colour = ink.COLOURS.get(d.colour, ink.COLOURS["orange"])
            spent = (now - self.born.setdefault(d.id, now)) * 1000
            if d.shape == "highlight":
                l, t, r, b = d.rect
                grown = min(1, spent / 260)
                c.fill((l - 3, t - 2, round(l + (r - l + 6) * grown), b + 2), colour if d.colour != "orange" else ink.COLOURS["yellow"], 95, 5 * u)
                spent -= 260
            for stroke in lines:
                long = sum(math.dist(a, b) for a, b in zip(stroke, stroke[1:]))
                needs = min(620, max(90, long * self.PEN / 1000 / u))
                if spent <= 0:
                    break
                k = min(1, spent / needs)
                c.ink(ink.part(stroke, 1 - (1 - k) ** 1.8), colour, 4 * u * d.size)     # quick at first, slower at the end
                spent -= needs
            if words and spent > 0:
                fade = min(1, spent / 160)
                if d.shape == "text":
                    c.outlined(words, plate[0], plate[1], size, plate[2] - plate[0] + 4, colour, fade)
                else:
                    m = round(9 * u)
                    c.fill(plate, 0x14161B, int(232 * fade), 9 * u)
                    c.words(words, plate[0] + m, plate[1] + round(0.6 * m), size, plate[2] - plate[0], 0xFFFFFF, fade)
            if spent < 170:
                self.moving = True
        if self.trail:
            self._venom(now)
            self.moving = True               # once more after the last of it, to wipe the screen
        if self.ripple:
            x, y, begun = self.ripple
            k = (now - begun) / 0.42
            if k >= 1:
                self.ripple = None
            else:
                r = (7 + 19 * k) * u
                ring = [(x + r * math.cos(i / 32 * math.tau), y + r * math.sin(i / 32 * math.tau)) for i in range(33)]
                c.ink(ring, ink.COLOURS["blue"], 3 * u, 1 - k)
                self.moving = True
        if self.ghost:
            g = self.ghost
            gx, gy, arrived = _ghost_pos(g, now)
            fade_at = g["fade_at"] or (g["started"] + g["glide"] + 3.2)
            if now >= fade_at + 0.28:
                self.ghost = None
            else:
                alpha = 1.0 if now < fade_at else max(0.0, 1.0 - (now - fade_at) / 0.28)
                if self.glow_hwnd and bg_win.is_point_occluded(self.glow_hwnd, int(gx), int(gy), desktop.OWN_PIDS):
                    alpha = 0.0
                gkind, grect, glabel = g["kind"], g["rect"], g["label"]
                accent = 0x38BDF8 if gkind == "click" else 0xA78BFA
                body_col = 0xC084FC if gkind == "click" else 0x818CF8
                rim_col = 0xF472B6 if gkind == "click" else 0x38BDF8
                scale = 1.0
                if arrived >= 0:
                    if arrived < 0.18:
                        scale = 1.0 - 0.12 * math.sin((arrived / 0.18) * math.pi)
                    rk = arrived / 0.58
                    if rk < 1.0:
                        rfade = (1.0 - rk ** 1.45) * alpha
                        if grect and grect[2] > grect[0] and grect[3] > grect[1]:
                            gh_r = min(10.0 * u, (grect[3] - grect[1]) / 2.0, (grect[2] - grect[0]) / 2.0)
                            c.stroke_round(grect, accent, int(165 * rfade), 1.9 * u, gh_r)
                        # Concentric glowing cyan/blue click ripple centered at exact cursor tip (gx, gy)
                        rad1 = (6 + 22 * rk) * u
                        ring1 = [(gx + rad1 * math.cos(i / 28 * math.tau), gy + rad1 * math.sin(i / 28 * math.tau)) for i in range(29)]
                        c.ink(ring1, accent, 2.3 * u, 0.85 * rfade)
                        rad2 = (3 + 12 * rk) * u
                        ring2 = [(gx + rad2 * math.cos(i / 24 * math.tau), gy + rad2 * math.sin(i / 24 * math.tau)) for i in range(25)]
                        c.ink(ring2, 0x7DD3FC if gkind == "click" else 0xC4B5FD, 1.5 * u, 0.65 * rfade)
                # Sole stylized glowing violet/cyan translucent Sightline pointer (NO default white arrow!)
                su = u * scale
                stylized_ptr = [
                    (gx, gy),
                    (gx, gy + 19.5 * su),
                    (gx + 5.2 * su, gy + 15.0 * su),
                    (gx + 9.4 * su, gy + 22.5 * su),
                    (gx + 12.4 * su, gy + 21.0 * su),
                    (gx + 8.4 * su, gy + 13.5 * su),
                    (gx + 14.8 * su, gy + 13.0 * su),
                ]
                # Soft neon aura + single translucent violet/cyan glass cursor with crisp luminous rim
                c.polygon(stylized_ptr, accent, int(45 * alpha), edge=accent, edge_width=4.4 * u, edge_alpha=int(70 * alpha))
                c.polygon(stylized_ptr, body_col, int(185 * alpha), edge=rim_col, edge_width=1.9 * u, edge_alpha=int(245 * alpha))
                # Sleek dark translucent rounded pill badge with glowing cyan/blue accent border
                if glabel:
                    fsize = max(10, round(11.5 * u))
                    tw, th = c.measure(glabel, fsize, 180 * u)
                    px_pad, py_pad = round(10 * u), round(3.8 * u)
                    bx, by = round(gx + 16 * u), round(gy + 20 * u)
                    bw, bh = tw + 2 * px_pad, th + 2 * py_pad
                    pill_rect = (bx, by, bx + bw, by + bh)
                    rad_p = bh / 2.0
                    c.fill(pill_rect, 0x141822, int(230 * alpha), rad_p)
                    c.stroke_round(pill_rect, accent, int(70 * alpha), 3.6 * u, rad_p)
                    c.stroke_round(pill_rect, accent, int(235 * alpha), 1.4 * u, rad_p)
                    c.words(glabel, bx + px_pad, by + py_pad - round(0.5 * u), fsize, bw, 0xFFFFFF, alpha)
                if alpha > 0.01 and (arrived < 0.62 or g["fade_at"]):
                    self.moving = True
        glow_active = False
        gc = self.glow_canvas
        if gc is not None:
            gc.clear()
        if self.glow_hwnd:
            if not desktop.exists(self.glow_hwnd):
                self.glow_hwnd = 0
            elif desktop.shown(self.glow_hwnd):
                gl, gt, gr, gb = desktop.frame_rect(self.glow_hwnd)
                if gr - gl > 40 and gb - gt > 40:
                    pulse = 0.62 + 0.38 * math.sin((now - self.glow_started) * 2.0)
                    mix = 0.5 + 0.5 * math.sin((now - self.glow_started) * 1.0)
                    rr = round(0x38 + (0xA7 - 0x38) * mix)
                    gg = round(0xBD + (0x8B - 0xBD) * mix)
                    bb = round(0xF8 + (0xFA - 0xF8) * mix)
                    glow_col = (rr << 16) | (gg << 8) | bb
                    rad_g = 10.0 * u
                    outer = (gl - round(2 * u), gt - round(2 * u), gr + round(2 * u), gb + round(2 * u))
                    inner = (gl + round(1 * u), gt + round(1 * u), gr - round(1 * u), gb - round(1 * u))
                    target_c = gc if gc is not None else c
                    target_c.stroke_round(outer, glow_col, int(50 * pulse), 6.0 * u, rad_g + 2.0 * u)
                    target_c.stroke_round(inner, glow_col, int(130 * pulse), 3.0 * u, rad_g)
                    target_c.stroke_round(inner, 0xE0F2FE if mix < 0.5 else 0xEDE9FE, int(205 * pulse), 1.4 * u, rad_g)
                    glow_active = True
                    self.glow_only = True
        if gc is not None:
            if glow_active or self.glow_shown:
                gc.show()
            if glow_active != self.glow_shown:
                gc.visible(glow_active)
                self.glow_shown = glow_active
            if glow_active and self.glow_hwnd:
                gc.place_above(self.glow_hwnd)
        wanted = bool(self.items or self.ripple or self.trail or self.ghost or (glow_active and gc is None))
        if wanted or self.shown:
            c.show()
        if wanted != self.shown:
            c.visible(wanted)
            self.shown = wanted

    def take(self, kind: str, value) -> None:
        if kind == "marks":
            if not self.shown and value:
                self.canvas.visible(True)        # on top of windows that came up since
                self.shown = True
            self.items = value
            self.born = {k: v for k, v in self.born.items() if any(d.id == k for d in value)}
        elif kind == "trail":
            self.trail.append((*value, time.perf_counter()))
        elif kind == "flash":
            self.ripple = ((value[0] + value[2]) / 2, (value[1] + value[3]) / 2, time.perf_counter())
        elif kind == "ghost":
            tx, ty, grect, gkind, glabel = value
            now = time.perf_counter()
            if self.ghost:
                sx, sy, _ = _ghost_pos(self.ghost, now)
            else:
                sx, sy = tx - 26 * self.unit, ty + 18 * self.unit
            dist = math.hypot(tx - sx, ty - sy)
            glide = min(0.28, max(0.11, dist / 2400.0))
            self.ghost = dict(sx=sx, sy=sy, tx=tx, ty=ty, rect=grect, kind=gkind, label=glabel, started=now, glide=glide, fade_at=0.0)
        elif kind == "glow":
            self.glow_hwnd = int(value or 0)
            if self.glow_hwnd:
                self.glow_started = time.perf_counter()
        elif kind == "ghost_done":
            self.glow_hwnd = 0
            if self.ghost and not self.ghost["fade_at"]:
                self.ghost["fade_at"] = time.perf_counter()


def _ghost_pos(g: dict, now: float) -> tuple[float, float, float]:
    """Return (x, y, seconds_since_arrival) with cubic ease-out glide interpolation."""
    elapsed = max(0.0, now - g["started"])
    glide = max(0.001, g["glide"])
    t = min(1.0, elapsed / glide)
    e = 1.0 - (1.0 - t) ** 3
    gx = g["sx"] + (g["tx"] - g["sx"]) * e
    gy = g["sy"] + (g["ty"] - g["sy"]) * e
    return gx, gy, elapsed - glide


def _bounds(points: list) -> Rect:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _overlay(conn) -> None:
    painter = _Painter()
    hide_from_capture(painter.canvas.hwnd)
    if painter.glow_canvas is not None:
        hide_from_capture(painter.glow_canvas.hwnd)
    conn.send(painter.canvas.hwnd)
    while True:
        try:
            # Fast ~45fps ONLY during brief 0.25s ghost glide/ripple; gentle 4fps (0.25s) glow keeps dwm.exe GPU near idle!
            wait_s = 0.022 if painter.moving else (0.25 if painter.glow_only else 0.35)
            dirty = painter.moving or painter.glow_only
            if conn.poll(wait_s):
                while conn.poll():
                    kind, value = conn.recv()
                    if kind == "quit":
                        return
                    painter.take(kind, value)
                    dirty = True
        except (EOFError, OSError):
            return
        painter.canvas.pump()
        if painter.glow_canvas is not None:
            painter.glow_canvas.pump()
        if dirty:
            painter.draw()


class Overlay:
    """Lazy-spawned screen overlay: uses 0 MB RAM until marks/flash are actually needed."""

    def __init__(self):
        self._conn = None
        self._proc = None
        self.hwnd = 0
        self._last: list = []
        self._lock = threading.Lock()        # words may be written while a task moves the pointer

    def _ensure(self) -> bool:
        with self._lock:
            if self._proc is not None and self._proc.is_alive():
                return True
            ctx = mp.get_context("spawn")
            self._conn, child = ctx.Pipe()
            self._proc = ctx.Process(target=_overlay, args=(child,), daemon=True)
            self._proc.start()
            child.close()
            desktop.OWN_PIDS.add(self._proc.pid)
            self.hwnd = 0
            return True

    def ready(self, timeout: float = 30) -> bool:
        if self._conn is None:
            return True                      # lazy mode: starts on first drawing
        if not self.hwnd and self._conn.poll(timeout):
            self.hwnd = self._conn.recv()
        return bool(self.hwnd)

    def _send(self, kind: str, value=None, spawn: bool = False) -> None:
        if self._proc is None:
            if not spawn:
                return
            self._ensure()
        try:
            with self._lock:
                if self._conn is not None:
                    self._conn.send((kind, value))
        except OSError:
            pass  # drawing is a courtesy; never let it break an action

    def marks(self, items: list[Drawing]) -> None:
        if items != self._last:
            self._last = items
            self._send("marks", items, spawn=bool(items))

    def trail(self, x: int, y: int) -> None:
        """Sightline has just moved the pointer there (only drawn if overlay is already active)."""
        self._send("trail", (x, y), spawn=False)

    def flash(self, rect: Rect) -> None:
        self._send("flash", rect, spawn=False)

    def ghost(self, rect: Rect, kind: str = "click", x: int | None = None, y: int | None = None, label: str = "Sightline") -> None:
        """Glide the click-through Mirage ghost cursor to a UIA target without stealing the real mouse."""
        cx = x if x is not None else (rect[0] + rect[2]) // 2
        cy = y if y is not None else (rect[1] + rect[3]) // 2
        self._send("ghost", (cx, cy, rect, kind, label), spawn=True)

    def glow(self, hwnd: int) -> None:
        """Show a pulsing cyan-to-violet border around the window Sightline is controlling (0 clears)."""
        self._send("glow", int(hwnd or 0), spawn=bool(hwnd))

    def ghost_done(self) -> None:
        """Smoothly fade out the persistent virtual ghost cursor and window glow when a task finishes."""
        self._send("ghost_done", None, spawn=False)

    def close(self) -> None:
        if self._proc is None:
            return
        self._send("quit")
        self._proc.join(1)
        if self._proc.is_alive():
            self._proc.terminate()
        self._proc = None
        self._conn = None
