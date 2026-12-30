"""Local foreground sampling and task-scoped visual checks."""
from __future__ import annotations

import threading
import time
from typing import NamedTuple

import numpy as np

from .eyes import changed_fraction
from .system import desktop

INTERVAL = 1 / 3
AFTER_INPUT = 0.100
RETRY_AFTER = 1.0


def sample(rgb):
    # Bound the comparison cost even on a 4K display. Copy so the thumbnail
    # never keeps a full desktop buffer alive.
    step = max(1, max(rgb.shape[:2]) // 240)
    return rgb[::step, ::step].astype(np.int16)


def different(before, now):
    """Keep small, localized changes such as a new target even on a large window."""
    if before.shape != now.shape:
        return True
    mask = np.abs(before - now).max(axis=2) > 24
    count = np.count_nonzero(mask)
    if count >= mask.size * 0.004:
        return True
    if count < 9:
        return False
    # Nine changed samples in any 8 by 8 tile. Include partial tiles at the edges.
    rows = np.add.reduceat(mask, np.arange(0, mask.shape[0], 8), axis=0)
    return bool((np.add.reduceat(rows, np.arange(0, mask.shape[1], 8), axis=1) >= 9).any())


class LocalFrame(NamedTuple):
    hwnd: int
    rect: tuple
    captured: float
    pixels: np.ndarray
    changed: float


class ForegroundStream:
    """One app-owned capture clock. Only the latest thumbnail survives each tick."""

    def __init__(self, screen, enabled):
        self.screen, self.enabled = screen, enabled
        self.stop = threading.Event()
        self.frame = None
        self.count = 0
        self.times = ()
        self.worker = threading.Thread(target=self._run, daemon=True, name="Sightline foreground")
        self.worker.start()

    def _capture(self, capture):
        hwnd = desktop.foreground()
        if not hwnd or desktop.pid_of(hwnd) in desktop.OWN_PIDS:
            self.frame = None
            return
        l, t, r, b = desktop.frame_rect(hwnd)
        x, y, w, h = desktop.virtual_screen()
        rect = max(x, l), max(y, t), min(x + w, r), min(y + h, b)
        if rect[0] >= rect[2] or rect[1] >= rect[3]:
            self.frame = None
            return
        started = time.perf_counter()
        rgb = np.asarray(capture.grab(rect))[:, :, 2::-1]
        small = sample(self.screen._blank(rgb, rect))
        if self.stop.is_set() or not self.enabled() or desktop.foreground() != hwnd:
            self.frame = None
            return
        prior = self.frame
        changed = started
        if prior and prior[:2] == (hwnd, rect) and not different(prior.pixels, small):
            changed = prior.changed
        self.frame = LocalFrame(hwnd, rect, started, small, changed)
        self.count += 1
        self.times = (*self.times[-9:], started)

    def _run(self):
        import mss
        while not self.stop.is_set():
            if not self.enabled():
                self.frame, self.times = None, ()
                self.stop.wait(INTERVAL)
                continue
            try:
                with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as capture:
                    due = time.perf_counter()
                    while not self.stop.wait(max(0, due - time.perf_counter())) and self.enabled():
                        self._capture(capture)
                        due += INTERVAL
                        now = time.perf_counter()
                        if due < now:
                            due += (int((now - due) / INTERVAL) + 1) * INTERVAL
            except (OSError, ValueError, mss.exception.ScreenShotError):
                self.frame, self.times = None, ()
                self.stop.wait(INTERVAL)

    def fps(self):
        times = self.times
        if len(times) < 2 or time.perf_counter() - times[-1] > 2 * INTERVAL:
            return 0
        return (len(times) - 1) / (times[-1] - times[0])

    def close(self):
        self.stop.set()
        self.worker.join(timeout=0.3)
        self.frame, self.times = None, ()


class LiveVision:
    def __init__(self):
        self.next_send = 0.0
        self.previous = self.window = None
        self.observer = None
        self.last_input = None
        self.last_command = ""
        self.input_number = 0
        self.pending_input = False
        self.observed = 0.0
        self.same = False

    def acted(self, when, command):
        """Track delivery separately from model calls, checks and waiting."""
        self.last_input = when
        self.last_command = command
        self.input_number += 1
        self.pending_input = True

    def defer_repeat(self, command):
        """An old observation cannot authorize a retry just because decoding took time."""
        if (self.last_input is None or not self.same or self.last_command != command
                or self.observed >= self.last_input + RETRY_AFTER):
            return False
        self.next_send = max(self.next_send, self.last_input + RETRY_AFTER)
        return True

    def timing(self):
        if self.last_input is None or self.observed < self.last_input:
            return ""
        age = self.observed - self.last_input
        return f"observed {age:.2f}s after input {self.input_number}" + (
            ", no visible change since the preceding image" if self.same else "")

    def observe(self, screen, window, view):
        """Keep sampling the same region across model calls and local actions."""
        p = self.observer
        if (p and p.window.hwnd == window.hwnd and p.window.rect == window.rect
                and p.rect == view.rect and p.worker.is_alive()):
            p.original = sample(view.image)
            p.latest = None
            p.since = time.perf_counter()
        else:
            self.close()
            self.observer = PendingFrame(screen, window, view)
        return self.observer

    def close(self):
        if self.observer:
            self.observer.close()
            self.observer = None

    def pace(self, sleep):
        due = self.next_send
        if self.pending_input:
            due = max(due, self.last_input + AFTER_INPUT)
        delay = due - time.perf_counter()
        if delay > 0:
            sleep(delay)

    def sent(self):
        self.next_send = time.perf_counter() + INTERVAL

    def again(self):
        """The last request was given up, so the next one may go out at once, with the same picture."""
        self.next_send, self.window = 0.0, None

    def changed(self, window, rgb, force=False):
        self.observed = time.perf_counter()
        small = sample(rgb)
        self.same = self.window == window and not different(self.previous, small)
        if self.same and not (force or self.pending_input):
            return False
        self.pending_input = False
        self.previous, self.window = small, window
        return True

    def wait_for_change(self, hands, seconds):
        """Watch locally until the observed window changes or a short poll expires."""
        frame = self.observer
        if not frame:
            hands.sleep(min(seconds, INTERVAL))
            return
        end = time.perf_counter() + seconds
        while (left := end - time.perf_counter()) > 0:
            hands.check()
            if getattr(hands, "meddled", False) or not frame.in_view():
                return
            rgb, rect = frame.screen.crop(frame.rect, fresh=True)
            if rect != frame.rect or different(frame.original, sample(rgb)):
                return
            hands.sleep(min(INTERVAL, max(0, end - time.perf_counter())))


class PendingFrame:
    """Keep only the most recent local sample of the requested region."""

    def __init__(self, screen, window, view):
        self.screen, self.window, self.rect = screen, window, view.rect
        self.original = sample(view.image)
        self.latest = None
        self.stream = getattr(screen, "foreground_stream", None)
        self.since = time.perf_counter()
        self.stop = threading.Event()
        if self.stream:
            self.worker = self.stream.worker
            return
        self.worker = threading.Thread(target=self._observe, daemon=True, name="Sightline vision")
        self.worker.start()

    def _observe(self):
        # MSS capture handles belong to their creating thread. Never share the
        # runner's DXGI camera or overwrite its screenshot/cursor metadata.
        import mss
        try:
            with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as capture:
                due = time.perf_counter() + INTERVAL
                while not self.stop.wait(max(0, due - time.perf_counter())):
                    if self.in_view():
                        rgb = np.asarray(capture.grab(self.rect))[:, :, 2::-1]
                        self.latest = sample(self.screen._blank(rgb, self.rect))
                        del rgb
                    else:
                        self.latest = None
                    # Fixed deadlines avoid accumulating capture time as drift.
                    due += INTERVAL
                    now = time.perf_counter()
                    if due < now:
                        due += (int((now - due) / INTERVAL) + 1) * INTERVAL
        except (OSError, mss.exception.ScreenShotError):
            # The synchronous pre-action check still runs.
            return

    def close(self):
        if self.stop.is_set():
            return
        self.stop.set()
        if not self.stream:
            self.worker.join(timeout=0.25)

    @staticmethod
    def _effective_foreground() -> int:
        front = desktop.foreground()
        if front and desktop.pid_of(front) in desktop.OWN_PIDS:
            return next((x.hwnd for x in desktop.windows()), 0)
        return front

    def in_view(self):
        hwnd = self.window.hwnd
        return self._effective_foreground() == hwnd and desktop.frame_rect(hwnd) == self.window.rect

    def wait_window(self, sleep, still=0.6, most=5.0):
        """An app that starts shows a splash, a login and then its own window. Let that finish before the next look."""
        end = time.perf_counter() + most
        seen, since = None, time.perf_counter()
        while time.perf_counter() < end:
            hwnd = desktop.foreground()
            now = hwnd, desktop.frame_rect(hwnd) if hwnd else None
            if now != seen:
                seen, since = now, time.perf_counter()
            elif hwnd and time.perf_counter() - since >= still:
                return
            sleep(0.05)

    def _part(self, pixels, box):
        """The part of a thumbnail that shows this box of the screen, with a little around it."""
        l, t, r, b = self.rect
        h, w = pixels.shape[:2]
        sx, sy = w / max(r - l, 1), h / max(b - t, 1)
        x1, y1 = max(int((box[0] - l) * sx) - 1, 0), max(int((box[1] - t) * sy) - 1, 0)
        x2, y2 = min(int((box[2] - l) * sx) + 2, w), min(int((box[3] - t) * sy) + 2, h)
        return pixels[y1:y2, x1:x2]

    def stale(self, verb, spots=None):
        """Why the reply may no longer fit the screen: "window", "content", or "" when it still does.

        `spots` are the places the action is about. Only those are compared, because a shop page or a game menu
        never stands still as a whole. None compares the whole window."""
        if verb in ("open", "focus"):            # they name an app or a window, whatever is in front
            return ""
        if not self.in_view():
            return "window"
        # A moving scene can still be described from the observed frame.
        if verb in ("say", "show", "answer", "close", "minimize", "maximize", "scroll", "undo") or spots is not None and not spots:
            return ""
        hwnd = self.window.hwnd
        rgb, rect = self.screen.crop(self.rect, fresh=True)
        if rect != self.rect or self._effective_foreground() != hwnd:
            return "window"
        now = sample(rgb)
        if spots:
            for box in spots:
                then, there = self._part(self.original, box), self._part(now, box)
                if then.size and changed_fraction(then, there) >= 0.1:
                    return "content"
            return ""
        latest = self.latest
        if self.stream:
            frame = self.stream.frame
            if frame and frame[:2] == (hwnd, self.rect) and frame.captured > self.since:
                latest = frame.pixels
        delta = changed_fraction(self.original, now)
        if delta < 0.004:
            return ""
        # Small changes (e.g. a button appearing) must persist across samples.
        if delta < 0.01:
            return "content" if (latest is not None and changed_fraction(self.original, latest) >= 0.004
                                 and changed_fraction(latest, now) < 0.004) else ""
        # A settled page replacement warrants a replan. Continuously moving
        # scenes are handled by the runner's local tracking commands.
        moving = (latest is not None and changed_fraction(self.original, latest) >= 0.01
                  and changed_fraction(latest, now) >= 0.01)
        return "" if moving and verb in ("catch", "aim", "follow", "rhythm", "steer", "play") else "content"
