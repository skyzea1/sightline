"""Small games that exist only in memory, to see whether Sightline learns: no window, no mouse, and a clock that runs as fast as the PC can.

    python bench/pretend_games.py catch 8        lets the chosen AI model learn one of them (this uses the API key and costs a few cents)
"""
from __future__ import annotations

import random
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

W, H, FPS = 960, 540, 60


class Pretend:
    """A game at 60 pictures a second. The player's input takes effect in the next one."""
    name = ""

    def __init__(self, seed: int = 1):
        self.t, self.keys, self.random, self.state = 0.0, set(), random.Random(seed), "menu"
        self.points = self.pointer = None
        self.best, self.starts, self.drawn = 0, 0, -1.0

    # what learn.py expects of a game
    def clock(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        for _ in range(max(round(seconds * FPS), 1)):
            self.tick()

    def picture(self):
        self.tick()
        return self.draw(), self.t, True

    def down(self, key: str) -> None:
        self.keys.add(key)
        if self.state != "play" and key == "space":
            self.begin()
        elif self.state == "play":
            self.pressed(key)

    def up(self, key: str) -> None:
        self.keys.discard(key)

    def move(self, x, y) -> None:
        pass

    def click(self, x: float, y: float) -> None:
        if self.state == "play":
            self.clicked(x * W / 1000, y * H / 1000)

    def begin(self) -> None:
        self.state, self.points, self.starts, self.since = "play", 0, self.starts + 1, self.t
        self.setup()

    def tick(self) -> None:
        self.t += 1 / FPS
        if self.state == "play":
            self.go()

    def end(self) -> None:
        self.state, self.best = "over", max(self.best, self.points)

    def words(self, img, text, x, y, size=0.8, colour=(60, 60, 60)) -> None:
        cv2.putText(img, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, size, colour, 2, cv2.LINE_AA)

    def draw(self) -> np.ndarray:
        img = np.full((H, W, 3), self.back, np.uint8)
        self.paint(img)
        if self.state == "menu":
            self.words(img, self.name, 300, 200, 1.4)
            for n, line in enumerate(self.help):
                self.words(img, line, 200, 260 + 34 * n)
        else:
            self.words(img, f"SCORE {self.points}", 20, 40)
            if self.state == "over":
                self.words(img, "GAME OVER", 340, 220, 1.6)
                self.words(img, f"Score: {self.points}    Best: {self.best}", 320, 270)
                self.words(img, "Press SPACE to play again", 300, 310)
        return img

    def pressed(self, key): pass
    def clicked(self, x, y): pass


class Jump(Pretend):
    """Jump over what comes. It gets faster, so a fixed distance soon is too late."""
    name, back = "CUBE RUN", (245, 245, 245)
    help = ["Jump over the red blocks.", "SPACE or UP jumps. It gets faster and faster.", "Press SPACE to start"]

    def setup(self):
        self.y = self.v = 0.0
        self.speed, self.blocks, self.gap = 420.0, [W + 300.0], 0.0

    def pressed(self, key):
        if key in ("space", "up") and self.y == 0:
            self.v = 900.0

    def go(self):
        self.speed += 14 / FPS
        self.v -= 2900 / FPS
        self.y = max(self.y + self.v / FPS, 0)
        if self.y == 0:
            self.v = 0
        self.blocks = [x - self.speed / FPS for x in self.blocks]
        if not self.blocks or self.blocks[-1] < W - self.random.uniform(0.95, 1.8) * self.speed * 0.85:
            self.blocks.append(W + 40.0)
        if self.blocks[0] < -40:
            self.blocks.pop(0)
            self.points += 1
        if any(100 < x + 30 and x < 140 and self.y < 50 for x in self.blocks):
            self.end()

    def paint(self, img):
        cv2.rectangle(img, (0, 440), (W, 443), (120, 120, 120), -1)
        if self.state != "menu":
            cv2.rectangle(img, (100, int(400 - self.y)), (140, int(440 - self.y)), (40, 90, 220), -1)
            for x in self.blocks:
                cv2.rectangle(img, (int(x), 390), (int(x) + 30, 440), (220, 50, 40), -1)


class Catch(Pretend):
    """Go left and right, catch the yellow ones and stay away from the grey ones. 40 seconds."""
    name, back = "FRUIT CATCH", (30, 60, 50)
    help = ["LEFT and RIGHT move the green basket.", "Lemons +1, stones -3. 40 seconds.", "Press SPACE to start"]

    def setup(self):
        self.x, self.falling, self.next = W / 2, [], 0.0

    def go(self):
        self.x = min(max(self.x + 700 / FPS * (("right" in self.keys) - ("left" in self.keys)), 60), W - 60)
        if self.t >= self.next:
            self.next = self.t + 0.55
            self.falling.append([self.random.uniform(60, W - 60), 60.0, self.random.random() < 0.3])
        for f in self.falling:
            f[1] += 300 / FPS
            if 480 < f[1] < 500 and abs(f[0] - self.x) < 70:
                self.points += -3 if f[2] else 1
                f[1] = 999
        self.falling = [f for f in self.falling if f[1] < H + 20]
        if self.t - self.since > 40:
            self.end()

    def paint(self, img):
        if self.state != "menu":
            for x, y, stone in self.falling:
                cv2.circle(img, (int(x), int(y)), 16, (150, 150, 160) if stone else (250, 220, 40), -1)
            cv2.rectangle(img, (int(self.x) - 55, 490), (int(self.x) + 55, 508), (60, 210, 90), -1)


class Pop(Pretend):
    """Click the orange ones before they are gone. The purple ones cost points. 30 seconds."""
    name, back = "BUBBLE POP", (235, 240, 250)
    help = ["Click the orange bubbles: +1.", "Purple bubbles: -2. 30 seconds.", "Press SPACE to start"]

    def setup(self):
        self.bubbles, self.next = [], 0.0

    def go(self):
        if self.t >= self.next:
            self.next = self.t + 0.45
            self.bubbles.append([self.random.uniform(80, W - 80), self.random.uniform(120, H - 60), self.random.uniform(-160, 160), self.t, self.random.random() < 0.35])
        for b in self.bubbles:
            b[0] += b[2] / FPS
        self.bubbles = [b for b in self.bubbles if self.t - b[3] < 1.1]
        if self.t - self.since > 30:
            self.end()

    def clicked(self, x, y):
        hit = next((b for b in self.bubbles if np.hypot(b[0] - x, b[1] - y) < 24), None)
        if hit:
            self.points += -2 if hit[4] else 1
            self.bubbles.remove(hit)

    def paint(self, img):
        if self.state != "menu":
            for x, y, _, _, bad in self.bubbles:
                cv2.circle(img, (int(x), int(y)), 24, (140, 60, 190) if bad else (250, 140, 30), -1)


GAMES = {"jump": Jump, "catch": Catch, "pop": Pop}


def main() -> int:
    import json
    from sightline.blocks import check
    from sightline.learn import SCORE, Book, Learner, play
    from sightline.models import Model, load_env
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    which, rounds = sys.argv[1], int(sys.argv[2])
    load_env()
    model, calls = Model(), [0]

    def ask(system, text, image):
        calls[0] += 1
        return "".join(model.stream(system, text, image, max_tokens=6000, deep=system != SCORE, think=system != SCORE))
    with tempfile.TemporaryDirectory() as folder:
        game, book = GAMES[which](), Book(GAMES[which].name, Path(folder))
        truth = []

        def say(words):
            print(f"[{which}] {words}", flush=True)
            if words.startswith("Round"):
                truth.append(game.points)
        learner = Learner(book, game, ask, say)
        learner.study()
        first = json.loads(json.dumps(book.skill))
        print(f"[{which}] first skill {json.dumps(first)}", flush=True)
        learner.learn(rounds)
        for label, skill in (("first", first), ("final", book.skill)):       # new games for both, so luck in the practice does not count
            fresh = []
            for seed in range(100, 105):
                g = GAMES[which](seed)
                play(check(skill), g)
                fresh.append(g.points)
            print(f"[{which}] the {label} skill in five new games: {fresh}, on average {sum(fresh) / 5:g}", flush=True)
        print(f"[{which}] real scores {truth}, best version {book.scores}, {calls[0]} model calls")
        print(f"[{which}] {json.dumps(book.skill)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
