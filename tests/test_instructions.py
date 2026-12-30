"""Replay corrections and deliberately bad plans without touching the user's desktop."""
import json
import time
from types import SimpleNamespace

import httpx
import numpy as np
import pytest

from test_follow import app  # noqa: F401
from test_goal import control, make  # noqa: F401
from sightline import models
from sightline.agent import NEW_WORDS, STOPPED, beside
from sightline.eyes import Scene, Screen
from sightline.instructions import Instructions
from sightline.result import Result, Unseen
from sightline.runner import View
from sightline.script import BadLine, parse


def record(agent, result=None):
    ran = []
    agent.runner.run = lambda a: ran.append(a.raw) or result or Result("ok", "verified", proves=True)
    return ran


@pytest.mark.parametrize("request_text", ["Quit this level.", "Not this one. Go back.", "Go back, quit."])
def test_quitting_cannot_resume_play(make, request_text):
    a = make('press esc\nlook\n', 'ignore\n', 'goal "play again"\nclick "Retry"\nrhythm rings z x\n',
             'click "Quit"\n', 'rhythm rings z x\n', 'done "Back at the menu."\n')
    a.goal, a.goal_state, a.todo = "win", "not finished", [("finish the level", False)]
    ran = record(a)
    out = a.run(request_text, during="play this level", spoken=True)
    assert ran == ["press esc", 'click "Quit"']
    assert out.status == "done" and a.chat[-1].task == request_text
    assert a.goal_state == STOPPED and not a.todo
    assert all("Interrupted request:" not in prompt and "\nGoal:" not in prompt for prompt, _, _ in a.model.asked)


def test_ignore_is_only_an_initial_decision(make):
    a = make('click #1\nlook\n', 'ignore\n', 'done "Opened."\n')
    out = a.run("start the exercise", during="review yesterday's exercise", spoken=True)
    assert out.status == "done" and a.chat[-1].task == "start the exercise"
    assert "it is for you" in a.model.asked[-1][0]


def test_an_explicit_spoken_request_cannot_be_ignored(make):
    a = make('ignore\n', 'click "Next"\ndone "Opened."\n')
    ran = record(a)
    assert a.run("Can you click Next?", spoken=True).status == "done"
    assert ran == ['click "Next"']


def test_quitting_a_level_keeps_the_app_open(make):
    a = make('close\n', 'press alt+f4\n', 'click "Exit to desktop"\n', 'click "Back"\ndone "Back."\n')
    ran = record(a)
    assert a.run("Quit this level").status == "done" and ran == ['click "Back"']
    assert "close" not in Instructions.read("Quit the game").limits


def test_correction_keeps_previous_limit_and_cannot_be_ignored(make):
    a = make('ignore\n', 'press ctrl+f\n', 'type "hardest"\n', 'click #1\n', 'click "Difficulty"\ndone "Sorted."\n',
             controls=[control(1, "edit", "Search")])
    ran = record(a)
    words = "Now you are searching at the top."
    out = a.run(words, during="Don't search for anything. Look for the toughest level.", spoken=True)
    assert out.status == "done" and ran == ['click "Difficulty"']
    assert a.model.thought[0] and 'Do not search' in a.model.asked[0][0]
    prompt = a.model.asked[0][0]
    assert f'mistake before the steps below: "{words}"' in prompt
    assert 'Current user request: "Don\'t search for anything. Look for the toughest level."' in prompt
    assert not Instructions.read("Now search for Paris", "Don't search.").limits


def test_after_sorting_the_question_survives_and_the_result_is_reported(make):
    a = make('click #2\nlook\n', 'done "Expert is hardest at 5.8 stars."\n',
             controls=[control(1, "edit", "Search"), control(2, "button", "Sort by difficulty"),
                       control(3, "button", "Easy 1.1"), control(4, "button", "Expert 5.8")])

    def sort(action):
        assert action.raw == "click #2"
        a.runner.seen.controls[2:] = [control(3, "button", "Expert 5.8"), control(4, "button", "Easy 1.1")]
        return Result("ok", "sorted from hardest to easiest", after="list")

    a.runner.run = sort
    out = a.run("Now you are searching at the top.", during="Find the hardest level. Don't search.", spoken=True)
    assert (out.status, out.actions, out.answer) == ("done", 1, "Expert is hardest at 5.8 stars.")
    prompt = a.model.asked[-1][0]
    assert '#3 button "Expert 5.8"' in prompt and "sorted from hardest" in prompt
    assert "Current user request: \"Find the hardest level. Don't search.\"" in prompt and "finish now" in prompt


def test_a_follow_up_command_is_not_just_an_observation(make):
    a = make('click "Close"\nlook\n', 'done "Closed."\n')
    words = "You are clicking the wrong one. Close this panel instead."
    a.run(words, during="Select the blue icon.")
    assert f'Current user request: "{words}"' in a.model.asked[0][0]


def test_changing_a_hover_target_does_not_authorize_a_click(make):
    a = make('click "Blue"\n', 'hover "Blue"\ndone "Here."\n')
    ran = record(a)
    out = a.run("No, the blue one.", during="Just hover over the red button. ... The green one.")
    assert out.status == "done" and ran == ['hover "Blue"']
    assert not Instructions.read("No, click it instead.", "Hover here").mode


def test_only_show_me_overrides_the_previous_plan(make):
    a = make('click "Send"\n', 'mark #1 "Send"\ndone "Here."\n')
    a.goal, a.goal_state, a.todo = "Send it", "not finished", [("send", False)]
    ran = record(a)
    out = a.run("Just show me where to click. Don't click.", during="Send it.")
    assert out.status == "done" and ran == ['mark #1 "Send"'] and not a.todo and a.goal_state == STOPPED


@pytest.mark.parametrize("words,wrong,right", [
    ("Where is the Save button?", 'click "Save"', 'mark #1 "Save"'),
    ("Show me how to send it", "press enter", 'mark #1 "Send"'),
    ("Just hover over the red arrow", "doubleclick #2", "hover #2"),
    ("Don't click anything. Point at it.", "click #2", 'mark #2 "Here"'),
    ("Don't restart, continue.", 'click "Try again"', 'click "Continue"'),
    ("Keep going without reloading", "press ctrl+r", "scroll down 1"),
    ("Please don't search for anything", 'open "https://example.com/search?q=abc"', 'click "Menu"'),
    ("Type hello but don't press Enter.", r'type "hello\n"', 'type "hello"'),
    ("Type hello without pressing enter", "press enter", 'type "hello"'),
    ("Draft a reply but don't send it", "press ctrl+enter", 'type "Hello"'),
    ("Don't start it yet. What do I do here?", 'click "Start test"', 'mark #2 "Here"'),
    ("Don't type in that box", 'set #1 "wrong"', 'mark #1 "Empty"'),
    ("How do I open a tab and search?", 'press ctrl+t', 'mark #2 "New tab"'),
    ("Show me how to open a tab and search.", 'press ctrl+t', 'mark #2 "New tab"'),
    ("Type exactly 'John  Doe' and don't press Enter.", 'type "John Doe"', 'type "John  Doe"'),
    ("Write an email but don't send it.", r'type "Hello\n"', 'type "Hello"'),
])
def test_bad_plan_is_discarded_before_input(make, words, wrong, right):
    a = make(f'{wrong}\nclick "Should not run"\n', f'{right}\ndone "Ready."\n')
    ran = record(a)
    out = a.run(words)
    assert ran == [right] and out.status == "done" and "Not executed" in a.model.asked[1][0]


def test_exact_text_preserves_spaces_and_ignores_quoted_directions(make):
    words = 'Type exactly "Don’t search  A+B!"'
    a = make('type "wrong"\n', 'type "Don’t search  A+B!"\ntype "Don’t search  A+B!"\n', 'done "Typed."\n')
    ran = record(a)
    assert a.run(words).status == "done" and ran == ['type "Don’t search  A+B!"']
    assert not a.runner.instructions.limits


def test_a_claim_cannot_replace_exact_typing(make):
    a = make('done "Typed."\n', 'done "All done."\n')
    out = a.run('Type exactly "ABC!"')
    assert out.status == "failed" and not out.actions


def test_earlier_limits_survive_an_answer_and_a_later_explicit_change():
    guide = Instructions.read("Show me where to click, don't type.")
    assert guide.clarified("The red one").mode == "guide"
    assert guide.clarified("The red one").limits == {"type"}
    assert Instructions.read("Faster", "Don't search ... Search for apples.").limits == set()
    assert not Instructions.read("Don't stop playing").limits
    assert not Instructions.read('Type "hello" and then type "bye"').literal


def test_do_not_send_blocks_enter_before_a_permission_prompt(make):
    r = make().runner
    r.instructions = Instructions.read("Draft a message but don't send it.")
    scene = Scene(SimpleNamespace(title="Mail", exe="mail.exe", cls="editor"), [])
    from sightline.result import Miss
    with pytest.raises(Miss, match="not to send"):
        r._guard_enter(scene)


def test_a_typed_side_question_is_never_overheard(make):
    a = make("ignore\n")
    a.out, a.log = SimpleNamespace(history=[]), None
    assert not a.aside("What time is it?", "select a row", spoken_input=False)


def test_draft_with_wrong_case_or_punctuation_must_be_replanned(make):
    a = make('type "a b"\n', 'type "A-B"\ndone "Typed."\n')
    ran = record(a)
    a.run('type "a b"', exact=lambda: 'Type "A-B"')
    assert ran == ['type "A-B"']


def test_interruption_while_waiting_for_transcription_cancels_first_line(make):
    a = make('click "Bad"\n')
    ran = record(a)

    def exact():
        a.hands.reason = NEW_WORDS
        return "use this button"

    assert a.run("use this button", exact=exact).answer == NEW_WORDS
    assert not ran


def test_clarification_counts_as_user_direction(make):
    a = make('ask "What text?"\n', 'press enter\n', 'type "Mango"\ndone "Typed."\n', ask=lambda _: "Mango, don't press Enter.")
    ran = record(a)
    assert a.run("Fill in the field").status == "done" and ran == ['type "Mango"']
    assert "Mango, don't press Enter" in a.model.asked[-1][0]


def test_missing_value_for_a_goal_is_asked_before_acting(make):
    questions = []
    a = make('goal "Fill in the form"\nask "Your town?"\n', 'type "Leeds"\ndone "Filled."\n', 'done "Filled."\n',
             ask=lambda q: questions.append(q) or "Leeds")
    ran = record(a)
    assert a.run("Fill in the form").status == "done"
    assert questions == ["Your town?"] and ran == ['type "Leeds"']


def test_unfinished_steps_never_report_success(make):
    a = make('todo "First" "Second"\nfinished 1\ndone "Done."\n', 'done "Done."\n', 'done "Done."\n')
    out = a.run("Do both.")
    assert out.status == "failed" and "Second" in out.answer


def test_opening_a_window_does_not_prove_a_compound_task(make):
    a = make('open "Editor"\ndone "Done."\n', 'type "Hello"\n', 'done "Typed."\n')
    ran = record(a)
    out = a.run("Open Editor and type Hello")
    assert ran == ['open "Editor"', 'type "Hello"'] and out.calls == 3
    assert "nothing had proven it" in a.model.asked[1][0]


def test_weak_coordinate_guesses_across_turns_require_another_method(make):
    a = make("click 500,500\n", "click 510,480\n", "click 490,500\n", 'click "Settings"\n', 'done "Opened."\n',
             controls=[control(1, "button", "Close")])
    ran = record(a, Result("weak", "picture changed", after="picture"))
    a.run("get to settings")
    assert ran == ["click 500,500", "click 510,480", 'click "Settings"']
    assert a.model.thought[2] and "position guesses" in a.model.asked[3][0]


def test_user_input_drops_an_in_flight_plan_even_if_it_would_say_done(make):
    a = make()
    ran = record(a)

    def stream(*args, **kwargs):
        a.hands.meddled = True
        yield 'click "panel"\n'
        a.hands.meddled = True
        yield 'done "All finished"\n'

    old = a.runner.look
    looks = []

    def look():
        looks.append(1)
        a.hands.meddled = False
        if len(looks) > 1:
            a.model.stream = lambda *args, **kwargs: (x for x in ['done "Rechecked."\n'])
        return old()
    a.model.stream, a.runner.look = stream, look
    assert a.run("look over here").answer == "Rechecked." and len(looks) == 2 and not ran


def test_partial_correction_stops_before_final_words_and_keeps_context(app):
    app.ui = SimpleNamespace(put=lambda callback: callback())
    assert not app._peeked("Don't stop playing", False)
    assert not app._peeked("Stop", False)
    assert app._peeked("No, not this one.", False)
    assert app.agent.hands.reason == NEW_WORDS and app.jobs.empty()
    app.busy = False
    app.submit("Not this one. Use the next item.", spoken=True)
    assert app.jobs.get_nowait()[:2] == ("Not this one. Use the next item.", "play the test")
    assert not app.interrupted


def test_typed_correction_wins_over_a_late_voice_result(app):
    import queue
    app.ui = queue.Queue()
    app._heard("Press Enter", False, SimpleNamespace(take=lambda quiet, complete: "Press Enter"))
    deliver = app.ui.get(timeout=2)
    app.submit("Don't press Enter. Leave it there.")
    deliver()
    assert app.jobs.get_nowait()[0] == "Don't press Enter. Leave it there." and app.jobs.empty()


@pytest.mark.parametrize("word", ["Wrong!", "Back.", "Faster", "Slower"])
def test_single_word_corrections_interrupt(app, word):
    app.submit(word, spoken=True)
    assert app.jobs.get_nowait()[:2] == (word, "play the test")


def test_spoken_stop_is_not_an_answer_to_a_question(app):
    import queue
    app.waiting, app.answers = "ask", queue.Queue()
    app.submit("Stop", spoken=True)
    assert app.agent.hands.reason == "you said stop" and app.answers.get_nowait() is None
    assert not beside("Why are you searching? Don't search.")


def test_stale_targets_are_rejected_across_pages(make):
    r = make().runner
    before = r.look()
    now = Scene(SimpleNamespace(hwnd=1, title="Another page"), before.controls)
    r.eyes.scene = lambda: now
    r.view = View((0, 0, 1600, 900), (1600, 900), "px")
    with pytest.raises(Unseen):
        r._place(parse("click 100,100").target)
    with pytest.raises(Unseen):
        r._relocate(now, 1)
    r.eyes.scene = lambda: before
    with pytest.raises(Unseen):
        r._place(parse("click 100,950").target)


def test_model_capture_refreshes_a_cached_frame(monkeypatch):
    monkeypatch.setattr("sightline.eyes.MAC", False)
    s = Screen.__new__(Screen)
    s._cam, s.covered = SimpleNamespace(grab=lambda: None), lambda: []
    s._last, s.count, s.captured, s._origin = np.zeros((8, 8, 3), np.uint8), 1, 0, (0, 0)
    s._mss = SimpleNamespace(monitors=[{"left": 0, "top": 0}], grab=lambda rect: np.full((8, 8, 4), 255, np.uint8))
    assert not s.crop((0, 0, 8, 8))[0].any() and s.count == 1
    assert s.crop((0, 0, 8, 8), fresh=True)[0].all() and s.count == 2 and s.captured > 0


def test_feedback_uses_one_timebase_and_pointer_scale(make):
    a = make('press esc\nlook\n', 'done "Checked."\n')
    s = a.eyes.screen
    s.pointer, s.count, s.captured = (800, 225), 42, time.perf_counter() + 0.2
    a.model.swap = True
    a.run("look here")
    prompt = a.model.asked[1][0]
    assert "press esc  -> ok at +" in prompt and "frame 42 at +" in prompt and "pointer at 250,500" in prompt


@pytest.mark.parametrize("line", ['open "Bro', 'close "Unsaved', 'type #1 "unfin', 'click #1 and click #2',
                                  'click "OK" press enter', 'type #1 "hello" press enter', 'type "hello" press enter',
                                  'close "Editor" and open "Browser"', 'say', 'show ""'])
def test_bad_lines_fail_before_dispatch(line):
    with pytest.raises(BadLine):
        parse(line)


@pytest.mark.parametrize("ending", ["length", "max_tokens", ""])
def test_stream_cutoff_discards_partial_tail_without_replaying_input(make, monkeypatch, ending):
    monkeypatch.setitem(models.CONFIG, "OPENROUTER_API_KEY", "test")
    model = models.Model("openrouter:test", "none")
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        first = len(requests) == 1
        content = 'click #1\npress ent' if first else 'done "Rechecked."'
        chunk = {"choices": [{"delta": {"content": content}, "finish_reason": ending if first else "stop"}]}
        return httpx.Response(200, text="data: " + json.dumps(chunk) + "\n\n")

    model.close()
    model.http = httpx.Client(transport=httpx.MockTransport(handle))
    a = make()
    a.use(model)
    ran = record(a)
    try:
        out = a.run("select the first item")
    finally:
        model.close()
    assert ran == ["click #1"] and out.answer == "Rechecked." and len(requests) == 2
    assert "Only the recorded steps ran" in requests[1]["messages"][1]["content"]
