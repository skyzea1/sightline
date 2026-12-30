"""Adaptive vision with generated pixels and the real streaming agent loop."""
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from test_goal import make  # noqa: F401
from sightline import live
from sightline.hands import Stopped
from sightline.models import CONFIG, ModelError
from sightline.result import Result
from sightline.script import parse


@pytest.fixture
def visual(make, monkeypatch):
    monkeypatch.setitem(CONFIG, "SIGHTLINE_ADAPTIVE_FPS", "1")
    monkeypatch.setattr(live.desktop, "foreground", lambda: 1)
    monkeypatch.setattr(live.desktop, "frame_rect", lambda h: (0, 0, 1600, 900))
    monkeypatch.setattr(live.PendingFrame, "_observe", lambda self: self.stop.wait(2))

    def build(*answers):
        agent = make(*answers)
        screen = agent.eyes.screen
        screen.shown = np.zeros((90, 160, 3), np.uint8)
        screen.crop = lambda rect, fresh: (screen.shown, rect)
        return agent
    return build


@pytest.mark.parametrize("navigate", [False, True])
def test_voice_dispatches_to_local_game(visual, monkeypatch, navigate):
    from sightline import agent as module
    monkeypatch.setattr(module, "MAC", False)
    agent = visual('click "Button 1"\nlook\n')
    monkeypatch.setattr(module.benchmark, "page", lambda scene: "memory" if not navigate or agent.model.asked else "")
    words = "Open dashboard and play the visual memory." if navigate else "Yeah please play this game."
    out = agent.run(words, spoken=True)
    assert out.calls == int(navigate)
    assert out.history[-1].startswith("play benchmark memory")


def test_late_click_is_discarded_and_new_picture_sent(visual):
    agent = visual('click "Button 1"\n', 'done "Ready"\n')
    screen = agent.eyes.screen
    def changed(rect, fresh):
        screen.shown[:] = 255
        return screen.shown, rect
    screen.crop = changed
    out = agent.run("inspect the form")
    assert out.status == "done" and out.actions == 0
    assert [image for _, image, _ in agent.model.asked] == [True, True]
    assert "screen changed" in agent.model.asked[-1][0]
    assert not agent.shots and screen.shown is None and agent.runner.view is None
    assert not any(t.name == "Sightline vision" for t in threading.enumerate())


def test_same_window_skips_duplicate_and_never_sends_history(visual):
    agent = visual('wait 100\n', 'done "Ready"\n')
    # A plan ending after a wait requests a new observation.
    agent.run("inspect the form")
    assert [(image, old) for _, image, old in agent.model.asked] == [(True, []), (False, [])]


def test_input_closes_the_old_plan_and_sends_a_new_frame_even_if_unchanged(visual):
    agent = visual()
    agent.hands.sent = 0
    executed, requests, closed = [], [], []

    def execute(action):
        executed.append(action.raw)
        agent.hands.sent += 1
        return Result("ok", "accepted")

    def stream(system, text, image, **kwargs):
        requests.append((system, text, image))
        if len(requests) == 1:
            try:
                yield 'click #2\npress enter\ndone "guessed"\n'
                pytest.fail("read more of the reply after delivering input")
            finally:
                closed.append(True)
        else:
            yield 'done "Checked"\n'

    agent.model.stream = stream
    agent.runner.run = execute
    agent.runner.settle = lambda: pytest.fail("waited for the whole window to stop moving")
    out = agent.run("inspect the panel")
    assert executed == ["click #2"] and closed and out.answer == "Checked"
    assert len(requests) == 2 and all(image for _, _, image in requests)
    assert "one desktop action" in requests[0][0] and "Write consecutive steps" not in requests[0][0]
    assert "after input 1" in requests[1][1] and "no visible change" in requests[1][1]


def test_delivery_clock_does_not_restart_on_observation_or_wait(monkeypatch):
    now = [20.0]
    monkeypatch.setattr(live, "time", SimpleNamespace(perf_counter=lambda: now[0]))
    feed = live.LiveVision()
    rgb = np.zeros((145, 250, 3), np.uint8)
    assert feed.changed(1, rgb)
    feed.acted(now[0], "press tab")
    delays = []
    feed.pace(delays.append)
    assert delays == [pytest.approx(.1)]
    now[0] += .12
    assert feed.changed(1, rgb) and not feed.pending_input
    assert not feed.defer_repeat("press down")
    assert feed.defer_repeat("press tab")
    feed.pace(delays.append)
    assert delays[-1] == pytest.approx(.88)
    now[0] += 1
    assert not feed.changed(1, rgb)
    assert "1.12s after input 1" in feed.timing()
    assert not feed.defer_repeat("press tab")
    feed.acted(now[0], "press tab")
    rgb[20:60] = 255
    assert feed.changed(1, rgb) and not feed.defer_repeat("press tab")
    assert "after input 2" in feed.timing()


def test_multi_target_click_needs_a_new_decision(visual):
    agent = visual('click #1 #2\n', 'done "No input sent"\n')
    agent.runner.run = lambda a: pytest.fail("sent an input from an ambiguous sequence")
    agent.run("inspect the panel")
    assert "Select one target" in agent.model.asked[-1][0]


def test_a_failed_check_cannot_be_erased_by_an_unrelated_success(visual):
    agent = visual('expect "missing"\n', 'press tab\n', 'expect "Button 2"\ndone "guessed"\n', 'done "Unable to verify"\n')
    agent.eyes.scene = agent.runner.look
    agent.hands.sent = 0
    def execute(action):
        if action.verb == "press":
            agent.hands.sent += 1
        return Result("fail" if action.text == "missing" else "ok")
    agent.runner.run = execute
    out = agent.run("inspect the panel")
    assert out.answer == "Unable to verify" and len(agent.model.asked) == 4
    prompt, image, _ = agent.model.asked[-1]
    assert image and 'checks failed or were inconclusive: expect "missing"' in prompt


def test_watch_wakes_on_change_and_discards_following_input(visual, monkeypatch):
    agent = visual('wait 20s\npress tab\n', 'done "Checked"\n')
    now = [2.]
    monkeypatch.setattr(live, "time", SimpleNamespace(perf_counter=lambda: now[0]))
    def sleep(delay):
        now[0] += delay
        agent.eyes.screen.shown[:] = 255
    agent.hands.sleep = sleep
    agent.runner.run = lambda a: pytest.fail("executed a blind delay or its following line")
    out = agent.run("observe the panel for changes")
    assert out.answer == "Checked" and now[0] == pytest.approx(2 + live.INTERVAL)
    assert [image for _, image, _ in agent.model.asked] == [True, True]


def test_stop_interrupts_the_local_watch():
    feed = live.LiveVision()
    feed.observer = SimpleNamespace(in_view=lambda: True)
    def stop():
        raise Stopped()
    with pytest.raises(Stopped):
        feed.wait_for_change(SimpleNamespace(check=stop), 1)


@pytest.mark.parametrize("words, ms", [("twenty seconds", 20000), ("1.5 seconds", 1500)])
def test_explicit_delay_stays_with_the_timer(visual, words, ms):
    agent = visual(f'wait {ms}ms\n', 'done "Checked"\n')
    actions = []
    agent.runner.run = lambda a: actions.append(a.amount) or Result("ok")
    agent.run(f"wait {words} before inspecting the panel")
    assert actions == [ms]


def test_nonadaptive_mode_keeps_streaming_known_steps(make, monkeypatch):
    monkeypatch.setitem(CONFIG, "SIGHTLINE_ADAPTIVE_FPS", "0")
    agent = make('click #2\npress enter\ndone "Checked"\n')
    actions = []
    agent.runner.run = lambda a: actions.append(a.raw) or Result("ok", proves=True)
    assert agent.run("inspect the panel").answer == "Checked"
    assert actions == ["click #2", "press enter"] and len(agent.model.asked) == 1


def test_provider_failure_cleans_up(visual):
    agent = visual()
    def broken(*args, **kwargs):
        raise ModelError("offline")
        yield from ()
    agent.model.stream = broken
    assert agent.run("inspect the form").status == "failed"
    assert agent.live is None and agent.eyes.screen.shown is None
    assert not any(t.name == "Sightline vision" for t in threading.enumerate())


def test_vision_disabled_never_captures(visual):
    agent = visual('done "Ready"\n')
    agent.model.vision = False
    agent.run("inspect the form")
    assert agent.eyes.screen.taken == 0


def test_repeated_window_changes_stop_after_three_replies(visual, monkeypatch):
    agent = visual(*['click "Button 1"\n'] * 3)
    monkeypatch.setattr(live.desktop, "foreground", lambda: 2)
    out = agent.run("inspect the form")
    assert out.status == "failed" and out.actions == 0 and out.calls == 3
    assert "kept changing" in out.answer


def test_small_change_requires_two_observations(visual):
    agent = visual()
    screen = agent.eyes.screen
    pending = live.PendingFrame(screen, agent.runner.look().window,
                                SimpleNamespace(rect=(0, 0, 1600, 900), image=screen.shown))
    screen.shown[:9, :10] = 255
    assert not pending.stale("click")
    pending.latest = live.sample(screen.shown)
    assert pending.stale("click")
    pending.close()


def test_motion_does_not_discard_a_spoken_answer(visual):
    agent = visual('done "A blue circle."\n')
    screen = agent.eyes.screen
    def moving(rect, fresh):
        return np.full_like(screen.shown, 255), rect
    screen.crop = moving
    assert agent.run("What shape do you see?", spoken=True).answer == "A blue circle."


def test_input_during_a_question_does_not_restart_the_answer(visual):
    agent = visual()
    def respond(*args, **kwargs):
        agent.hands.meddled = True
        yield 'done "A blue circle."\n'
    agent.model.stream = respond
    outcome = agent.run("What shape do you see?", spoken=True)
    assert outcome.calls == 1 and outcome.answer == "A blue circle."


def test_idle_frames_remain_local_and_survive_task_cleanup(visual, monkeypatch):
    import mss
    from contextlib import nullcontext
    agent = visual('done "A blue circle."\n')
    screen = agent.eyes.screen
    screen._blank = lambda pixels, rect: pixels
    window = [1]
    monkeypatch.setattr(live.desktop, "foreground", lambda: window[0])
    monkeypatch.setattr(live.desktop, "pid_of", lambda hwnd: -1)
    monkeypatch.setattr(live.desktop, "virtual_screen", lambda: (0, 0, 1600, 900))
    monkeypatch.setattr(live, "INTERVAL", 0.03)
    pixels = np.zeros((90, 160, 4), np.uint8)
    monkeypatch.setattr(mss, "MSS", lambda: nullcontext(SimpleNamespace(grab=lambda rect: pixels)), raising=False)
    enabled = [True]
    stream = screen.foreground_stream = live.ForegroundStream(screen, lambda: enabled[0])
    def until(predicate):
        deadline = time.monotonic() + 2
        while not predicate():
            assert time.monotonic() < deadline
            time.sleep(0.005)
    try:
        until(lambda: stream.count >= 4)
        assert stream.frame.changed < stream.frame.captured and stream.fps() > 0
        assert not agent.model.asked and not screen.taken
        assert agent.run("What shape do you see?").status == "done"
        count = stream.count
        window[0] = 2
        until(lambda: stream.count >= count + 3)
        assert stream.frame.hwnd == 2
        assert len(agent.model.asked) == 1 and screen.taken == 1
        assert not agent.shots and agent.live is None
        enabled[0] = False
        until(lambda: stream.frame is None and not stream.fps())
    finally:
        stream.close()
    assert not stream.worker.is_alive() and stream.frame is None


def test_local_clock_continues_between_turns(monkeypatch):
    import mss
    from contextlib import nullcontext
    times = []
    ready = threading.Event()
    image = np.zeros((10, 10, 4), np.uint8)
    def grab(rect):
        times.append(time.perf_counter())
        if len(times) == 5:
            ready.set()
        time.sleep(0.05)
        return image
    monkeypatch.setattr(mss, "MSS", lambda: nullcontext(SimpleNamespace(grab=grab)), raising=False)
    monkeypatch.setattr(live.desktop, "foreground", lambda: 1)
    rect = (0, 0, 10, 10)
    monkeypatch.setattr(live.desktop, "frame_rect", lambda h: rect)
    feed = live.LiveVision()
    window = SimpleNamespace(hwnd=1, rect=rect)
    view = SimpleNamespace(rect=rect, image=image[:, :, :3])
    screen = SimpleNamespace(_blank=lambda img, rect: img)
    try:
        observer = feed.observe(screen, window, view)
        time.sleep(0.55)
        assert feed.observe(screen, window, view) is observer
        assert ready.wait(3)
    finally:
        feed.close()
    assert not observer.worker.is_alive()
    assert times[4] - times[0] == pytest.approx(4 / 3, abs=0.12)


def test_explicit_look_can_refresh_an_unchanged_image(visual):
    agent = visual("look\n", 'done "Ready"\n')
    agent.run("inspect the form")
    assert [(image, old) for _, image, old in agent.model.asked] == [(True, []), (True, [])]


def test_pacing_and_change_threshold(monkeypatch):
    clock = SimpleNamespace(perf_counter=lambda: 10)
    monkeypatch.setattr(live, "time", clock)
    feed = live.LiveVision()
    waits = []
    feed.pace(waits.append)
    feed.sent()
    feed.pace(waits.append)
    assert waits == [pytest.approx(1 / 3)]
    rgb = np.zeros((100, 100, 3), np.uint8)
    assert feed.changed(1, rgb)
    rgb[0, 0] = 255
    assert not feed.changed(1, rgb)
    rgb[:20] = 255
    assert feed.changed(1, rgb)
    assert feed.changed(2, rgb)


def test_local_change_survives_a_large_window_and_scattered_noise():
    feed = live.LiveVision()
    rgb = np.zeros((135, 240, 3), np.uint8)
    assert feed.changed(1, rgb)
    rgb[::20, ::20] = 255
    assert not feed.changed(1, rgb)
    rgb[:] = 0
    rgb[-3:, -3:] = 255
    assert feed.changed(1, rgb)
    assert not feed.changed(1, rgb)
    assert feed.changed(1, rgb, force=True)
    feed.again()
    assert feed.changed(1, rgb)


def test_unchanged_pixels_skip_jpeg_but_new_target_and_look_are_encoded(visual, monkeypatch):
    from PIL import Image
    from sightline.eyes import Screen

    agent = visual("wait 100\n", "wait 100\n", "look\n", 'done "Ready"\n')
    screen = agent.eyes.screen
    screen.jpeg = Screen.jpeg.__get__(screen)
    rgb = np.zeros((900, 1600, 3), np.uint8)
    grabs, encoded = [], []

    def crop(rect, fresh):
        grabs.append(fresh)
        if len(grabs) == 3:
            rgb[480:504, 960:984] = 255
        return rgb.copy(), rect

    screen.crop = crop
    monkeypatch.setattr(live.desktop, "cursor", lambda: (0, 0))
    save = Image.Image.save
    def record(image, *args, **kwargs):
        encoded.append(len(grabs))
        return save(image, *args, **kwargs)
    monkeypatch.setattr(Image.Image, "save", record)
    assert agent.run("inspect the form").status == "done"
    assert grabs == [True] * 5  # four observations and the final stale-screen check
    assert encoded == [1, 3, 4]
    assert [image for _, image, _ in agent.model.asked] == [True, False, True, True]


def test_a_shop_page_that_never_stands_still_is_worked_in(visual):
    """Steam's front page: the banner moves all the time, the button that is meant does not."""
    agent = visual(*['click "Button 1"\n'] * 2, 'done "ok"\n')
    screen, done, n = agent.eyes.screen, [], [0]
    agent.runner.run = lambda action: done.append((action.raw, len(agent.model.asked))) or Result("ok", "fine", proves=True)
    def moving(rect, fresh):
        n[0] += 1
        img = np.zeros((90, 160, 3), np.uint8)
        img[20:] = 255 if n[0] % 2 else 120
        return img, rect
    screen.crop = moving
    agent.run("press button 1")
    assert done[0] == ('click "Button 1"', 1)


def test_a_target_that_itself_keeps_moving_costs_one_look_and_no_failure(visual):
    agent = visual(*['click "Button 1"\n'] * 2, 'done "ok"\n')
    screen, done = agent.eyes.screen, []
    agent.runner.run = lambda action: done.append(len(agent.model.asked)) or Result("ok", "fine", proves=True)
    screen.crop = lambda rect, fresh: (np.full((90, 160, 3), 255, np.uint8), rect)
    out = agent.run("press button 1")
    assert done[0] == 2 and "kept changing" not in out.answer


def test_opening_an_app_does_not_depend_on_the_window_in_front(visual, monkeypatch):
    agent, done = visual('open "Steam"\n', 'done "ok"\n'), []
    agent.runner.run = lambda action: done.append((action.raw, len(agent.model.asked))) or Result("ok", "fine", proves=True)
    monkeypatch.setattr(live.desktop, "foreground", lambda: 2)
    agent.run("inspect the form")
    assert done == [('open "Steam"', 1)]


@pytest.mark.parametrize("words, over", [
    ("Go to Steam and download Aim Labs, please.", True), ("Download AIM Labs.", True), ("Okay, stop. We do. Can't stop.", True),
    ("Then retry and play this game, please.", False), ("Don't stop. Keep playing.", False)])
def test_a_download_or_a_stop_ends_the_old_game(visual, words, over):
    agent = visual('done "ok"\n', 'done "ok"\n')
    agent.goal, agent.goal_state, agent.during, agent.exact, agent.spoken, agent._opened = "play the song", "not finished", "", None, True, None
    agent._set_task(words)
    assert agent._pursuing is not over


def test_a_windows_path_keeps_its_backslashes():
    for line in (r'open "C:\Program Files (x86)\Steam\new\steam.exe"', r'open "C:\\Program Files (x86)\\Steam\\new\\steam.exe"'):
        assert parse(line).text == r"C:\Program Files (x86)\Steam\new\steam.exe"


def test_only_steam_pages_open_from_a_link(monkeypatch):
    from sightline import runner as module
    opened = []
    monkeypatch.setattr(module.desktop, "open_path", opened.append)
    monkeypatch.setattr(module.desktop, "activate", lambda hwnd, wait=0: True)
    monkeypatch.setattr(module.desktop, "windows", lambda: [SimpleNamespace(hwnd=5, title="Steam", exe="steamwebhelper.exe")])
    runner = SimpleNamespace(hands=SimpleNamespace(sleep=lambda s: None))
    go = lambda link: module.Runner._open_steam(runner, link).status
    good = ["steam://open/main", "steam://store/714010", "steam://openurl/https://store.steampowered.com/search/?term=aimlabs"]
    assert [go(x) for x in good] == ["ok"] * 3 and opened == good
    for bad in ("steam://run/714010//-exec", "steam://openurl/https://example.com", "steam://uninstall/1", "steam://openurl/https://store.steampowered.com.evil.io/"):
        assert go(bad) == "fail"
    assert opened == good
