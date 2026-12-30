"""Words that were not meant for Sightline change nothing."""
import pytest

from test_goal import make  # noqa: F401 - make is a fixture
from sightline.agent import NOT_MEANT


def test_overheard_words_do_nothing_and_are_forgotten(make):  # noqa: F811
    a, ignored = make("ignore\n"), []
    a.on_ignore = ignored.append
    a.goal, a.goal_state = "win", "not finished"
    out = a.run("you can delete as many as you want, he said", spoken=True)
    assert (out.answer, out.actions, out.calls) == (NOT_MEANT, 0, 1)
    assert not a.chat and ignored == [""] and a.goal_state == "not finished" and not str(a.runner.allowed)


def test_the_task_that_was_interrupted_goes_on(make):  # noqa: F811
    a = make("ignore\n", 'click "Button 1"\ndone "Finished."\n', 'done "Finished."\n')
    out = a.run("dinner is ready", during="fill in the form", spoken=True)
    assert out.status == "done" and a.chat[-1].task == "fill in the form"
    assert "Task: fill in the form" in a.model.asked[1][0] and "dinner" not in a.model.asked[1][0]


def test_typed_words_are_always_for_sightline(make):  # noqa: F811
    a = make("ignore\n", 'done "Hello."\n')
    assert a.run("dinner is ready").status == "done" and "it is for you" in a.model.asked[1][0]


def test_a_draft_that_is_overheard(make):  # noqa: F811
    a = make("ignore\n")
    assert a.run("dinner is ready", exact=lambda: "Dinner is ready.").answer == NOT_MEANT and not a.chat


def test_its_name_is_never_ignored(make):  # noqa: F811
    a = make("ignore\n", 'done "About 800 dollars."\n')
    assert a.run("Sight Line, how much is a laptop?", spoken=True).status == "done"


@pytest.mark.parametrize("said", [
    "Enter everything in small. Blue Bay 42.",
    "Enter B-L-U-E-4-2, everything at small letter.",
    "Here enter Blue 42, small letters, B-L-U-E.",
    "Type B-L-U-E-4-2.",
    "Yo, enter Blue42 in lowercase.",
])
def test_final_spelled_or_lowercase_dictation_cannot_be_discarded_as_background(make, said):
    a = make("ignore\n", "ignore\n", 'type "blue42"\n', 'done "Typed."\n')
    actions = []
    run = a.runner.run

    def record(action):
        actions.append(action.raw)
        return run(action)

    a.runner.run = record
    out = a.run("An unrelated draft.", exact=lambda: said)
    assert out.status == "done" and actions == ['type "blue42"']
    assert "Do not ignore it" in a.model.asked[1][0]


@pytest.mark.parametrize("said", [
    "He said enter everything in lowercase.", "Enter the competition today.", "We need small letters.",
    "Click the link below to subscribe.", "She asked me to open the settings.",
])
def test_mentions_of_dictation_can_still_be_background(make, said):
    a = make("ignore\n")
    assert a.run(said, spoken=True).answer == NOT_MEANT


@pytest.mark.parametrize("said", [
    "Scroll down.", "Click the address bar.", "Here enter example42.", "Paste this in my notes.",
    "Export the last 30 days as Excel.", "Summarize this page.", "Yo, what time is it?",
    "Find the invoice from March.", "Create a new folder.", "Can you organize these documents?",
])
def test_commands_and_questions_need_no_wake_word(make, said):
    a = make("ignore\n", 'done "Okay."\n')
    out = a.run(said, spoken=True)
    assert out.status == "done" and out.answer == "Okay."
    assert "Do not ignore it" in a.model.asked[0][0]
