"""The stop button works at once, whatever Sightline is waiting for, and nothing clears a stop but a new task."""
import json
import queue
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from test_early import bar  # noqa: F401 - bar is a fixture
from test_goal import make  # noqa: F401 - make is a fixture
from sightline import hands as hands_module
from sightline import models
from sightline.agent import Outcome
from sightline.hands import Hands, Stopped
from sightline.models import Model


def reply(*pieces):
    return b"".join(b"data: " + json.dumps({"choices": [{"delta": {"content": p}}]}).encode() + b"\n\n" for p in pieces) + b"data: [DONE]\n\n"


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(models, "CONFIG", {p.key: "k" for p in models.PROVIDERS.values() if p.key})
    monkeypatch.setattr(models, "CHOICE", {})
    return Model("openrouter:a/b")


def silent(model):
    """A provider that has taken the request and says nothing."""
    asked, go = threading.Event(), threading.Event()

    def handle(request):
        asked.set()
        go.wait(10)
        return httpx.Response(200, content=reply("click #1\n"))
    model.http = httpx.Client(transport=httpx.MockTransport(handle))
    return asked, go


def test_stop_does_not_wait_for_a_silent_provider(model):
    h = Hands(watch_user=False)
    model.tick, model.sleep = h.check, h.sleep
    asked, go = silent(model)
    pressed = []

    def press():
        asked.wait(5)
        pressed.append(time.perf_counter())
        h.stop("you pressed stop")
    threading.Thread(target=press, daemon=True).start()
    try:
        with pytest.raises(Stopped, match="you pressed stop"):
            list(model.stream("s", "t"))
        assert time.perf_counter() - pressed[0] < 0.5
    finally:
        go.set()


def test_a_reply_that_was_given_up_is_not_asked_for_again(model):
    """The next task clears the stop. The old request must not come back to life then."""
    h = Hands(watch_user=False)
    model.tick, model.sleep = h.check, h.sleep
    calls, asked, go = [], threading.Event(), threading.Event()

    def handle(request):
        calls.append(1)
        asked.set()
        go.wait(10)
        return httpx.Response(503, text="busy")
    model.http = httpx.Client(transport=httpx.MockTransport(handle))
    threading.Thread(target=lambda: (asked.wait(5), h.stop("you pressed stop")), daemon=True).start()
    with pytest.raises(Stopped):
        list(model.stream("s", "t"))
    h._stop.clear()
    go.set()
    time.sleep(0.8)
    assert len(calls) == 1


def test_pieces_and_errors_still_come_through(model):
    model.http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=reply("click ", "#1\n"))))
    assert list(model.stream("s", "t")) == ["click ", "#1\n"]
    model.http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401, text="no key")))
    with pytest.raises(models.ModelError):
        list(model.stream("s", "t"))


def test_a_stop_during_a_question_is_not_cleared(monkeypatch):
    monkeypatch.setattr(hands_module.desktop, "cursor", lambda: (0, 0))
    h = Hands(watch_user=False)
    h.arm()
    h.disarm()                            # a question is open
    h.stop("you pressed stop")
    with pytest.raises(Stopped, match="you pressed stop"):
        h.resume()
    h.arm()                               # a new task
    h.check()


def test_every_press_reaches_the_task_while_another_request_waits(bar):  # noqa: F811
    bar.busy = bar.running = True
    bar.jobs.put(("now draw", "", SimpleNamespace(), True))
    bar.stop()
    assert bar.agent.hands.reason == "you pressed stop" and bar.busy
    bar.agent.hands.reason = ""
    bar.stop()
    assert bar.agent.hands.reason == "you pressed stop"


def test_stop_between_taking_a_request_and_starting_it(bar):  # noqa: F811
    """The window has not even shown it as busy yet, and the task then clears old stops."""
    bar.running, bar.busy = True, False
    bar.stop()
    bar.agent.halted = lambda: bar.halted
    with pytest.raises(Stopped, match="you pressed stop"):
        bar.agent._arm()                  # what the task does first


def test_the_agent_heeds_a_stop_that_came_before_it_armed(make):  # noqa: F811
    a = make("click #1\n")
    a.halted = lambda: "you pressed stop"
    out = a.run("click the button")
    assert isinstance(out, Outcome) and (out.status, out.answer) == ("stopped", "you pressed stop") and not a.model.asked


def test_stop_ends_the_wait_for_the_exact_words(bar):  # noqa: F811
    from test_early import Sentence, np
    bar._transcript = lambda t: None
    sentence, got = Sentence(np.zeros(10), "open"), queue.Queue()
    threading.Thread(target=lambda: got.put(bar._exact(sentence)), daemon=True).start()
    time.sleep(0.1)
    bar.busy = bar.running = True
    bar.stop()
    assert got.get(timeout=1) == ""


def test_a_running_task_ends_while_the_provider_is_silent(make, model):  # noqa: F811
    a = make()
    a.use(model)
    asked, go = silent(model)
    done = queue.Queue()
    threading.Thread(target=lambda: done.put(a.run("find out which of these is the best one")), daemon=True).start()
    try:
        assert asked.wait(5)
        a.hands.reason = "you pressed stop"
        out = done.get(timeout=1)
        assert (out.status, out.answer) == ("stopped", "you pressed stop")
    finally:
        go.set()
