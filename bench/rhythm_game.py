"""Can Sightline play a rhythm game that it has never seen? No AI involved.

A small game runs in a process of its own with a random map. It scores the real mouse and keys itself, and Sightline gets only the screen.
Don't touch the mouse while it runs. Press Esc to stop.

    python bench/rhythm_game.py                 rings with keys, rings with the mouse button, lanes
    python bench/rhythm_game.py rings 3 hard    one game: rings, mouse or lanes; the seed; easy, normal or hard
    python bench/rhythm_game.py model           your AI model gets the task in words, and has to start the song and the right skill
"""
from __future__ import annotations

import ctypes
import json
import random
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bench"))
from sightline import win32  # noqa: E402

W, H, TITLE = 1024, 768, "Sightline rhythm test"
LEVELS = {"easy": (1.3, 0.62, 52, 330), "normal": (0.9, 0.42, 44, 460), "hard": (0.6, 0.28, 38, 640)}      # ring time, beat, radius, speed of the lanes
KEYS = {"rings": "zx", "mouse": "", "lanes": "dfjk"}


def make_rings(seed: int, level: str) -> list[dict]:
    rnd, (_, beat, radius, _) = random.Random(seed), LEVELS[level]
    t, x, y, notes = 3.0, W / 2, H / 2, []
    while t < 24:
        far = rnd.uniform(0, 5.5) * radius if rnd.random() > 0.15 else radius * 0.1       # now and then a heap
        for _ in range(50):
            a = rnd.uniform(0, 2 * np.pi)
            nx, ny = x + far * np.cos(a), y + far * np.sin(a)
            if 2 * radius < nx < W - 2 * radius and 2 * radius < ny < H - 2 * radius:
                x, y = nx, ny
                break
        note = {"t": t, "x": x, "y": y, "end": t}
        if rnd.random() < 0.3:
            for _ in range(50):
                a, long = rnd.uniform(0, 2 * np.pi), rnd.uniform(2.5, 5) * radius
                ex, ey = x + long * np.cos(a), y + long * np.sin(a)
                if 2 * radius < ex < W - 2 * radius and 2 * radius < ey < H - 2 * radius:
                    note |= {"ex": ex, "ey": ey, "end": t + beat * 2}
                    x, y = ex, ey
                    break
        notes.append(note)
        t = note["end"] + beat * rnd.choice((1, 1, 1, 2))
    notes.append({"t": t + 1, "end": t + 4, "x": W / 2, "y": H / 2, "spin": True})
    return notes


def make_lanes(seed: int, level: str) -> list[dict]:
    rnd, beat = random.Random(seed), LEVELS[level][1] / 1.6
    t, notes, free = 3.0, [], [0.0] * 4
    while t < 24:
        for lane in rnd.sample(range(4), rnd.choice((1, 1, 1, 2))):
            if free[lane] < t:
                end = t + beat * rnd.choice((2, 3)) if rnd.random() < 0.12 else t
                notes.append({"t": t, "end": end, "lane": lane})
                free[lane] = end + beat * 0.9
        t += beat
    return notes


def game(kind: str, seed: int, level: str, out: str, wait: bool = False) -> None:
    import cv2
    ring_time, _, radius, speed = LEVELS[level]
    names, notes = KEYS[kind], make_lanes(seed, level) if kind == "lanes" else make_rings(seed, level)
    codes = [ord(k.upper()) for k in names] or [1]
    cv2.namedWindow(TITLE, cv2.WINDOW_AUTOSIZE | cv2.WINDOW_GUI_NORMAL)
    cv2.moveWindow(TITLE, 80, 20)
    rnd = np.random.default_rng(seed)
    ground = cv2.GaussianBlur(rnd.integers(0, 90, (H, W, 3), dtype=np.uint8), (0, 0), 9)        # scenery
    for _ in range(12):
        a, b = rnd.integers(0, W, 2), rnd.integers(0, H, 2)
        cv2.line(ground, (int(a[0]), int(b[0])), (int(a[1]), int(b[1])), tuple(int(v) for v in rnd.integers(20, 80, 3)), 3)
    cv2.imshow(TITLE, ground)
    cv2.waitKey(100)
    hwnd = win32.user32.FindWindowW(None, TITLE)
    end = time.perf_counter() + 60
    while wait and cv2.waitKey(5) != 32:
        if time.perf_counter() > end:
            return
    start, presses, track, running = time.perf_counter(), [], [], [True]
    score = {"presses": presses}

    def watch() -> None:
        """The keys and the mouse as Windows has them, a thousand times a second."""
        was = [False] * len(codes)
        while running[0]:
            now = time.perf_counter() - start
            left, top = cv2.getWindowImageRect(TITLE)[:2]
            x, y = win32.cursor()
            down = [bool(win32.user32.GetAsyncKeyState(c) & 0x8000) for c in codes] if win32.foreground() == hwnd else [False] * len(codes)
            for k, (a, b) in enumerate(zip(was, down)):
                if a != b:
                    presses.append((now, k, b, x - left, y - top))
            was = down
            track.append((now, x - left, y - top, any(down)))
            time.sleep(0.001)
    ctypes.windll.winmm.timeBeginPeriod(1)
    threading.Thread(target=watch, daemon=True).start()
    end, shift = max(n["end"] for n in notes) + 1.0, 3
    line = H - 110

    def circle(img, x, y, r, colour, thick):
        cv2.circle(img, (int(x * 8), int(y * 8)), int(r * 8), colour, thick, cv2.LINE_AA, shift)

    while (now := time.perf_counter() - start) < end:
        img = ground.copy()
        if kind == "lanes":
            left, wide = W // 2 - 160, 80
            img[:, left:left + 4 * wide] = 18
            cv2.rectangle(img, (left, line - 12), (left + 4 * wide, line + 12), (120, 120, 120), 2)
            for n in notes:
                y = line - (n["t"] - now) * speed
                top = line - (n["end"] - now) * speed
                hit = n.get("hit")
                if hit and (n["end"] == n["t"] or now > n["end"]) or y < -20 or top > H:
                    continue
                y = min(y, line) if hit else y
                x = left + n["lane"] * wide
                cv2.rectangle(img, (x + 4, int(top) - 11), (x + wide - 4, int(y) + 11), (235, 190, 90) if n["lane"] in (0, 3) else (240, 240, 240), -1)
        else:
            for n in reversed(notes):
                if not n["t"] - ring_time < now < n["end"] + 0.05 or n.get("hit") and n["end"] == n["t"]:
                    continue
                x, y = n["x"], n["y"]
                if n.get("spin"):
                    if now > n["t"]:
                        circle(img, x, y, 300 * (n["end"] - now) / (n["end"] - n["t"]) + 20, (250, 250, 250), 3)
                    continue
                if "ex" in n:
                    a, b = (int(x), int(y)), (int(n["ex"]), int(n["ey"]))
                    cv2.line(img, a, b, (230, 230, 230), radius * 2, cv2.LINE_AA)
                    cv2.line(img, a, b, (70, 50, 40), radius * 2 - 8, cv2.LINE_AA)
                if now < n["t"] or "ex" not in n:
                    circle(img, x, y, radius, (200, 110, 60), -1)
                    circle(img, x, y, radius - 2, (255, 255, 255), 4)
                    cv2.putText(img, str(notes.index(n) % 9 + 1), (int(x) - 9, int(y) + 10), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2, cv2.LINE_AA)
                if now < n["t"]:
                    circle(img, x, y, radius * (1 + 3 * (n["t"] - now) / ring_time), (120, 230, 255), 3)
                elif "ex" in n:
                    part = min((now - n["t"]) / (n["end"] - n["t"]), 1)
                    circle(img, x + (n["ex"] - x) * part, y + (n["ey"] - y) * part, radius * 0.8, (90, 200, 250), -1)
        for t, k, down, x, y in list(presses):       # a note that was hit goes away, as in the real games
            if not down:
                continue
            for n in notes:
                if not n.get("hit") and not n.get("spin") and abs(t - n["t"]) < 0.12 and (n["lane"] == k if kind == "lanes" else np.hypot(x - n["x"], y - n["y"]) < radius):
                    if (t, k) not in {(m.get("hit"), m.get("key")) for m in notes}:
                        n["hit"], n["key"] = t, k
                    break
        cv2.imshow(TITLE, img)
        if cv2.waitKey(1) == 27:
            break
    running[0] = False
    path = np.array(track)
    singles = [n for n in notes if not n.get("spin")]
    off = [(n["hit"] - n["t"]) * 1000 for n in singles if n.get("hit")]
    score = {"notes": len(singles), "hit": len(off), "missed at": [round(n["t"], 2) for n in singles if not n.get("hit")], "early or late, ms": round(float(np.mean(off)), 1) if off else None,
             "spread, ms": round(float(np.std(off)), 1) if off else None, "worst, ms": round(float(max(off, key=abs)), 1) if off else None,
             "presses for nothing": sum(1 for p in presses if p[2]) - len(off)}
    longs = [n for n in singles if n["end"] > n["t"]]
    if kind == "lanes":
        let = [min((abs(p[0] - n["end"]) for p in presses if not p[2] and p[1] == n["lane"] and p[0] > n["hit"]), default=9) for n in longs if n.get("hit")]
        score["long notes let go within 0.1 s"] = f"{sum(v < 0.1 for v in let)}/{len(longs)}"
    else:
        good = []
        for n in longs:
            p = path[(path[:, 0] > n["t"] + 0.03) & (path[:, 0] < n["end"] - 0.03)]
            part = (p[:, 0] - n["t"]) / (n["end"] - n["t"])
            far = np.hypot(p[:, 1] - n["x"] - (n["ex"] - n["x"]) * part, p[:, 2] - n["y"] - (n["ey"] - n["y"]) * part)
            good.append(float(np.mean((far < 2.4 * radius) & (p[:, 3] > 0))) if len(p) else 0)
        score["sliders followed"] = f"{sum(v > 0.9 for v in good)}/{len(longs)}"
        s = next(n for n in notes if n.get("spin"))
        p = path[(path[:, 0] > s["t"]) & (path[:, 0] < s["end"]) & (path[:, 3] > 0)]
        turn = np.unwrap(np.arctan2(p[:, 2] - s["y"], p[:, 1] - s["x"])) if len(p) else np.zeros(1)
        score["spinner turns"] = round(abs(float(turn[-1] - turn[0])) / 2 / np.pi, 1)
    Path(out).write_text(json.dumps(score))
    end = time.perf_counter() + 60
    while wait and time.perf_counter() < end:        # as in a real game, the results stay on the screen
        img = ground // 2
        cv2.putText(img, f"Results: {len(off)} of {len(singles)} notes", (180, H // 2), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (255, 255, 255), 3, cv2.LINE_AA)
        cv2.imshow(TITLE, img)
        cv2.waitKey(30)
    cv2.destroyAllWindows()


def play(kind: str, seed: int, level: str, task: str = "") -> None:
    from accuracy import Eyes, Hands, Interrupted, Runner, Stopped, only, parse, wait_for_idle
    eyes, hands = Eyes(), Hands()
    runner = Runner(eyes, hands, confirm=lambda t: False)
    wait_for_idle()
    out = Path(tempfile.mkdtemp(prefix="sightline-rhythm-")) / "score.json"
    job = subprocess.Popen([sys.executable, __file__, "--game", kind, str(seed), level, str(out), *(["--wait"] if task else [])])
    try:
        end = time.perf_counter() + 15
        while not (win := next((w for w in win32.windows() if w.title == TITLE), None)):
            if time.perf_counter() > end:
                raise SystemExit("the game did not open")
            time.sleep(0.05)
        if not win32.activate(win.hwnd):
            raise SystemExit("NOT RUN: the game could not come to the front")
        if task:
            from sightline import agent, models
            models.load_env()
            model = models.Model("")
            only(hands, TITLE)
            print("model:", model.provider, model.name)
            o = agent.Agent(model, eyes, hands, confirm=lambda t: False, ask=lambda q: "I don't know", show=lambda s: print("   ", ascii(s)[:170])).run(task)
            print(f"{o.status}: {ascii(o.answer)[:200]} | {o.seconds:.1f} s, {o.calls} calls")
            print("   ", out.read_text() if out.exists() else "no score")
            return
        hands.arm()
        runner.look()
        line = "rhythm lanes d f j k" if kind == "lanes" else "rhythm rings z x" if kind == "rings" else "rhythm rings"
        try:
            print(f"{kind} {level} {seed}: {runner.run(parse(line)).note}")
        except (Stopped, Interrupted) as e:
            print("NOT VALID: stopped", e)
        job.wait(40)
        print("   ", out.read_text() if out.exists() else "no score")
    finally:
        hands.disarm()
        if job.poll() is None:
            job.kill()


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--game"]:
        game(args[1], int(args[2]), args[3], args[4], "--wait" in args)
    elif args[:1] == ["model"]:
        if args[1:] != ["lanes"]:
            play("rings", 5, "normal", "This window is a rhythm game like osu!, with the keys z and x. Space starts the song. Start it and play the whole song")
        if args[1:] != ["rings"]:
            play("lanes", 5, "normal", "This window is a game like osu!mania, with the keys d, f, j and k. Space starts the song. Start it and play the whole song")
    elif args:
        play(args[0], int(args[1]) if len(args) > 1 else 1, args[2] if len(args) > 2 else "normal")
    else:
        for which in ("rings", "mouse", "lanes"):
            play(which, 1, "normal")
