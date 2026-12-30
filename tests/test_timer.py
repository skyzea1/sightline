"""Waiting for something that takes its time: how long is left, when to look again, and what if the user works elsewhere meanwhile."""
from types import SimpleNamespace

import pytest

from sightline import runner as runner_module
from sightline.eyes import Control, Scene
from sightline.runner import Runner
from sightline.script import parse
from sightline.timer import Timer, part, said
from sightline.window import Window


def control(name, role="text", value="", top=0):
    return Control(id=1, role=role, name=name, rect=(0, top, 100, top + 20), value=value)


def test_what_the_words_say():
    for words, seconds in (("3 min left", 180), ("About 1 hour 30 minutes remaining", 5400), ("Resend code in 28s", 28), ("剩余 2 分钟", 120), ("30秒后重新获取", 30),
                           ("00:45 left", 45), ("Time remaining: 1:02:03", 3723), ("Noch 20 Sekunden", 20)):
        assert said(words) == seconds, words
    for words in ("5 minutes ago", "3 items left", "Meeting 14:30", "20 seconds", "Left", "Updated 3 min ago, 2 left"):
        assert said(words) is None, words
    for words, share in (("45%", 0.45), ("Uploading 45 %", 0.45), ("12.5 MB of 50 MB", 0.25), ("500 KB/1 MB", 0.5), ("3 of 12", 0.25), ("100%", 1)):
        assert part(words) == pytest.approx(share), words
    assert part("250% zoom") is None and part("8/5") is None and part("hello") is None


def run(timer, show, seconds, step=0.5):
    for n in range(int(seconds / step) + 1):
        timer.see([c for c in [control(*x) if isinstance(x, tuple) else control(x) for x in show(n * step)]], n * step)
    return timer.running(int(seconds / step) * step)


def test_a_rising_bar_gives_the_time():
    on, left, _ = run(Timer(), lambda t: [("Upload", "progress", f"{t * 5:.0f}%")], 8)
    assert on and left == pytest.approx(12, abs=1)
    assert run(Timer(), lambda t: ["Exporting 100%"], 2)[1] is None and not run(Timer(), lambda t: ["Done 100%"], 2)[0]
    assert run(Timer(), lambda t: ["Exporting…"], 2) == (True, None, "Exporting…")


def test_a_countdown_is_known_by_what_it_does():
    assert run(Timer(), lambda t: [f"Skip ad in {20 - int(t)}"], 5)[1] == pytest.approx(15, abs=1)
    assert run(Timer(), lambda t: [f"00:{20 - int(t):02}"], 5)[1] == pytest.approx(15, abs=1)
    assert not run(Timer(), lambda t: [f"00:{int(t):02}"], 5)[0]                                # a song that plays
    assert not run(Timer(), lambda t: ["12:30", "Inbox 24", "Battery 80%", "3 of 12"], 5)[0]    # numbers that stand still
    assert not run(Timer(), lambda t: ["" if t > 4 else f"{5 - int(t)}"], 6)[0]


def test_only_the_one_that_was_named():
    show = lambda t: [("a.zip 2 min left", "text", "", 0), ("b.zip 10 min left", "text", "", 400)]
    assert run(Timer("a.zip"), show, 1)[1] == pytest.approx(120, abs=1) and run(Timer(), show, 1)[1] == pytest.approx(600, abs=1)


def test_when_to_look_again():
    assert Timer.next_look(30, 0) == 18 and Timer.next_look(600, 0) == 20 and Timer.next_look(0.1, 0) == 0.3 and Timer.next_look(None, 5) < 3


def test_the_words_for_it():
    assert parse("wait finish").words == ("finish",) and parse("wait until it is finished").words == ("finish",) and parse("wait finish 10 min").amount == 600
    a = parse('wait finish "report 2.zip" 90')
    assert a.text == "report 2.zip" and a.amount == 90
    assert parse("wait 45s").amount == 45000 and parse("wait 2 min").amount == 120000 and parse("wait 500").amount == 500 and parse("wait 3").amount == 3000
    assert parse('wait "Finished" 30').words == () and parse("wait download 10 min").amount == 600


class Clock:
    now = 0.0

    def perf_counter(self):
        return self.now


@pytest.fixture
def world(monkeypatch):
    """A window whose words depend on the time, and a clock that only sleeping moves."""
    clock, desk = Clock(), SimpleNamespace(front=1, open={1, 2}, title={1: "Uploads", 2: "Mail"}, small=set())
    monkeypatch.setattr(runner_module, "time", clock)
    window = lambda h: Window(**{f: {"hwnd": h, "title": desk.title[h], "exe": "x.exe", "cls": "x", "pid": h, "rect": (0, 0, 800, 600)}[f] for f in Window.__dataclass_fields__})
    monkeypatch.setattr(runner_module, "desktop", SimpleNamespace(
        OWN_PIDS=set(), foreground=lambda: desk.front, windows=lambda: [window(h) for h in sorted(desk.open)], title=lambda h: desk.title.get(h, ""),
        pid_of=lambda h: h, exists=lambda h: h in desk.open, minimized=lambda h: h in desk.small))
    r = Runner.__new__(Runner)
    r.hurry, r.told, r.looks, r.back = False, [], [], []
    r.on_timer = lambda left, what: r.told.append(left)
    r.watch = SimpleNamespace(check=lambda *a: "")
    events = []

    def sleep(seconds):
        clock.now += seconds
        for when, do in list(events):
            if clock.now >= when:
                events.remove((when, do))
                do()
    r.hands = SimpleNamespace(sleep=sleep, meddled=False, go_back_to=lambda *a: r.back.append(a))

    def scene(timeout=0.6, hwnd=0):
        hwnd = hwnd or desk.front
        if not r.looks or r.looks[-1] != clock.now:
            r.looks.append(clock.now)
        return Scene(window(hwnd), r.shows(clock.now) if hwnd == 1 else [control("99%"), control("Loading")])
    r.eyes = SimpleNamespace(scene=scene)
    r.clock, r.desk, r.events = clock, desk, events
    return r


def bar(seconds):
    return lambda t: [control("Upload", "progress", f"{100 * t / seconds:.0f}%")] if t < seconds else [control("All done")]


def test_it_waits_as_long_as_it_takes_and_looks_seldom(world):
    world.shows = bar(200)
    result = world.do_wait(parse("wait finish"))
    assert result.status == "ok" and 200 <= world.clock.now < 215 and result.after and "Upload" in result.note
    assert len(world.looks) < 60 and any(x and 60 < x < 200 for x in world.told) and world.told[-1] is None


def test_the_user_works_elsewhere_meanwhile(world):
    world.shows = bar(60)

    def leave():
        world.desk.front, world.hands.meddled = 2, True
    world.events.append((10, leave))
    world.watch.check = lambda *a: "a window of the user" if world.hands.meddled else ""
    result = world.do_wait(parse("wait finish"))
    assert result.status == "ok" and 60 <= world.clock.now < 75            # not fooled by what the other window shows
    assert world.back == [(1, True)] and "user has used the computer" in result.tell


def test_the_window_was_closed_put_away_or_shows_another_page(world):
    world.shows = bar(60)
    world.events.append((10, lambda: (world.desk.open.discard(1), setattr(world.desk, "front", 2), setattr(world.hands, "meddled", True))))
    result = world.do_wait(parse("wait finish"))
    assert result.status == "ok" and "closed" in result.note and not world.back


def test_another_tab_is_not_the_end(world):
    world.shows = lambda t: bar(60)(t) if t < 10 else [control("News")]
    world.events.append((10, lambda: (world.desk.title.update({1: "News"}), setattr(world.hands, "meddled", True))))
    result = world.do_wait(parse("wait finish"))
    assert result.status == "fail" and result.look and "cannot be told" in result.note


def test_stuck_nothing_there_and_too_long(world):
    world.shows = lambda t: [control("Upload", "progress", f"{min(t, 40):.0f}%")]
    result = world.do_wait(parse("wait finish"))
    assert result.status == "fail" and "has not moved" in result.note and world.clock.now < 260
    world.clock.now, world.shows = 0, lambda t: [control("Hello")]
    result = world.do_wait(parse("wait finish"))
    assert result.status == "fail" and "nothing here shows" in result.note and world.clock.now < 6
    world.clock.now, world.shows = 0, bar(500)
    result = world.do_wait(parse("wait finish 60"))
    assert result.status == "fail" and "still not finished" in result.note and 60 <= world.clock.now < 65


def test_a_question_that_comes_up_ends_it(world):
    world.shows = bar(100)
    world.watch.check = lambda *a: "Replace the file?" if world.clock.now > 20 else ""
    result = world.do_wait(parse("wait finish"))
    assert result.status == "fail" and "Replace the file?" in result.note and world.clock.now < 22


def test_a_long_plain_wait_looks_again(world):
    world.shows = lambda t: []
    result = world.do_wait(parse("wait 45s"))
    assert result.status == "ok" and result.after and 45 <= world.clock.now < 46
    assert not world.do_wait(parse("wait 500")).after
