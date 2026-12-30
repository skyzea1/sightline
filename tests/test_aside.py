"""Words that can be seen to while a task goes on must not stop it. Everything else still does, at once."""
import time
from types import SimpleNamespace

import pytest

from test_follow import app  # noqa: F401 - app is a fixture
from test_goal import make  # noqa: F401 - make is a fixture
from sightline.agent import NEW_WORDS, beside
from sightline.runner import Result
from sightline.voice import voice_wish

KEEP = "Keep playing the game, and on the screen write how can you play this quick"


@pytest.mark.parametrize("question", ["I asked, are you listening?", "Yo, are you listening?", "Yo, are you fucking listening?"])
def test_listening_check_is_local_even_while_busy(app, question):
    app.ear = SimpleNamespace(on=True)
    replies = []
    app._tell = replies.append
    app.submit(question, spoken=True)
    assert replies == ["Yes, I'm listening."]
    assert app.jobs.empty() and not app.agent.hands.reason


@pytest.mark.parametrize("said", [KEEP, "Don't stop playing the game. Just write on the screen how you play this fast", "keep going", "What time is it?", "Show me what you did so far"])
def test_worth_asking(said):
    assert beside(said)


@pytest.mark.parametrize("said", ["No, the other one", "Close Brave.", "Play the game.", "Now click retry please", "Faster!", "Show me the settings of the game", "Play it. Why are you not playing?",
                                  "Why the hell did you close it?", "Continue, but also open Notepad when you are done", "Don't stop, but use the other window"])
def test_the_rest_does_not_wait_for_an_answer(said):
    assert not beside(said)


def side(make, reply):  # noqa: F811
    a, notes, told = make(reply), [], []
    a.out, a.log = SimpleNamespace(history=[]), None
    a.runner.note = lambda text, colour, size: notes.append((text, colour))
    a.say = told.append
    return a, notes, told


def test_it_writes_and_the_task_is_not_touched(make):  # noqa: F811
    a, notes, told = side(make, 'write "I watch the rings" blue\ndone "It is on your screen."\n')
    assert a.aside(KEEP, "play the game")
    assert notes == [("I watch the rings", "blue")] and told == ["It is on your screen."]
    assert not a.hands.reason and "already seen to" in a.out.history[0]
    assert "play the game" in a.model.asked[0][0] and KEEP in a.model.asked[0][0]


@pytest.mark.parametrize("reply, seen_to", [("continue\n", True), ("ignore\n", True), ("task\n", False), ("task draw a circle\n", False), ("", False), ('click "Retry"\n', False)])
def test_what_the_model_may_answer(make, reply, seen_to):  # noqa: F811
    a, notes, told = side(make, reply)
    a.runner.run = lambda action: pytest.fail("the side may not act")
    assert a.aside("keep going", "play the game") is seen_to and not notes and not told


def test_a_list_behind_continue_is_still_shown(make):  # noqa: F811
    a, _, told = side(make, 'continue\nshow "1. Pasta\n2. Eggs"\ndone "Here they are."\n')
    shown = []
    a.write_out = shown.append
    assert a.aside("Keep doing it and show me two easy dinners", "play") and shown == ["1. Pasta\n2. Eggs"] and told == ["Here they are."]


def test_nothing_is_written_after_a_stop(make):  # noqa: F811
    a, notes, told = side(make, 'write "x"\ndone "y"\n')
    assert a.aside(KEEP, "play", lambda: False) and not notes and not told


def wait_for(check):
    end = time.perf_counter() + 3
    while not check() and time.perf_counter() < end:
        time.sleep(0.005)
    assert check()


@pytest.fixture
def busy_app(app):  # noqa: F811
    app.ui = SimpleNamespace(put=lambda f: f())
    app.agent.hands.reason = ""
    return app


def test_a_side_request_does_not_stop_the_game(busy_app):
    asked = []
    busy_app.agent.aside = lambda *x: asked.append(x) or True
    busy_app.submit(KEEP, spoken=True)
    wait_for(lambda: asked)
    time.sleep(0.05)
    assert asked[0][:2] == (KEEP, "play the test") and not busy_app.agent.hands.reason and busy_app.jobs.empty()


@pytest.mark.parametrize("breaks", [False, True])
def test_words_about_the_task_still_interrupt_it(busy_app, breaks):
    busy_app.agent.aside = lambda *x: 1 / 0 if breaks else False
    busy_app.submit("What does it say there?", spoken=True)
    wait_for(lambda: not busy_app.jobs.empty())
    assert busy_app.agent.hands.reason == NEW_WORDS and busy_app.jobs.get_nowait()[:2] == ("What does it say there?", "play the test")


def test_a_stop_ends_what_is_thought_about_on_the_side(busy_app):
    go = []

    def slow(*x):
        wait_for(lambda: go)
        return False
    busy_app.agent.aside = slow
    busy_app.submit("What does it say there?", spoken=True)
    busy_app.submit("Stop.", spoken=True)
    go.append(1)
    time.sleep(0.1)
    assert busy_app.jobs.empty() and busy_app.agent.hands.reason == "you said stop"


def by_sight(make, *replies):  # noqa: F811
    a, done = make(*replies), []

    def run(action):
        done.append(action.raw)
        return Result("weak", "the picture changed", after="picture") if action.verb == "click" else Result("weak", "played 90 notes", look=True)
    a.runner.run = run
    return a, done


def test_a_song_starts_right_behind_the_click(make):  # noqa: F811
    a, done = by_sight(make, 'click "Retry"\nrhythm rings z x\n', 'done "Played."\n', 'done "Played."\n')
    a.run("retry and play")
    assert done == ['click "Retry"', "rhythm rings z x"]


def test_nothing_else_follows_a_click_by_sight(make):  # noqa: F811
    a, done = by_sight(make, 'click "Retry"\nclick 100,200\nrhythm rings z x\n', 'done "ok"\n', 'done "ok"\n')
    a.run("retry and play")
    assert done == ['click "Retry"'] and "right after that" in a.model.asked[1][0]


# --- "mute yourself" ----------------------------------------------------------------------------
@pytest.mark.parametrize("said, wish, rest", [
    ("Please don't talk. Mute yourself, please.", False, ""), ("Mute yourself.", False, ""), ("Okay, shut up!", False, ""), ("Can you please be quiet?", False, ""),
    ("Stop talking.", False, ""), ("Unmute yourself.", True, ""), ("You can talk again.", True, ""), ("Speak again, please", True, ""),
    ("Mute yourself and open Notepad.", False, "open Notepad."), ("Keep playing the game, and mute yourself.", False, "Keep playing the game,"),
    ("Mute the video.", None, None), ("Mute", None, None), ("Don't talk to the bank yet.", None, None), ("Speak to me about dogs", None, None), ("Stop.", None, None)])
def test_what_is_a_wish_about_its_voice(said, wish, rest):
    assert voice_wish(said) == (wish, said if wish is None else rest)


@pytest.mark.parametrize("waiting", ["", "confirm", "ask"])
def test_it_mutes_itself_without_a_word_and_without_stopping(busy_app, waiting):
    spoken, saved, hushed = [], [], []
    app = busy_app
    app.speaker, app.waiting, app.hint = True, waiting, ""
    app.mouth = SimpleNamespace(enabled=True, hush=lambda: hushed.append(1), prepare=lambda: None, say=lambda *x: spoken.append(x))
    app._save, app._show_status, app._announce = lambda **k: saved.append(k), lambda: None, lambda *x: spoken.append(x)
    app.submit("Please don't talk. Mute yourself, please.", spoken=True)
    assert not app.speaker and not app.mouth.enabled and hushed and saved == [{"speaker": False}]
    assert not spoken and not app.agent.hands.reason and app.jobs.empty() and app.waiting == waiting
    app.submit("Unmute yourself.", spoken=True)
    assert app.speaker and app.mouth.enabled and app.jobs.empty()
