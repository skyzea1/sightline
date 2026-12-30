"""First-run dispatch uses a confirmed request, with no saved song or model plan."""
from dataclasses import replace

import pytest

from test_follow import app  # noqa: F401
from test_goal import control, make  # noqa: F401
from sightline import webosu
from sightline.result import Result


def game(make):
    agent = make('done "The results are visible."\n', controls=[control(1, "document", "wosu!")])
    scene = agent.runner.look()
    scene.window = replace(scene.window, title="wosu! - Brave")
    agent.runner.watch.check = lambda *args: ""
    return agent, scene


@pytest.mark.parametrize("words", [
    "I want you to play this game for me.", "Play this one.", "Play osu!",
    "Please play the web osu! game.", "Can you play this song from the first note?",
])
def test_plays_before_any_model_call(make, words):
    agent, scene = game(make)
    actions = []

    def run(action):
        assert not agent.model.asked
        actions.append(action.words)
        return Result("weak", "attempted some notes", look=True)

    agent.runner.run = run
    result = agent.run(words)
    assert actions == [("rings", "z", "x")]
    assert result.calls == 1 and agent.model.asked[0][1]
    assert "attempted some notes" in agent.model.asked[0][0]


def test_confirmed_voice_can_correct_a_draft_before_start(make):
    agent, _ = game(make)
    sequence = []
    def exact():
        sequence.append("confirmed")
        return "I want you to play this game for me."
    def play(action):
        sequence.append(action.verb)
        return Result("weak", "check results")
    agent.runner.run = play
    agent.run("I want you to click the game", exact=exact)
    assert sequence == ["confirmed", "rhythm"]


@pytest.mark.parametrize("words", ["Don't play.", "How do you play osu?", "Play osu!mania",
                                   "Retry and play again", "Watch me play", "Play without keys"])
def test_other_requests_stay_with_the_model(make, words):
    agent, _ = game(make)
    agent.runner.run = lambda action: pytest.fail("unexpected input")
    agent.run("play osu", exact=lambda: words)


def test_not_a_background_tab_or_address_bar(make):
    agent, scene = game(make)
    scene.controls.append(replace(control(2, "edit", "Address"), focused=True))
    assert not webosu.active(scene)
    scene.controls.pop()
    scene.window = replace(scene.window, title="How to play wosu! - Brave")
    assert not webosu.active(scene)


def test_menu_is_checked_before_play(make):
    agent, scene = game(make)
    scene.controls.append(control(2, "button", "Resume"))
    agent.runner.run = lambda action: pytest.fail("no input until a menu choice")
    agent.run("Play this game")
    assert "immediately in the same reply" in agent.model.asked[0][0]


def test_start_time_question_keeps_song_running(app):
    app.agent.rhythm_delay = 0.4
    answers = []
    app._tell = answers.append
    app.submit("I mean, don't stop playing. Why did you stop playing so late? "
               "I mean, why did you start playing so late?", spoken=True)
    assert answers and "0.4 seconds" in answers[0]
    assert app.jobs.empty() and not app.agent.hands.reason
    app.submit("Stop playing.", spoken=True)
    assert app.agent.hands.reason
