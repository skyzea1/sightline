"""Sightline's own game player on QuickGameBench, from a copy of its server on this PC, so that nothing reaches the site or its public records.

    git clone https://github.com/gstar-2026-team-project/QuickGameBench && cd QuickGameBench && uv sync && uv run python -m framework.server --port 8123
    python bench/quick_games.py learn balloon-guard circles --rounds 8      it watches, writes its program and gets better
    python bench/quick_games.py test balloon-guard --rounds 3               with what it knows, on games it has not seen; prints the true results

Sightline gets what a person gets: the words and the pictures of the game. It never sees the code of a game, its scripted solutions, or its result:
those are printed here for us only.
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sightline.gamer import Book, Gamer, play
from sightline.program import Program
from sightline.sharp import Sharp

NAMES = {"space": " ", "enter": "Enter", "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight"}


class Local:
    """A game on the local server, with the same interface as a game in a window. `lag`: seconds until a picture is seen, as on a real screen."""

    def __init__(self, game: str, server: str = "127.0.0.1:8123", lag: float = 0.03, seed: int | None = None):
        self.game, self.server, self.lag, self.seed = game, server, lag, seed
        self.ws, self.results = None, []
        self.screen = int(os.environ.get("ZERO_SCREEN", 0))      # how many pixels wide a browser would draw it: it is a little blurred then, and has a thin frame
        self.drawn: tuple = (-1, None)
        self.sharp = Sharp((768, 768), Book(game).sharp)
        if self.screen:
            self.sharp.ready(self.screen + 2, self.screen + 2)

    def begin(self) -> str:
        from websockets.sync.client import connect
        self.close()
        self.ws = connect(f"ws://{self.server}/ws/{self.game}", max_size=None)
        self.ws.send(json.dumps({"type": "hello", "solver": {"name": "sightline"}, "environment": {"game": self.game, **({} if self.seed is None else {"seed": self.seed})}}))
        self.info = json.loads(self.ws.recv())
        self.frames, self.count, self.done, self.ended = [], 0, False, threading.Event()
        self.taken, self.late = -1, 0
        self.new = threading.Condition()
        threading.Thread(target=self._read, args=(self.ws,), daemon=True).start()
        with self.new:
            self.new.wait_for(lambda: self.frames, 10)
        return self.info["brief"]

    def _read(self, ws) -> None:
        head = struct.Struct("<IBBH")
        try:
            for m in ws:
                if isinstance(m, str):
                    if (said := json.loads(m)).get("type") == "end":
                        self.late = said.get("late_frames", 0)
                        break
                    continue
                img = np.frombuffer(m, np.uint8, offset=head.size).reshape(self.info["height"], self.info["width"], 3)
                with self.new:
                    self.frames = [*self.frames[-3:], (time.perf_counter(), self.count, img)]
                    self.count += 1
                    self.done = bool(head.unpack_from(m)[1])
                    self.new.notify_all()
        except Exception:
            pass
        self.done = True
        self.ended.set()

    def picture(self):
        now = time.perf_counter()
        seen = [f for f in self.frames if now - f[0] >= self.lag] or self.frames[:1]
        t, n, img = seen[-1]
        new, self.taken = n != self.taken, n
        return self._as_drawn(n, img), t, new

    def _as_drawn(self, n: int, img):
        """The picture as it comes from a real screen."""
        if not self.screen:
            return img
        if self.drawn[0] != n:
            import cv2
            high, wide = img.shape[:2]
            big = cv2.resize(img, (self.screen, round(high * self.screen / wide)), interpolation=cv2.INTER_LINEAR)
            big = cv2.copyMakeBorder(big, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=(150, 150, 150))
            self.drawn = n, self.sharp.draw(big)
        return self.drawn[1]

    def over(self) -> bool:
        return self.done

    def _send(self, **action) -> None:
        if not self.done:
            try:
                self.ws.send(json.dumps(action))
            except Exception:
                self.done = True

    def down(self, key): self._send(keys_down=[NAMES.get(key, key)])
    def up(self, key): self._send(keys_up=[NAMES.get(key, key)])
    def move(self, x, y): self._send(mouse=[int(x), int(y)])
    def press(self, down): self._send(**{"mouse_down" if down else "mouse_up": ["left"]})
    def sleep(self, seconds): time.sleep(seconds)
    def clock(self): return time.perf_counter()

    def close(self) -> None:
        if self.ws:
            self.ended.wait(1.0)
            self.ws.close()
            self.ws = None

    def result(self) -> float | None:
        """What the game itself says it was worth, 0 to 1. For us, never for the player."""
        self.ended.wait(3)
        for _ in range(20):
            try:
                with urllib.request.urlopen(f"http://{self.server}/api/performance/{self.info['recording']}", timeout=3) as r:
                    return json.load(r)["performance"]
            except OSError:
                time.sleep(0.1)
        return None


def asker(spec: str = "", effort: str = ""):
    from sightline.models import Model, load_env
    load_env()
    model, spent = Model(spec, effort), {"calls": 0, "in": 0, "out": 0}

    def ask(system, text, images, think):
        *earlier, (words, last) = images
        reply = "".join(model.stream(system, text + (f"\n\nThe last picture is: {words}" if words else ""), last, max_tokens=9000 if think else 400, earlier=earlier, deep=think, think=think))
        spent["calls"] += 1
        spent["in"] += model.timing.tokens_in or 0
        spent["out"] += model.timing.tokens_out or 0
        return reply
    ask.spent = spent
    return ask


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=("learn", "test"))
    p.add_argument("games", nargs="+")
    p.add_argument("--rounds", type=int, default=6)
    p.add_argument("--model", default="")
    p.add_argument("--effort", default="")
    p.add_argument("--skills", type=Path, default=Path(__file__).resolve().parents[1] / "skills")
    p.add_argument("--server", default="127.0.0.1:8123")
    p.add_argument("--lag", type=float, default=0.03)
    p.add_argument("--screen", type=int, default=0, help="show the pictures as a browser does that draws the game this many pixels wide, such as 852")
    a = p.parse_args()
    if a.screen:
        os.environ["ZERO_SCREEN"] = str(a.screen)

    def one(game: str) -> None:
        place, book = Local(game, a.server, a.lag), Book(game.replace("-", " "), a.skills)
        say = lambda w: print(f"[{game}] {w}", flush=True)
        try:
            if a.what == "learn":
                ask = asker(a.model, a.effort)
                Gamer(book, place, ask, lambda w: say(w + (f"  (true result {place.result()}, {place.late} late pictures)" if w.startswith("Round") else ""))).learn(a.rounds)
                say(f"DONE {ask.spent}")
            else:
                got = []
                for _ in range(a.rounds):
                    place.begin()
                    played = play(Program(book.source), place, film=False)
                    got.append(place.result())
                    if played.problem:
                        say(played.problem)
                say(f"TRUE RESULTS {got}")
        except Exception as e:
            say(f"FAILED {type(e).__name__}: {str(e)[:400]}")
        finally:
            place.close()
    threads = [threading.Thread(target=one, args=(g,)) for g in a.games]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
