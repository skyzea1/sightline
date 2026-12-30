"""The loop with a pretend screen and a pretend model: keeping at a goal, seeing pictures, and what a chat remembers."""
import base64
import io
import threading
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from sightline import agent as agent_module
from sightline.agent import NEW_WORDS, Agent
from sightline.eyes import Control, Scene
from sightline.hands import Stopped
from sightline.models import Timing
from sightline.runner import Result, Runner
from sightline.script import parse
from sightline.window import Window


def control(n, role, name, rect=(10, 10, 90, 30), key=None):
    return Control(id=n, role=role, name=name, rect=rect, **{**BLANK, "key": key or (n,)})


BLANK = {f: v for f, v in {"value": "", "state": "", "enabled": True, "focused": False, "auto_id": "", "hwnd": 1, "key": ()}.items()
         if f in Control.__dataclass_fields__}


def jpeg(colour):
    buf = io.BytesIO()
    Image.new("RGB", (1600, 900), colour).save(buf, "JPEG")
    return base64.b64encode(buf.getvalue()).decode()


class Screen:
    colours = ["red", "green", "blue", "yellow", "white", "black", "purple", "orange", "pink", "brown", "gray", "cyan"]
    taken = 0
    still = False

    def jpeg(self, rect, max_edge=1280, *, ring=None, include=None):
        if not self.still:
            self.taken += 1
        colour = self.colours[self.taken % 12]
        if include is None:
            self.shown = np.asarray(Image.new("RGB", (160, 90), colour))
        elif not include(rect, self.shown):
            return "", (0, 0), rect
        return jpeg(colour), (1600, 900), rect


class Eyes:
    def __init__(self):
        self.screen = Screen()


class Hands:
    def __init__(self):
        self.reason, self.waited = "", 0.0

    sleep = staticmethod(lambda s: None)
    disarm = staticmethod(lambda: None)

    def arm(self):
        self.reason = ""

    def resume(self):
        self.check()

    def check(self):
        if self.reason:
            raise Stopped(self.reason)


class FakeModel:
    vision, scale, swap, thinking = True, "1000", False, False

    def __init__(self, *replies):
        self.replies, self.asked, self.timing, self.thought = list(replies), [], Timing(), []

    def stream(self, system, text, image="", max_tokens=1200, tries=4, earlier=(), think=True):
        self.thought.append(think)
        self.asked.append((text, bool(image), list(earlier)))
        yield self.replies.pop(0)


@pytest.fixture
def make(monkeypatch):
    monkeypatch.setattr(agent_module.desktop, "running_games", lambda: [])
    monkeypatch.setattr(agent_module.desktop, "self_elevated", lambda: False)
    monkeypatch.setattr(agent_module.desktop, "windows", lambda minimized=False: [])
    monkeypatch.setattr(Agent, "_logs", staticmethod(lambda: False))
    monkeypatch.setattr("sightline.runner.Apps._load", lambda self: self._ready.set())

    def build(*replies, controls=None, ask=None):
        a = Agent(FakeModel(*replies), Eyes(), Hands(), ask=ask or (lambda q: pytest.fail("asked the user: " + q)), show=lambda s: None)
        window = Window(**{f: {"hwnd": 1, "title": "Cam Guesser", "exe": "brave.exe", "cls": "x", "pid": 1, "rect": (0, 0, 1600, 900)}[f]
                           for f in Window.__dataclass_fields__})
        scene = Scene(window, controls or [control(i, "button", f"Button {i}") for i in range(1, 12)])

        def look():
            a.runner.seen = scene
            return scene
        a.runner.look = look
        a.runner.settle = lambda: None
        a.runner.run = lambda action: Result("ok", "fine")
        return a
    return build


def test_a_goal_looks_when_asked_and_done_is_checked_once(make):
    a = make('goal "win the game"\nclick "Button 1"\nlook\n', 'done "Tell me the city."\n', 'click "Button 2"\nlook\n', 'done "x"\n', 'done "Won."\n')
    out = a.run("play the game")
    assert (out.status, out.answer, out.calls) == ("done", "Won.", 5)
    assert [seen for _, seen, _ in a.model.asked] == [False, True, False, True, False]
    assert "win the game" in a.model.asked[2][0] and "decide what is yours" in a.model.asked[2][0]
    assert a.goal_state.startswith("finished")


def test_always_looks_at_every_step(make, monkeypatch):
    monkeypatch.setattr(agent_module, "EVERY_STEP", True)
    a = make('click "Button 1"\ndone "a"\n', 'done "b"\n', 'look\n', 'done "c"\n')
    a.run("press button 1")
    a.run("and now?")
    a.run("what was it before?")
    assert [(seen, len(earlier)) for _, seen, earlier in a.model.asked] == [(True, 0), (True, 0), (True, 0), (True, 3)]


def test_the_model_is_told_not_to_scroll(make):
    a = make('done "Sorry."\n', 'done "ok"\n', 'done "ok"\n')
    a.run("Why are you scrolling up again and again? Don't do it.")
    a.run("Type it all at once")
    assert "does not want you to scroll up." in a.model.asked[1][0]
    a.run("Scroll up")
    assert "does not want you to scroll" not in a.model.asked[2][0]


def test_simple_answers_need_no_second_look(make):
    a = make('done "New Delhi."\n')
    assert a.run("what is the capital of India?").calls == 1


def test_the_goal_goes_on_after_new_words_but_not_after_stop(make):
    for reason, state in ((NEW_WORDS, "not finished"), ("you said stop", "stopped by the user")):
        a = make('goal "win"\nclick "Button 1"\n', 'done "ok"\n', 'done "ok"\n')
        a.runner.run = lambda action, a=a, reason=reason: (setattr(a.hands, "reason", reason), Result("ok", ""))[1]
        assert a.run("play").status == "stopped"
        assert a.goal_state.startswith(state)
        a.run("fast, do it")
        assert ("Goal: win (" if reason == NEW_WORDS else "Over, not part of the task: win (") + state in a.model.asked[1][0]


def test_it_decides_by_itself_before_it_asks(make):
    asked = []
    a = make('goal "guess the city"\nask "Which city?"\n', 'ask "Your name for the high scores?"\n', 'click "Button 1"\ndone "ok"\n', 'done "ok"\n', 'done "ok"\n',
             ask=lambda q: asked.append(q) or "Sam")
    a.run("guess it")
    assert asked == ["Your name for the high scores?"]


def test_looking_after_acting_is_not_a_failure(make):
    big = [control(1, "image", "Enlarged camera feed", (0, 0, 1200, 800)), control(2, "button", "Enlarge")]
    a = make(*['click "x"\nlook\n'] * 9, 'done "Seen."\n', controls=big)
    out = a.run("open the cameras")
    assert out.status == "done" and [seen for _, seen, _ in a.model.asked] == [False] + [True] * 9
    assert "look does" in a.model.asked[0][0] and "look does" not in a.model.asked[1][0]


def test_screenshots_are_remembered_and_a_new_chat_forgets_them(make, monkeypatch):
    monkeypatch.setattr(agent_module, "EVERY_STEP", True)
    big = [control(1, "image", "photo", (0, 0, 1200, 800))]
    a = make('done "a"\n', 'done "b"\n', *['click "x"\nlook\n'] * 12, 'done "c"\n', 'done "d"\n', controls=big)
    a.run("what is this?")
    a.run("and this?")
    assert len(a.model.asked[1][2]) == 1 and "what is this?" in a.model.asked[1][2][0][0]
    a.run("go through them")
    assert len(a.shots) == a.MAX_SHOTS and len(a.model.asked[-1][2]) == a.QUICK_SHOTS
    a.goal = "x"
    a.new_chat()
    assert not a.shots and not a.chat and not a.goal
    a.run("hello")
    assert a.model.asked[-1][2] == [] and "what is this?" not in a.model.asked[-1][0]


def test_the_same_picture_is_kept_once(make, monkeypatch):
    monkeypatch.setattr(agent_module, "EVERY_STEP", True)
    a = make('done "a"\n', 'done "b"\n', controls=[control(1, "image", "photo", (0, 0, 1200, 800))])
    a.eyes.screen.still = True
    a.run("one")
    a.run("two")
    assert len(a.shots) == 1


def test_request_starts_while_history_is_still_being_compressed(make, monkeypatch):
    monkeypatch.setattr(agent_module, "EVERY_STEP", True)
    started, release = threading.Event(), threading.Event()
    shrink = agent_module.shrink
    agent = make(controls=[control(1, "image", "photo", (0, 0, 1200, 800))])

    def slow(image):
        started.set()
        assert release.wait(3)
        return shrink(image)

    def stream(*args, **kwargs):
        try:
            assert started.wait(2)
            assert not agent.shots[-1].data.done()
        finally:
            release.set()
        yield 'done "Ready"\n'

    monkeypatch.setattr(agent_module, "shrink", slow)
    agent.model.stream = stream
    assert agent.run("describe this photo").status == "done"
    assert agent.shots[-1].data.done()
    earlier = agent._earlier()
    with Image.open(io.BytesIO(base64.b64decode(earlier[0][1]))) as image:
        assert image.size == (768, 432)
    agent.new_chat()
    assert not agent._earlier()


def test_failed_history_compression_does_not_block_a_fresh_screen(make, monkeypatch):
    monkeypatch.setattr(agent_module, "EVERY_STEP", True)
    agent = make('done "a"\n', 'done "b"\n', controls=[control(1, "image", "photo", (0, 0, 1200, 800))])

    def broken(image):
        raise OSError("could not encode the thumbnail")

    with monkeypatch.context() as patch:
        patch.setattr(agent_module, "shrink", broken)
        agent.run("describe the photo")
    assert agent.run("what about this one?").status == "done"
    assert agent.model.asked[-1][1:] == (True, [])
    assert len(agent._earlier()) == 1


def test_no_code_writes_a_screenshot_to_disk(make, monkeypatch):
    monkeypatch.setattr(agent_module, "EVERY_STEP", True)
    real, opened = io.open, []
    monkeypatch.setattr("builtins.open", lambda f, mode="r", *x, **k: (opened.append((f, mode)), real(f, mode, *x, **k))[1])
    a = make('done "a"\n', controls=[control(1, "image", "photo", (0, 0, 1200, 800))])
    a.run("one")
    assert a.shots and not [f for f, mode in opened if set(mode) & set("wax+")]


def runner_with(before, now):
    r = Runner.__new__(Runner)
    r.seen, r.closed = Scene(None, before), (0, "")
    return r, Scene(None, now)


def test_a_countdown_in_a_name():
    r, now = runner_with([control(1, "button", "NEXT ROUND 15S")], [control(1, "button", "NEXT ROUND 12S")])
    assert r._match_name(now, parse('click "NEXT ROUND 15S"').target)[0].name == "NEXT ROUND 12S"
    assert r._relocate(now, 1).name == "NEXT ROUND 12S"
    r, now = runner_with([control(1, "button", "Item 17")], [control(1, "button", "Item 12")])
    assert not r._match_name(now, parse('click "Item 17"').target)
    two = [control(1, "button", "10 seconds"), control(2, "button", "30 seconds", (10, 50, 90, 70))]
    r, now = runner_with(two, two[1:])
    assert not r._match_name(now, parse('click "10 seconds"').target)


def test_what_was_already_there_proves_nothing():
    r, _ = runner_with([control(1, "text", "3 GUESSES LEFT")], [])
    r.eyes = type("E", (), {"scene": lambda self: Scene(None, [control(1, "text", self.now)])})()
    r.eyes.now = "3 GUESSES LEFT"
    assert not r.is_news(parse('expect "GUESSES LEFT"'))
    r.eyes.now = "2 GUESSES LEFT"
    assert r.is_news(parse('expect "GUESSES LEFT"'))
    assert r.is_news(parse('expect "2 GUESSES LEFT"'))
    r.closed = (0, "Calculator")
    assert r.is_news(parse('expect gone "Calculator"'))


def test_wait_can_be_longer():
    assert parse('wait "Finished" 30').amount == 30 and parse('wait "Finished"').amount == 0 and parse("wait 2").amount == 2000


def test_the_nearest_dot_is_hit_exactly():
    import numpy as np
    from PIL import ImageDraw
    from sightline.eyes import nearest_dot
    im = Image.new("RGB", (1000, 700), "#8fd0f0")
    d = ImageDraw.Draw(im)
    for x, y in ((300, 300), (420, 330), (700, 500)):
        d.ellipse((x - 6, y - 6, x + 6, y + 6), fill="#ffaa1e", outline="black")
    d.rectangle((330, 250, 460, 300), fill="#ffb020")            # a button of the same colour
    a = np.asarray(im)
    assert nearest_dot(a, "orange", (330, 310)) == (300, 300)
    assert nearest_dot(a, "orange", (400, 300)) == (420, 330)
    assert nearest_dot(a, "orange", (640, 560)) == (700, 500)
    assert nearest_dot(a, "red", (300, 300)) is None
    assert parse("click orange dot 370,605").target.role == "dot"
    assert parse("click orange dot near 370,605").target.point == (370, 605)
    assert parse("draw circle 1,2 -> 3,4 orange").colour == "orange"


def test_a_passing_second_is_not_a_reaction_but_an_enabled_button_is():
    from dataclasses import replace
    a = [control(1, "text", "0:24"), control(2, "button", "Next round 15s")]
    b = [control(1, "text", "0:23"), control(2, "button", "Next round 14s")]
    assert Runner._still(Scene(None, a)) == Runner._still(Scene(None, b))
    assert Runner._still(Scene(None, a)) != Runner._still(Scene(None, [a[0], replace(a[1], enabled=False)]))


@pytest.mark.parametrize("waiting", ["", "ask", "confirm"])
def test_new_chat_in_the_middle_of_a_task(waiting):
    import queue
    from sightline.app import FORGET, App
    app = App.__new__(App)
    app.jobs, app.answers, app.waiting, app.busy, app.mouth, app.said = queue.Queue(), queue.Queue(), waiting, True, None, [("you", "x")]
    app._partial = lambda text: None
    app._add = lambda *a: None
    app.agent = type("A", (), {"hands": Hands()})()
    app.agent.hands.stop = lambda reason: setattr(app.agent.hands, "reason", reason)
    app.jobs.put(("still to come", ""))
    app.submit("New chat.")
    assert app.jobs.get_nowait() == FORGET and app.jobs.empty() and not app.said
    assert app.agent.hands.reason == agent_module.NEW_CHAT_ASKED
    assert app.answers.qsize() == bool(waiting)


def test_turn_drags_through_the_middle_of_the_page():
    turn = parse("turn the globe east 2")
    assert (turn.text, turn.amount) == ("east", 2) and parse("turn left").text == "west"
    r = Runner.__new__(Runner)
    drags = []
    window = Window(**{f: {"hwnd": 1, "title": "Map", "exe": "brave.exe", "cls": "x", "pid": 1, "rect": (0, 0, 1000, 1000)}[f] for f in Window.__dataclass_fields__})
    r.eyes = type("E", (), {"scene": lambda self: Scene(window, [control(1, "document", "Map", (0, 100, 1000, 1000))])})()
    r.hands = type("H", (), {"drag": lambda self, *a: drags.append(a), "sleep": lambda self, s: None})()
    r._ready, r._picture, r._react = (lambda: None), (lambda scene: None), (lambda scene, picture, act: act() or Result("ok"))
    assert r.do_turn(turn).status == "ok"
    assert drags == [(600, 550, 400, 550)] * 2
