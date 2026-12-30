"""Rhythm games: finding the notes in painted frames, and pressing on time without a model."""
import contextlib
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from test_goal import control, make  # noqa: F401 - make is a fixture
from test_reflex import RECT, play  # noqa: F401 - play is a fixture
from sightline import hands as hands_module
from sightline.hands import Hands, Quick
from sightline.rhythm import Lanes, Note, Rings
from sightline.script import BadLine, parse

HIGH, WIDE = RECT[3] - RECT[1], RECT[2] - RECT[0]
R, EARLY = 38, 0.8                           # size of a circle, and how long before its time it shows up
YS, XS = np.mgrid[:HIGH, :WIDE].astype(np.float32)


def draw(img, x, y, r, line, colour):
    """A soft-edged ring, or a disc when `line` is 0."""
    l, u, rr, b = max(int(x - r - 6), 0), max(int(y - r - 6), 0), int(x + r + 7), int(y + r + 7)
    far = np.hypot(XS[u:b, l:rr] - x, YS[u:b, l:rr] - y)
    a = np.clip((line / 2 + 0.5 - np.abs(far - r)) if line else r + 0.5 - far, 0, 1)[..., None]
    img[u:b, l:rr] = (img[u:b, l:rr] * (1 - a) + np.array(colour) * a).astype(np.uint8)


def rings_at(t, notes, gone=()):
    img = np.full((HIGH, WIDE, 3), 30, np.uint8)
    for n, (due, x, y) in reversed(list(enumerate(notes))):
        if due - EARLY < t < due + 0.05 and n not in gone:
            draw(img, x, y, R, 0, (60, 100, 190))
            draw(img, x, y, R - 2, 4, (255, 255, 255))
            draw(img, x, y, R * (1 + 3 * max(due - t, 0) / EARLY), 3, (250, 220, 120))
    return img


RINGS = [(1.2, 200, 200), (1.9, 420, 260), (2.3, 600, 400), (2.6, 604, 404), (3.1, 300, 420)]        # the fourth lies on the third


def lanes_at(t, notes, speed=460, line=500, gone=()):
    img = np.full((HIGH, WIDE, 3), 30, np.uint8)
    img[line - 10:line - 7, 240:560] = img[line + 7:line + 10, 240:560] = 130
    for n, (due, lane, long) in enumerate(notes):
        y, top = line - (due - t) * speed, line - (due + long - t) * speed
        if n not in gone and y > -10 and top < HIGH:
            img[max(int(top) - 10, 0):max(int(y) + 10, 0), 244 + lane * 80:316 + lane * 80] = (90, 190, 235)
    return img


LANES = [(1.3 + 0.3 * k, (k * 3) % 4, 0.0) for k in range(8)] + [(4.0, 1, 0.6), (4.4, 3, 0.0)]


def seen(eyes, paint, until):
    """Feed frames as they come. Which notes would be pressed, and when."""
    pressed, t = [], 0.0
    while t < until:
        for n in eyes.feed(t, paint(t)):
            if n.due <= t + 0.017:
                n.done = True
                pressed.append(n)
        t += 1 / 60
    return pressed


def test_it_finds_every_closing_ring():
    found = seen(Rings(), lambda t: rings_at(t, RINGS), 3.3)
    assert len(found) == len(RINGS), [(n.x, n.y, n.due) for n in found]
    for n, (due, x, y) in zip(found, RINGS):
        assert abs(n.due - due) < 0.035 and abs(n.x - x) < 5 and abs(n.y - y) < 5


@pytest.mark.parametrize("fps", [20, 24, 30, 60])
def test_cold_start_fast_first_circle(fps):
    eyes = Rings()
    first = 0.8
    for k in range(round(first * fps)):
        t = k / fps
        img = np.full((HIGH, WIDE, 3), 30, np.uint8)
        if first - t < 0.41:
            draw(img, 380, 420, 33, 0, (50, 80, 110))
            draw(img, 380, 420, 31, 4, (255, 255, 255))
            draw(img, 380, 420, 33 + (first - t) * 241, 3, (250, 220, 120))
        notes = eyes.feed(t, img)
        if notes:
            assert t <= first - 0.04
            assert notes[0].due == pytest.approx(first, abs=0.025)
            assert notes[0].x == pytest.approx(380, abs=3)
            return
    pytest.fail("first circle was missed")


def test_opening_ring_wins_a_tie_with_the_number_and_rim():
    sizes = [(32.7,), (32.5,), (32.5, 103.1), (90.5,), (79.1,), (25.4, 66.4), (25.5, 54.7)]
    rings = [(k / 20, r) for k, frame in enumerate(sizes) for r in frame]
    speed, _, size = Rings._closing(rings, opening=True)
    assert speed == pytest.approx(241, abs=3) and size == pytest.approx(55, abs=1)


def test_opening_ring_at_24_fps_on_a_60_hz_display():
    # The frame intervals alternate between two and three display refreshes.
    rings = [(k / 24, 33 + 240 * (0.61 - round(k * 60 / 24) / 60)) for k in range(7, 13)]
    speed, at, size = Rings._closing(rings, opening=True)
    assert at + (size - 33) / speed == pytest.approx(0.61, abs=0.025)


def test_static_menu_cannot_stall_the_rhythm_loop(play, monkeypatch):
    runner = play(lambda: np.zeros((HIGH, WIDE, 3), np.uint8))
    runner.hands.check = lambda: None
    runner.eyes.screen.count = 1
    monkeypatch.setattr(runner, "INTRO", 0.02)
    monkeypatch.setattr(runner, "BREAK", 0.02)
    frames = list(runner._frames(RECT, 1, None, lambda: None))
    assert len(frames) == 1 and runner.over == "the screen stopped updating"


def test_projected_slider_stays_inside_visible_crop(play, monkeypatch):
    runner = play(lambda: None)
    quick = Pressed(2)
    eyes = Rings()
    eyes.radius, eyes.step = 33, 1
    eyes.feed = lambda t, img: True
    eyes.ball = lambda t: (480, 500)
    eyes._pace = lambda: (0, 1200)
    runner.over = "finished"
    def frames(area, hwnd, keys, idle):
        eyes.notes = [Note(480, 460, time.perf_counter(), sure=True)]
        idle()
        yield 0.1, None, (100, 50, 900, 565)
    monkeypatch.setattr(runner, "_frames", frames)
    runner._play_rings(eyes, quick, RECT, 1)
    assert quick.at == (480, 514)


def slowly(monkeypatch, cost):
    """Learning takes `cost` seconds more for every frame."""
    learn = Rings._learn
    monkeypatch.setattr(Rings, "_learn", lambda self, *x: (time.sleep(cost), learn(self, *x)))


def test_quick_rings_are_found_when_learning_is_slower_than_the_game(monkeypatch):
    """The rings close within 0.3 seconds, at 60 pictures a second, and it learns from one picture while two arrive. That is counted
    and not timed: a slow computer would see too few pictures of such a short ring."""
    learn, go, done = Rings._learn, threading.Semaphore(0), threading.Semaphore(0)

    def one(self, *x):
        go.acquire()
        try:
            learn(self, *x)
        finally:
            done.release()
    monkeypatch.setattr(Rings, "_learn", one)
    notes = [(0.6 + 0.4 * k, 150 + 130 * (k % 5), 160 + 90 * (k % 4)) for k in range(10)]
    eyes, pressed = Rings(apart=True), []
    for k in range(264):
        t = k / 60
        for n in eyes.feed(t, rings_at(t, [(due, x, y) for due, x, y in notes if t > due - 0.3])):
            if n.due <= t + 0.017:
                n.done = True
                pressed.append(n)
        if k % 2 and eyes.pupil and not eyes.pupil.speed:
            go.release()
            assert done.acquire(timeout=20)
        elif eyes.pupil and eyes.pupil.speed:
            eyes.pupil.thread.join(5)
    eyes.close()
    go.release()                             # the thread can end
    late = [due for due, _, _ in notes if due > 2.5]
    assert sum(any(abs(n.due - due) < 0.05 for n in pressed) for due in late) >= len(late) - 1, [round(n.due, 2) for n in pressed]


def test_a_song_that_failed_too_soon_is_still_learned(monkeypatch):
    """One note, and then the song is over. What it saw is worked out afterwards."""
    slowly(monkeypatch, 0.03)
    eyes, start = Rings(apart=True), time.perf_counter()
    while (t := time.perf_counter() - start) < 4 and not eyes.speed:
        eyes.feed(t, rings_at(t, RINGS[:1]))
        time.sleep(0.008)
    eyes.close()
    assert eyes.own and abs(eyes.radius * eyes.step - R) < 4


def test_a_known_song_is_played_from_the_first_note():
    first = Rings()
    seen(first, lambda t: rings_at(t, RINGS), 3.3)
    again = Rings()
    again.recall(first.radius, first.speed, 0.0)
    again._learn = lambda *x: pytest.fail("it knows this song")
    assert len(seen(again, lambda t: rings_at(t, RINGS), 3.3)) == len(RINGS)


def test_slider_marker_does_not_steal_a_tap_or_return_after_it():
    eyes = Rings()
    marker = Note(261, 150, 6.128, seen=[None] * 6, sure=True)
    target = Note(470, 306, 6.155, seen=[None] * 20, sure=True)
    fast = Note(473, 309, 6.236, seen=[None] * 6, sure=True)
    eyes.notes = [marker, target, fast]
    assert eyes.coming() == [target, fast]
    target.done = True
    assert eyes.coming() == [fast]


def test_an_opening_spinner_is_not_taken_for_a_note():
    """Our own pointer draws a circle around the middle while it turns, and the ring of the spinner closes in on it."""
    notes = [(due + 2.0, x, y) for due, x, y in RINGS]

    def paint(t):
        img = rings_at(t, notes)
        if t < 2.3:
            draw(img, WIDE / 2, HIGH / 2, 0.1 * HIGH, 4, (255, 255, 255))
            draw(img, WIDE / 2, HIGH / 2, 20 + 95 * (2.3 - t), 3, (250, 250, 250))
        return img
    eyes = Rings()
    found = seen(eyes, paint, 5.3)
    assert abs(eyes.radius * eyes.step - R) < 4
    assert [min(notes, key=lambda m: abs(m[0] - n.due))[0] for n in found] == [n[0] for n in notes], [(n.x, n.y, n.due) for n in found]


@pytest.mark.parametrize("speed", [250, 700, 1300])
def test_the_ball_is_followed_away_from_the_burst_of_the_circle(speed):
    """The circle that was hit flashes and grows around its middle while a quick ball leaves it. Another circle, hit before, still fades."""
    eyes, x0, y0, hit = Rings(), 200, 300, 1.0
    eyes.radius, eyes.speed, eyes.step = float(R), 300.0, 1
    eyes.notes = [Note(200, 210, hit - 0.09, seen=[None] * 20, sure=True, done=True), Note(x0, y0, hit, seen=[None] * 20, sure=True, done=True)]
    long, off = min(speed * 0.35, 400), []
    for k in range(-8, int(long / speed * 60)):
        t = hit + k / 60
        img = np.full((HIGH, WIDE, 3), 30, np.uint8)
        x = x0 + max(t - hit, 0) * speed
        for dx in range(int(max(t - hit, 0) * speed), int(long) + 1, 8):
            draw(img, x0 + dx, y0, R, 0, (90, 90, 90))
        for n in eyes.notes:
            age = t - n.due
            if 0 < age < 0.25:
                draw(img, n.x, n.y, R * (1 + 2 * age), 5, (255 - 800 * age,) * 3)
        draw(img, x, y0, 0.65 * R, 4, (255, 255, 255))
        draw(img, x, y0, 1.6 * R, 3, (250, 250, 250))
        g = img.max(axis=2).astype(np.float32)
        eyes._fresh(t, g)
        eyes.now = g
        if k == 0:
            eyes.hold(t, x0, y0)
        elif k > 0 and (at := eyes.ball(t)):
            off.append(np.hypot(at[0] - x, at[1] - y0))
    assert off and off[-1] < R and np.median(off) < R, off


def test_changed_map_can_be_learned_during_recall():
    eyes = Rings(apart=True)
    eyes.recall(9.0, 900.0, 0.0)
    try:
        for k in range(45):
            eyes.feed(k / 60, rings_at(k / 60, RINGS[:1]))
            if eyes.own:
                break
        if not eyes.own:
            eyes.pupil.thread.join(3)
            eyes.feed(0.75, rings_at(0.75, RINGS[:1]))
        assert eyes.own and abs(eyes.radius * eyes.step - R) < 4
        assert eyes.coming()[0].due == pytest.approx(1.2, abs=0.05)
    finally:
        eyes.close()


def test_a_wrong_memory_of_a_song_is_dropped():
    eyes = Rings()
    eyes.recall(9.0, 900.0, 0.0)
    seen(eyes, lambda t: np.full((HIGH, WIDE, 3), 30, np.uint8), 6.5)
    assert not eyes.speed


def test_circles_that_stand_still_are_no_notes():
    def paint(t):
        img = np.full((HIGH, WIDE, 3), 30, np.uint8)
        for x in (200, 400, 600):
            draw(img, x, 300, R, 4, (255, 255, 255))
            draw(img, x, 300, 2 * R, 3, (250, 220, 120))
        return img
    assert not seen(Rings(), paint, 1.5)


def test_it_finds_falling_notes_after_the_first_few():
    eyes = Lanes(4)
    found = seen(eyes, lambda t: lanes_at(t, LANES), 4.9)
    assert len(found) >= len(LANES) - 3 and eyes.speed
    for n in found:
        due, lane, long = min(LANES, key=lambda m: abs(m[0] - n.due))
        assert n.lane == lane and abs(n.due - due) < 0.02
        assert not long or abs(n.end - due - long) < 0.03


class Pressed:
    """Takes the place of the mouse and the keys."""

    def __init__(self, count):
        self.count, self.held, self.log, self.at = count, {}, [], (0, 0)

    def available(self):
        return True

    def move(self, x, y):
        self.at = x - RECT[0], y - RECT[1]
        return True

    def down(self, n):
        self.held[n] = 1
        self.log.append((time.perf_counter(), n, *self.at))

    def up(self, n):
        self.held.pop(n, None)

    def let_go(self):
        self.held.clear()


@pytest.mark.parametrize("line, kind", [("rhythm rings z x", "rings"), ("rhythm lanes d f j k", "lanes")])
def test_it_plays_in_real_time(play, monkeypatch, line, kind):  # noqa: F811
    start = time.perf_counter()
    paint = (lambda: rings_at(time.perf_counter() - start, RINGS)) if kind == "rings" else (lambda: lanes_at(time.perf_counter() - start, LANES))
    r = play(paint)
    monkeypatch.setattr(type(r), "BREAK", 1.5)
    quick = Pressed(2 if kind == "rings" else 4)
    r.hands.check = lambda: None
    r.hands.playing = lambda x, y, *names: contextlib.nullcontext(quick)
    result = r.do_rhythm(parse(line))
    notes = RINGS if kind == "rings" else LANES
    assert result.status == "weak" and len(quick.log) >= len(notes) - (0 if kind == "rings" else 3), (result, quick.log)
    for t, n, x, y in quick.log:
        due, a, b = min(notes, key=lambda m: abs(m[0] - (t - start)))
        assert abs(t - start - due) < 0.09
        assert np.hypot(x - a, y - b) < R if kind == "rings" else n == a
    assert kind == "lanes" or len({n for _, n, _, _ in quick.log}) == 2          # it takes turns with the two keys
    assert not quick.held


@pytest.mark.parametrize("exe, shown_late, heard_late", [("brave.exe", 0.02, 0.008), ("game.exe", 0.0, 0.0)])
def test_presses_count_on_time_in_a_browser_and_in_a_program(play, monkeypatch, exe, shown_late, heard_late):  # noqa: F811
    """A browser shows its picture late and hears of a key late. A note must be hit when the game's own clock says so."""
    notes = [(1.2 + 0.35 * k, 150 + 130 * (k % 5), 160 + 90 * (k % 4)) for k in range(22)]
    start, hits, shown = time.perf_counter(), {}, {}
    quick = Pressed(2)

    def down(n):
        at = time.perf_counter() - start + heard_late
        k = min(range(len(notes)), key=lambda k: abs(notes[k][0] - at) + np.hypot(quick.at[0] - notes[k][1], quick.at[1] - notes[k][2]))
        hits.setdefault(k, at)
        quick.held[n] = 1

    def paint():
        tick = int((time.perf_counter() - start - shown_late) * 60) / 60      # what the game drew then
        if tick not in shown:
            shown.clear()
            shown[tick] = rings_at(tick, notes, [k for k, at in list(hits.items()) if at <= tick])
        return shown[tick]

    r = play(paint)
    monkeypatch.setattr(type(r), "BREAK", 1.0)
    scene = r.eyes.scene()
    scene.window.exe = exe
    quick.down = down
    r.hands.check = lambda: None
    r.hands.playing = lambda x, y, *names: contextlib.nullcontext(quick)
    r.do_rhythm(parse("rhythm rings z x"))
    off = [hits[k] - notes[k][0] for k in sorted(hits)][-12:]
    assert len(hits) >= len(notes) - 1
    assert abs(np.median(off)) < 0.012, off


def test_without_a_song_it_says_so(play, monkeypatch):  # noqa: F811
    r = play(lambda: np.full((HIGH, WIDE, 3), 30, np.uint8))
    monkeypatch.setattr(type(r), "INTRO", 0.3)
    r.hands.check = lambda: None
    r.hands.playing = lambda x, y, *names: contextlib.nullcontext(Pressed(1))
    result = r.do_rhythm(parse("rhythm rings"))
    assert result.status == "fail" and "no notes" in result.note


def test_every_key_comes_up_again(monkeypatch):
    sent = []
    keys = SimpleNamespace(key=lambda vk, up=False: (vk, up), post=lambda *e: sent.extend(e) or True, KEYS={"z": 90, "x": 88},
                           buttons_down=lambda: False, esc_down=lambda: False)
    monkeypatch.setattr(hands_module, "keys", keys)
    hands = Hands(watch_user=False)
    with pytest.raises(RuntimeError):
        with hands.playing(5, 5, "z", "x") as quick:
            assert isinstance(quick, Quick)
            quick.down(0)
            quick.down(1)
            raise RuntimeError
    assert sorted(sent) == [(88, False), (88, True), (90, False), (90, True)]


def test_the_words_for_it():
    assert parse("rhythm rings z x").words == ("rings", "z", "x")
    assert parse("rhythm lanes d f j k").words == ("lanes", "d", "f", "j", "k")
    assert parse("rhythm rings").words == ("rings",)
    for bad in ("rhythm", "rhythm drums a b", "rhythm lanes", "rhythm lanes d", "rhythm lanes d d", "rhythm rings zz"):
        with pytest.raises(BadLine):
            parse(bad)
