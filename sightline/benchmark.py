"""Bounded local reactions for Human Benchmark. No score submission."""
import re
import time

from . import visual_memory
from .result import Miss, Result
from .system import desktop

PAGES = {
    "Sequence Memory Test": "sequence", "Visual Memory Test": "memory",
    "Aim Trainer": "aim", "Reaction Time Test": "reactiontime",
    "Number Memory Test": "number", "Verbal Memory Test": "verbal",
    "Chimp Test": "chimp", "Typing Test - WPM": "typing",
}
LIMITS = {"sequence": 12, "memory": 30, "chimp": 12, "number": 15, "verbal": 100}


def page(scene):
    if not scene.window:
        return ""
    for name, kind in PAGES.items():
        title = "Human Benchmark - " + name
        if scene.window.title.startswith(title) and any(c.role == "document" and c.name == title for c in scene.controls):
            return kind
    return ""


def requested(task, kind):
    words = " ".join(re.sub(r"[^a-z0-9']+", " ", task.lower()).split())
    title = next(k for k, v in PAGES.items() if v == kind).lower().split(" - ")[0].removesuffix(" test")
    return bool(re.fullmatch(
        r"(?:(?:yo|hey|ok|okay|yeah) )?(?:now )?(?:i (?:wanna|want to) test it out (?:so )?)?"
        r"(?:please )?(?:(?:can|could|would) you |i want you to )?(?:please )?"
        r"(?:(?:restart|try again) and )?(?:play|do|take|restart) (?:this |the )?"
        rf"(?:game|test|(?:human benchmark )?{title}(?: test| game| thing)?|this|it)"
        r"(?: please)?(?: restarted| restart it)?(?: as fast as possible| fast)?(?: please)?", words))


class TestRun:
    def __init__(self, runner, kind):
        self.runner, self.kind = runner, kind
        self.window = runner.seen.window
        self.region = runner._page(runner.seen)
        self.hands = runner.hands
        self.sleep = self.hands.sleep
        self.deadline = time.monotonic() + 180
        self.check()

    def check(self):
        self.hands.check()
        w = self.window
        if self.hands.meddled:
            raise Miss("Stopped because the mouse or keyboard was used.")
        if desktop.foreground() != w.hwnd:
            raise Miss("The test lost focus. Check for a browser prompt before restarting.")
        if desktop.title(w.hwnd) != w.title or desktop.frame_rect(w.hwnd) != w.rect:
            raise Miss("The test moved or the active page changed.")
        if time.monotonic() > self.deadline:
            raise Miss("Stopped after three minutes.")

    def read(self):
        self.check()
        s = self.runner.eyes.scene()
        if page(s) != self.kind:
            return []
        l, t, r, b = self.region
        return [c for c in s.controls if l <= c.center[0] < r and t <= c.center[1] < b
                and c.role in ("button", "text", "edit")]

    def wait(self, find, reason, seconds=4):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            found = find(self.read())
            if found:
                return found
            self.sleep(.075)
        raise Miss("Couldn't verify " + reason + ". I stopped without guessing.")

    def click(self, point):
        self.check()
        self.hands.click(*point)

    def button(self, name):
        c = self.wait(lambda cs: next((c for c in cs if c.role == "button" and c.name.lower() == name.lower()), None), name)
        self.click(c.center)

    def frame(self):
        self.check()
        rgb, rect = self.runner.eyes.screen.crop(self.region, fresh=True)
        if rect[:2] != self.region[:2]:
            raise Miss("The test is partly off screen.")
        return rgb

    def absolute(self, pt):
        return (pt[0]+self.region[0], pt[1]+self.region[1])

    def play(self):
        self.runner._ready()
        self.runner.watch.typing_in = self.window.hwnd
        fresh = any(c.role == "button" and c.name in ("Start", "Start Test") for c in self.runner.seen.controls)
        if not fresh and re.search(r"\b(?:restart(?:ed)?|try again)\b", self.runner.task, re.I):
            self.check()
            self.hands.press("ctrl+r")
            self.sleep(.65)
            end = time.monotonic() + 20
            while time.monotonic() < end:
                self.hands.check()
                scene = self.runner.eyes.scene()
                if not scene.window or scene.window.hwnd != self.window.hwnd or self.hands.meddled:
                    raise Miss("The test lost focus during restart.")
                if page(scene) == self.kind:
                    break
                self.sleep(.1)
            else:
                raise Miss("The test didn't reload. I stopped.")
            self.runner.seen = scene
            self.region = self.runner._page(scene)
            self.check()
        if self.kind in ("sequence", "memory", "number", "verbal", "chimp"):
            self.button("Start Test" if self.kind == "chimp" else "Start")
        if self.kind == "memory":
            self.wait(lambda cs: any(c.name == "Lives" for c in cs), "the board")
            return visual_memory.play(self.runner, LIMITS["memory"])
        return Result("ok", getattr(self, self.kind)(), proves=True)

    def sequence(self):
        prefix = []
        for count in range(1, LIMITS["sequence"] + 1):
            order = []
            lit = None
            end = time.monotonic() + 5 + count
            while time.monotonic() < end:
                tiles = visual_memory.flash(self.frame(), 1)
                point = tiles[0] if tiles else None
                if point and (not lit or max(abs(a-b) for a, b in zip(point, lit)) > 10):
                    order.append(point)
                    if len(order) <= len(prefix) and point != prefix[len(order)-1]:
                        raise Miss(f"Sequence level {count} changed unexpectedly. I stopped.")
                lit = point
                if not lit and len(order) == count:
                    break
                self.sleep(.025)
            else:
                raise Miss(f"Couldn't read the complete sequence on level {count}.")
            self.sleep(.25)
            for point in order:
                self.click(self.absolute(point))
                self.sleep(.095)
            self.wait(lambda cs: any(c.name == "Level:" and v.name == str(count+1)
                                     for c,v in zip(cs, cs[1:])), f"sequence level {count+1}")
            prefix = order
        return f"Reached Sequence Memory level {len(prefix)+1}."

    def number(self):
        for length in range(1, LIMITS["number"] + 1):
            value = self.wait(lambda cs: next((c.name for c in cs if c.role == "text" and c.name.isdecimal()
                              and len(c.name) == length and c.rect[3]-c.rect[1] > 45), None), "the number")
            field = self.wait(lambda cs: next((c for c in cs if c.role == "edit"), None), "number entry", 25)
            self.click(field.center)
            self.check()
            self.hands.type_keys(value)
            self.button("Submit")
            self.wait(lambda cs: any(c.name == "NEXT" or c.name == "Next" for c in cs), f"number {length} accepted")
            if length != LIMITS["number"]:
                self.button("Next")
        return f"Recalled {length} digits."

    def verbal(self):
        seen = set()
        def word(cs):
            names = [c.name.strip() for c in cs]
            if "SEEN" in names and "NEW" in names and "Score |" in names:
                i = names.index("Score |")
                if len(names) > i+2 and names[i+1] == str(score):
                    return names[i+2]
        for score in range(LIMITS["verbal"]):
            value = self.wait(word, f"word at score {score}")
            self.button("SEEN" if value in seen else "NEW")
            seen.add(value)
        score += 1
        self.wait(word, f"score {score}")
        return f"Verbal Memory score {score}."

    def chimp(self):
        for count in range(4, 4 + LIMITS["chimp"]):
            def positions(cs):
                points = {int(c.name): c.center for c in cs if c.name.isdecimal() and c.rect[3]-c.rect[1] > 25}
                return points if sorted(points) == list(range(1, count+1)) else None
            points = self.wait(positions, "numbered squares")
            for i in range(1, count+1):
                self.click(points[i])
                self.sleep(.065)
            self.wait(lambda cs: any(c.name == str(count+1) for c in cs) and any(c.name == "Continue" for c in cs),
                      f"progress after {count} squares")
            if count < 3 + LIMITS["chimp"]:
                self.button("Continue")
        return f"Cleared {count} squares."

    def typing(self):
        def passage(cs):
            chars = []
            for c in cs:
                if c.role == "text" and len(c.name) <= 1:
                    # Chromium omits the space at a soft line break.
                    if chars and c.center[1] > row + 5 and chars[-1] != " " and c.name.strip():
                        chars.append(" ")
                    row = c.center[1]
                    chars.append(c.name or " ")
                elif len(chars) > 50:
                    return "".join(chars)
                else:
                    chars.clear()
        text = self.wait(passage, "the typing passage").replace("\xa0", " ")
        if not text.isprintable() or len(text) > 2000:
            raise Miss("I couldn't verify the typing passage.")
        for i in range(0, len(text), 10):
            self.check()
            self.hands.type_keys(text[i:i+10])
        return self.score()

    def score(self):
        def result(cs):
            if not any(c.role == "button" and c.name.lower() == "save score" for c in cs):
                return ""
            return " ".join([c.name for c in cs if c.role == "text"][:2])
        return self.wait(result, "the results screen")

    def aim(self):
        import cv2
        for n in range(31):
            end = time.monotonic() + 2
            while time.monotonic() < end:
                mask = cv2.inRange(self.frame(), (220,220,220), (255,255,255))
                contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
                circles = []
                for contour in contours:
                    x,y,w,h = cv2.boundingRect(contour)
                    if w >= 40 and abs(w-h) <= 3 and .73 < cv2.contourArea(contour)/(w*h) < .81:
                        circles.append((x+w//2,y+h//2))
                if len(circles) == 1:
                    self.click(self.absolute(circles[0]))
                    self.sleep(.12)
                    break
                self.sleep(.012)
            else:
                raise Miss(f"Couldn't verify target {n+1}.")
            if n < 30:
                self.wait(lambda cs: any(c.name == "Remaining" and v.name == str(30-n)
                                         for c,v in zip(cs, cs[1:])), f"target {n+1} registered", 1)
        return self.score()

    def reactiontime(self):
        import cv2
        def field(color, seconds):
            end = time.monotonic()+seconds
            while time.monotonic() < end:
                sub = self.frame()[::6,::6]
                mask = cv2.inRange(sub, *color)
                if cv2.countNonZero(mask) > mask.size*.22:
                    return (sub.shape[1]*3, sub.shape[0]*3)
                self.sleep(.005)
            raise Miss("The reaction test did not change colour as expected.")
        for _ in range(5):
            self.click(self.absolute(field(((15,95,165),(65,160,240)), 4)))
            field(((170,20,20),(255,110,115)), 3)
            self.click(self.absolute(field(((30,145,45),(115,245,155)), 9)))
            self.sleep(.4)
        return self.score()
