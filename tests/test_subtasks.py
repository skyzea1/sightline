"""Several things to do at once, and answers in writing."""
import pytest

from test_goal import make  # noqa: F401 - make is a fixture
from sightline.agent import wants_answer
from sightline.runner import Result
from sightline.script import BadLine, parse, whole


def test_a_text_over_several_lines_stays_whole():
    got = list(whole(iter(['click "A"', 'show "Things:', '- one, "good"', "- two", 'Open doors"', "finished 2", 'done "Here."'])))
    assert got == ['click "A"', 'show "Things:\\n- one, "good"\\n- two\\nOpen doors"', "finished 2", 'done "Here."']
    assert list(whole(iter(['say "one"', 'show "two"', "click #3"]))) == ['say "one"', 'show "two"', "click #3"] and list(whole(iter(['show "x', "y"]))) == ['show "x\\ny"']
    assert parse(list(whole(iter(['show "Things:', "- one", 'two"'])))[0]).text == "Things:\n- one\ntwo"
    assert parse('show "He said "hi"\\nand left"').text == 'He said "hi"\nand left'


def test_the_words_for_it():
    assert parse('todo "export users" "export menus, CSV"').words == ("export users", "export menus, CSV")
    assert parse("finished 1 3").words == ("1", "3") and parse('show "one\\ntwo"').text == "one\ntwo"
    with pytest.raises(BadLine):
        parse("finished")


def test_done_waits_for_every_subtask(make):  # noqa: F811
    a = make('todo "one" "two"\nclick "Button 1"\nfinished 1\ndone "Both."\n', 'click "Button 2"\nfinished 2\ndone "Both."\n', 'done "Both."\n')
    a.runner.run = lambda action: Result("ok", "fine", proves=True)
    out = a.run("do one and two")
    assert out.status == "done" and out.actions == 2 and a.todo == [("one", True), ("two", True)]
    assert "still open: two" in a.model.asked[1][0] and "1. [finished] one\n2. [open] two" in a.model.asked[1][0]


def test_the_list_lives_on_when_more_is_said_and_ends_with_the_task(make):  # noqa: F811
    a = make('todo "one" "two" "three"\nfinished 2 3\ndone "All."\n', 'done "Hi."\n')
    a.todo = [("one", True), ("two", False)]
    out = a.run("also do three", during="do one and two")
    assert out.status == "done" and "1. [finished] one" in a.model.asked[0][0] and all(over for _, over in a.todo)
    a.run("something else")
    assert not a.todo and "Your subtasks" not in a.model.asked[-1][0]


def test_a_subtask_that_cannot_be_done_does_not_hold_it_for_ever(make):  # noqa: F811
    a = make('todo "one" "two"\ndone "Only one works."\n', 'done "Only one works."\n', 'done "Only one works."\n')
    assert a.run("do one and two").answer == "Only one works." and len(a.model.asked) == 3


def test_text_is_written_in_full_and_once(make):  # noqa: F811
    wrote, text = [], "Files:\\n" + "\\n".join(f"{n}. file {n}.pdf" for n in range(40))
    a = make(f'show "{text}"\nshow "{text}"\ndone "Here is the list."\n')
    a.write_out = wrote.append
    out = a.run("list the files in this folder")
    assert out.texts == wrote and len(wrote) == 1 and wrote[0].count("\n") == 40 and out.answer == "Here is the list."


def test_text_is_not_written_before_the_outcome_is_seen(make):  # noqa: F811
    a = make('click "Button 1"\nshow "guess.xls"\ndone "ok"\n', 'show "real.xls"\ndone "Here."\n')
    a.write_out = lambda text: None
    out = a.run("export it and give me the file name")
    assert out.texts == ["real.xls"] and out.status == "done" and "had seen what the steps" in a.model.asked[1][0]


@pytest.mark.parametrize("task", ["give me a summary of this article", "list the files in this folder", "write me a short summary here in the chat", "reply in text with the title",
                                  "output the names of all open windows", "open the weather page and give me the temperature", "give me the text output of the terminal"])
def test_who_asks_for_words_gets_them_in_writing(task):
    assert wants_answer(task)


@pytest.mark.parametrize("task", ['write "tell me more" in the chat box', "type hello in the text field", "open the list", "save it as text file", "send the summary to my notes"])
def test_but_an_action_stays_one(task):
    assert not wants_answer(task)
