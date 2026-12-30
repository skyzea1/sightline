"""Read a simultaneous tile flash from visible pixels. Keep coordinates only."""
import time

import numpy as np

from .result import Miss, Result
from .system import desktop

TITLE = "Human Benchmark - Visual Memory Test"


def level(scene):
    names = [c.name.strip() for c in scene.controls if c.role == "text"]
    for label, value in zip(names, names[1:]):
        if label == "Level" and value.isdecimal() and "Lives" in names:
            return int(value)
    return 0


def flash(rgb, expected):
    """Find equal white squares on the blue play field, excluding text and ads."""
    import cv2
    mask = cv2.inRange(rgb, (230, 230, 230), (255, 255, 255))
    boxes = cv2.connectedComponentsWithStats(mask)[2][1:]
    tiles = []
    for x, y, w, h, area in boxes.tolist():
        if w < 20 or abs(w-h) > 0.08*w or area < 0.85*w*h:
            continue
        if x < 3 or x+w+2 >= rgb.shape[1]:
            continue
        edges = rgb[y+h//2, [x-3, x+w+2]].astype(int)
        if np.all(edges[:, 2] - edges[:, 0] > 95):
            tiles.append((x+w//2, y+h//2, w))
    for _, _, width in sorted(tiles, key=lambda p: -p[2]):
        group = [(x, y) for x, y, w in tiles if abs(w-width) <= 2]
        if len(group) == expected:
            return tuple(sorted(group))
    return ()


def hidden(rgb, points):
    # Require the dark blue face of each tile, not the lighter board behind it.
    return all(15 <= r <= 55 and 95 <= g <= 125 and 165 <= b <= 210
               for x, y in points for r, g, b in [rgb[y, x]])


def play(runner, rounds):
    runner._ready()
    window = runner.seen.window
    region = runner._page(runner.seen)
    hands = runner.hands

    def check():
        hands.check()
        if (hands.meddled or desktop.foreground() != window.hwnd
                or not desktop.title(window.hwnd).startswith(TITLE)
                or desktop.frame_rect(window.hwnd) != window.rect):
            raise Miss("Visual Memory lost focus or moved. I stopped before clicking again.")

    def read_level():
        check()
        return level(runner.eyes.scene())

    current = read_level()
    if not current:
        raise Miss("I couldn't verify the Visual Memory level.")
    for _ in range(rounds):
        end = time.monotonic() + 5
        previous = points = ()
        while time.monotonic() < end:
            check()
            rgb, rect = runner.eyes.screen.crop(region, fresh=True)
            if not points:
                seen = flash(rgb, current + 2)
                if seen and seen == previous:
                    points, board = seen, rect
                previous = seen
            elif rect == board and hidden(rgb, points):
                break
            hands.sleep(0.065)
        else:
            raise Miss(f"Reached level {current}. I missed the flash or couldn't verify the hidden tiles, so I stopped without guessing.")
        hands.sleep(0.12)
        for x, y in points:
            check()
            rgb, rect = runner.eyes.screen.crop(region, fresh=True)
            if rect != board or not hidden(rgb, [(x, y)]):
                raise Miss(f"The board changed on level {current}. I stopped before clicking.")
            check()
            hands.click(x + rect[0], y + rect[1])
        end = time.monotonic() + 2
        while read_level() != current + 1:
            if time.monotonic() >= end:
                raise Miss(f"Reached level {current}. I couldn't verify the next level, so I stopped.")
            hands.sleep(0.08)
        current += 1
    return Result("ok", f"Reached Visual Memory level {current}.", proves=True)
