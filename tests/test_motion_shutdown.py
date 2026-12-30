"""Mouse handoff and closing during a blocked reply."""
import queue
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from sightline import app, hands


def test_motion_yields_pointer_without_pausing_the_task(monkeypatch):
    monkeypatch.setattr(hands.desktop, "cursor", lambda: (0, 0))
    h = hands.Hands(watch_user=False)
    monkeypatch.setattr(hands.desktop, "cursor", lambda: (250, 300))
    h.on_pause = lambda flag: pytest.fail("motion paused the whole task")
    quick = hands.Quick(h, ())
    released = []
    quick.let_go = lambda: released.append(True)
    assert not quick.available() and released
    h.give_way()
    assert h.taken and not h.meddled
    h._moving_until = 0
    assert quick.available()


def test_click_still_yields_and_close_cancels_wait():
    h = hands.Hands(watch_user=False)
    changes = []
    h.on_pause = changes.append
    h._touch(4)
    h.stop("closed")
    with pytest.raises(hands.Stopped):
        h.give_way()
    assert changes == [True, False]


def closing_app():
    bar = app.App.__new__(app.App)
    bar.closing = False
    bar.shutdown = threading.Event()
    bar.agent = SimpleNamespace(hands=hands.Hands(watch_user=False))
    bar.answers, bar.jobs = queue.Queue(), queue.Queue()
    bar.ear = bar.mouth = None
    bar.back = SimpleNamespace(visible=lambda flag: None)
    bar.root = bar.card = bar.closer = SimpleNamespace(withdraw=lambda: None, after=lambda *args: None)
    return bar


def test_close_stops_input_and_audio_once():
    bar = closing_app()
    events = []
    bar.ear = SimpleNamespace(close=lambda: events.append("mic"))
    bar.mouth = SimpleNamespace(hush=lambda: events.append("speech"))
    bar.quit()
    bar.quit()
    assert bar.shutdown.is_set() and bar.agent.hands.stopped
    assert events == ["speech", "mic"]
    assert bar.jobs.get_nowait() == app.QUIT and bar.jobs.empty()
    assert bar.answers.get_nowait() is None


def test_shutdown_reaps_helper_despite_stalled_task():
    result = subprocess.run([sys.executable, "-m", "test_motion_shutdown"],
                            cwd=str(app.ROOT), env=child_env(), capture_output=True,
                            text=True, timeout=12)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "helper stopped"


def child_env():
    import os
    return dict(os.environ, PYTHONPATH=str(app.ROOT / "tests"))


if __name__ == "__main__":
    import multiprocessing
    bar = closing_app()
    helper = multiprocessing.get_context("spawn").Process(target=time.sleep, args=(8,))
    helper.start()
    original_exit = app.os._exit

    def report(code):
        print("helper alive" if helper.is_alive() else "helper stopped", flush=True)
        original_exit(code)

    app.os._exit = report
    threading.Thread(target=app._leave, args=(bar,), daemon=True).start()
    bar.quit()
    time.sleep(5)
    raise AssertionError("shutdown waited for the stalled reply")
