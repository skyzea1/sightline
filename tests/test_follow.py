"""The newest words win: nothing waits in a line, a stop is a stop, and an old goal does not come back."""
import queue
from types import SimpleNamespace

import pytest

from test_goal import Hands, make  # noqa: F401 - make is a fixture
from sightline import agent as agent_module
from sightline.agent import NEW_WORDS, STOPPED, simple_command
from sightline.app import App
from sightline.runner import Result
from sightline.voice import means_halt, means_stop


@pytest.mark.parametrize("said", ["Okay, stop it. You can stop.", "Okay, you can stop the test now.", "Stop!", "Please stop playing.", "I said stop.",
                                  "Stop, stop, stop.", "Never mind.", "stop doing that", "Can you stop playing the game?"])
def test_a_stop_in_more_words(said):
    assert means_stop(said)


@pytest.mark.parametrize("said", ["Don't stop.", "Stop the music.", "Stop when you reach level ten.", "Why did you stop?", "Stop it and open Brave.",
                                  "You can", "okay", "", "Stop the video"])
def test_not_a_stop(said):
    assert not means_stop(said)


def test_a_command_with_more_behind_it_is_not_simple():
    assert simple_command("Close the human benchmarking test. Why are you taking human test every time?") is None
    assert simple_command("Please close, Brave.") == ("close", "Brave")


@pytest.fixture
def app(make):  # noqa: F811
    a = App.__new__(App)
    a.jobs, a.waiting, a.busy, a.mouth, a.said, a.doing = queue.Queue(), "", True, None, [], "play the test"
    a._partial, a._add, a._subtitled = lambda t: None, lambda *x: None, lambda *x: False
    a.agent = make()
    a.agent.hands.stop = lambda reason: setattr(a.agent.hands, "reason", reason)
    a.agent.newer = lambda: any(a._is_request(job) for job in list(a.jobs.queue))
    return a


@pytest.mark.parametrize("said", ["Close Brave.", "Open Notepad.", "Minimize everything.", "Go to the last message."])
def test_nothing_waits_for_the_running_task(app, said):
    app.submit(said, spoken=True)
    assert app.agent.hands.reason == NEW_WORDS
    assert app.jobs.get_nowait() == (said, "play the test", None, True) and app.jobs.empty()


def test_words_that_come_before_the_last_ones_began_join_them(app):
    app.submit("Open Notepad.")
    app.jobs.put(("", "new chat"))
    app.submit("And write hello.")
    assert app.jobs.get_nowait() == ("", "new chat")
    assert app.jobs.get_nowait() == ("And write hello.", "play the test ... Open Notepad.", None, False) and app.jobs.empty()


def test_a_request_that_is_already_outdated_does_not_begin(app):
    app.jobs.put(("newer", "older", None, False))
    out = app.agent.run("older")
    assert out.answer == NEW_WORDS and not out.actions and not out.calls


@pytest.fixture
def busy(make, monkeypatch):  # noqa: F811
    """A game runs in window 1; "Close Brave" or "Open Notepad" comes in between."""
    def build(*replies, closes, exe="brave.exe", hwnd=1):
        a, there = make(*replies), {1}
        monkeypatch.setattr(agent_module.desktop, "exists", lambda hwnd: True)       # a browser keeps a closed window, hidden
        monkeypatch.setattr(agent_module.desktop, "shown", lambda hwnd: hwnd in there)
        monkeypatch.setattr(agent_module.desktop, "minimized", lambda hwnd: False)
        a.runner.window = lambda name: SimpleNamespace(hwnd=hwnd, exe=exe)
        a.runner.apps.find = lambda name: (name, "x")
        a.runner.run = lambda action: (closes and action.verb == "close" and there.clear(), Result("ok", "fine"))[1]
        a.runner.look()
        a.goal, a.goal_state = "win the test", "not finished"
        return a
    return build


def test_closing_the_window_ends_the_game(busy):
    a = busy(closes=True)
    out = a.run("Close Brave.", during="play the test", spoken=True)
    assert (out.status, out.calls, a.goal_state) == ("done", 0, STOPPED)


def test_closing_a_browser_ends_a_test_without_a_goal(busy):
    """It was reopened and the test started again, because the hidden window still existed."""
    for closes, hwnd in ((True, 1), (False, 2)):         # the window of the test, or another one of the same browser
        a = busy(closes=closes, hwnd=hwnd)
        a.goal = a.goal_state = ""
        out = a.run("Okay, close Brave.", during="Start the test. ... Complete the test.", spoken=True)
        assert (out.status, out.calls, out.actions) == ("done", 0, 1)


def test_opening_another_app_leaves_the_game(busy):
    a = busy(closes=False)
    assert a.run("Open Notepad.", during="play the test").calls == 0 and a.goal_state == STOPPED


def test_closing_something_else_does_not_end_a_task(busy):
    a = busy('click "Button 1"\ndone "Filled in."\n', 'done "Filled in."\n', closes=False, exe="mspaint.exe", hwnd=2)
    a.goal = a.goal_state = ""
    out = a.run("Close Paint.", during="fill in the form")
    assert out.status == "done" and out.calls and "Task: fill in the form\n" in a.model.asked[0][0] and "already done" in a.model.asked[0][0]


def test_an_old_goal_is_not_the_task(make):  # noqa: F811
    a = make('done "x"\n')
    a.goal, a.goal_state = "win the test", STOPPED
    a.run("scroll down to the sessions and")
    prompt = a.model.asked[0][0]
    assert "\nGoal:" not in prompt and "Over, not part of the task: win the test" in prompt


HALTS = ["Wait.", "Wait, wait!", "Don't do it.", "Dont do that", "No, don't do it!", "Hold on.", "Hold on a second.", "Wait, stop!", "Okay, wait. Don't do it.", "Stop!", "No, stop it now"]


@pytest.mark.parametrize("said", HALTS)
def test_wait_and_do_not_do_it_end_what_runs_at_once(app, said):
    assert means_halt(said)
    app.stops, app.asides, app.opening = 0, 0, ""
    taken = SimpleNamespace(taken=False)
    app._heard(said, False, taken)                          # with the first draft of the words, not the exact ones a second later
    assert taken.taken and app.agent.hands.reason in ("you said stop", "you said no") and app.jobs.empty()


@pytest.mark.parametrize("said", ["Wait for the download.", "Wait until it is done", "Don't click that.", "Don't stop.", "Don't wait", "Do not stop now", "Don't cancel it", "Don't do the first one", "Hold on to the left key", "Wait, use the other one.", "What", ""])
def test_more_than_wait_is_an_instruction(said):
    assert not means_halt(said)


def test_wait_is_a_stop_only_while_something_runs(app):
    app.busy = False
    assert not app._halts("wait")
    app.busy, app.waiting = True, "ask"                     # it answers a question then
    assert not app._halts("wait")
