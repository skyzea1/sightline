"""Run python -m bench.vision_latency to time image preparation on synthetic frames.

No desktop capture, network traffic or input. The clock stops when a request
can start. Finish any background work before timing the next trial.
"""
from concurrent.futures import ThreadPoolExecutor
from statistics import median
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

from sightline.agent import Agent
from sightline.eyes import Screen, shrink
from sightline.live import LiveVision
from sightline.system import desktop


def frame(offset):
    image = Image.new("RGB", (1920, 1080), "#f4f6fa")
    draw = ImageDraw.Draw(image)
    for y in range(32, 1050, 40):
        for x in range(32, 1900, 320):
            draw.text((x, y), f"Item {x + y}    Pending review", fill="#253650", font_size=18)
    draw.rectangle((offset, 480, offset + 239, 539), fill="#195fea")
    return np.asarray(image)


def run(trials=30):
    rect = (0, 0, 1920, 1080)
    scene = SimpleNamespace(window=SimpleNamespace(hwnd=1, title="Table", rect=rect))
    frames = [frame(96), frame(480)]
    screen = Screen.__new__(Screen)
    screen.crop = lambda rect, fresh: (pixels, rect)
    agent = Agent.__new__(Agent)
    agent.model = SimpleNamespace(vision=True, scale="px", swap=False)
    agent.eyes = SimpleNamespace(screen=screen)
    agent.runner = SimpleNamespace(task="inspect")
    agent.out = SimpleNamespace(history=[], actions=0)
    agent._find_spot = lambda scene: False
    agent.shots = []
    feed = LiveVision()
    feed.changed((1, rect, None), frames[0])
    timings = {name: [] for name in ("inline history", "background history", "encode then compare", "compare first")}

    with patch.object(desktop, "cursor", lambda: (0, 0)), ThreadPoolExecutor(1) as agent._photos:
        for i in range(trials + 2):
            pixels = frames[i % 2]
            agent.live = None
            start = perf_counter()
            data = agent._image(scene, True)
            expected = shrink(data)
            timings["inline history"].append(perf_counter() - start)

            start = perf_counter()
            current = agent._image(scene, True)
            agent._keep(current, scene)
            timings["background history"].append(perf_counter() - start)
            assert data == current and agent._earlier(1)[0][1] == expected

            pixels = frames[0]
            start = perf_counter()
            screen.jpeg(rect, 1600)
            changed = feed.changed((1, rect, None), screen.shown)
            timings["encode then compare"].append(perf_counter() - start)

            agent.live = feed
            start = perf_counter()
            duplicate = agent._image(scene, True)
            timings["compare first"].append(perf_counter() - start)
            assert not changed and not duplicate and agent.runner.view is None

    print(f"Median local preparation in ms, {trials} trials after two warmups")
    for name, times in timings.items():
        print(f"{name:22} {median(times[2:]) * 1000:6.2f}")


if __name__ == "__main__":
    run()
