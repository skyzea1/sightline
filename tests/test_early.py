"""An app opens while the user is still speaking, and the stop button ends everything but Sightline."""
import queue
import time
from types import SimpleNamespace

import numpy as np
import pytest

from test_goal import make  # noqa: F401 - make is a fixture
from test_quick import LOUD, QUIET, ear_with
from sightline import agent as agent_module
from sightline.agent import Opened, early_motion, opens_first
from sightline.app import FORGET, App, Early
from sightline.runner import Apps, Result
from sightline.voice import Sentence


@pytest.mark.parametrize("said, paused, app", [
    ("Open brave and set", False, "brave"), ("Open calculator, then edit.", False, "calculator"), ("Okay, can you open Notepad and wri", False, "Notepad"),
    ("Open Brave. Search for", False, "Brave"), ("Open Brave", False, ""), ("Open note", False, ""), ("Open Brave.", True, "Brave"),
    ("Please open Spotify", True, "Spotify"), ("Don't open Brave and", True, ""), ("How do I open Brave and", True, ""), ("Close Brave and", True, ""),
    ("Open it and", True, ""), ("Search for mango and open Brave", True, ""), ("", True, "")])
def test_only_a_request_that_begins_with_opening_something(said, paused, app):
    assert opens_first(said, paused) == app


def test_an_app_by_its_exact_name(monkeypatch):
    monkeypatch.setattr(Apps, "_load", lambda self: self._ready.set())
    apps = Apps()
    apps._apps = {"Chrome Remote Desktop": "a", "Google Chrome": "b", "Brave": "c", "Microsoft Store": "d"}
    assert [apps.exact(x) for x in ("chrome", "brave", "store", "bra", "microsoft", "")] == ["Google Chrome", "Brave", "Microsoft Store", "", "", ""]
    assert apps.find("Chrome") == ("Google Chrome", "b") and apps.find("remote desktop") == ("Chrome Remote Desktop", "a")


# --- the ear ---------------------------------------------------------------------------------
def whole(text):
    return type("Whole", (), {"model": "whole", "problem": "", "warm": lambda self: None, "__call__": lambda self, sound, names=(), wanted=None: text})()


def test_the_words_so_far_come_while_the_user_speaks(monkeypatch):
    ear, got, _, _ = ear_with(whole("Open Brave and search for mango."), monkeypatch)
    seen = []
    ear.quick = lambda sound, names, wanted: "Open Brave and"
    ear.peeked = lambda text, paused: seen.append((text, paused, len(got))) or True
    ear.feed(np.concatenate([LOUD(1.5), QUIET(1.0)]))
    assert seen == [("Open Brave and", False, 0)]            # before the sentence was over, and only once
    assert got[0].take(1) == "Open Brave and search for mango."


def test_a_short_pause_is_told(monkeypatch):
    ear, got, _, _ = ear_with(whole("Open Brave."), monkeypatch)
    seen = []
    ear.quick = lambda sound, names, wanted: "Open Brave"
    ear.peeked = lambda text, paused: seen.append((paused, len(got))) and False
    ear.feed(np.concatenate([LOUD(0.5), QUIET(0.4)]))
    assert (True, 0) in seen


def test_its_own_voice_opens_nothing(monkeypatch):
    ear, got, _, _ = ear_with(whole("Open Brave and"), monkeypatch)
    ear.quick = lambda sound, names, wanted: "Open Brave and"
    ear.peeked = lambda text, paused: pytest.fail("it obeyed itself")
    ear.sightline_says("Open Brave and look")
    ear.feed(np.concatenate([LOUD(0.8), QUIET(1.0)]))
    assert ear._peeking is None


# --- the agent -------------------------------------------------------------------------------
@pytest.fixture
def opener(make, monkeypatch):  # noqa: F811
    def build(*replies, open_already=False):
        a, ran = make(*replies), []
        monkeypatch.setattr(agent_module.desktop, "shown", lambda hwnd: True)
        monkeypatch.setattr(agent_module.desktop, "activate", lambda hwnd, timeout=1.0: True)
        a.runner.apps._apps = {"Brave": "x"}
        a.runner.window = lambda name: SimpleNamespace(hwnd=7, title="New Tab - Brave", exe="brave.exe") if open_already or ran else None
        a.runner.run = lambda action: ran.append(action.raw) or Result("ok", '"New Tab - Brave" is in front')
        return a, ran
    return build


def test_the_whole_request_does_not_open_it_again(opener):
    a, ran = opener()
    a.open_early("Brave")
    out = a.run("Open Brave.", spoken=True)
    assert ran == ['open "Brave"'] and (out.status, out.calls) == ("done", 0) and a._opened is None
    a._opened = Opened("Brave", 'open "Brave"', "", 7, time.perf_counter() - 60)
    a._last = "", 0.0
    a.run("Open Brave.")                                      # much later it opens as always
    assert ran[-1] == 'open "Brave"' and len(ran) == 2


def test_the_model_is_told_what_is_open_already(opener):
    a, ran = opener('done "ok"\n')
    a.open_early("Brave")
    a.run("Open Brave and search for mango.", spoken=True)
    assert ran == ['open "Brave"'] and "do not open it again" in a.model.asked[0][0]


def test_a_window_that_is_open_comes_to_the_front(opener):
    a, ran = opener(open_already=True)
    a.open_early("Brave")
    assert ran == ['focus "Brave"']


# --- the bar ---------------------------------------------------------------------------------
@pytest.fixture
def bar(make):  # noqa: F811
    a = App.__new__(App)
    a.ui, a.jobs, a.answers, a.waiting, a.busy, a.mouth, a.ear, a.said = queue.Queue(), queue.Queue(), queue.Queue(), "", False, None, None, []
    a.closing, a.typing, a.draft, a.panel = False, 0.0, False, SimpleNamespace(shown=False)
    a._partial, a._add, a._subtitled, a._show_status = lambda t: None, lambda *x: None, lambda *x: False, lambda: None
    a.agent = make()
    a.agent.runner.apps._apps = {"Brave": "x"}
    a.agent.hands.stop = lambda reason: setattr(a.agent.hands, "reason", reason)
    return a


def test_the_bar_opens_a_known_app_only_when_it_is_idle(bar):
    assert not bar._peeked("Open Bravo and", False) and bar._peeked("Open Brave and", False)
    bar.ui.get_nowait()()
    assert bar.jobs.get_nowait().title == "Brave"
    bar.busy = True
    assert not bar._peeked("Open Brave and", False)
    bar._open_early("Brave")                                  # a task began in between
    assert bar.jobs.empty()


def test_stop_ends_the_task_and_not_sightline(bar):
    bar.busy = True
    bar.jobs.put(("next", "", None, True))
    bar.stop()
    assert bar.agent.hands.reason == "you pressed stop" and bar.jobs.empty() and not bar.closing


def test_stop_also_ends_a_question(bar):
    bar.busy, bar.waiting = True, "confirm"
    bar.stop()
    assert bar.answers.get_nowait() is None and bar.agent.hands.reason and not bar.waiting


def test_stop_drops_what_was_said_but_not_yet_written_down(bar):
    said = []
    bar.submit = lambda text, **_: said.append(text)
    sentence = Sentence(np.zeros(10), "")
    bar._heard("", False, sentence)
    bar.stop()
    sentence.write(0, "Delete everything.")
    bar.ui.get(timeout=2)()
    assert said == [""]


def test_stop_while_it_does_nothing_takes_the_drawings_away(bar):
    bar.jobs.put(FORGET)
    bar.jobs.put(Early("Brave", 0.0))
    bar.stop()
    assert [bar.jobs.get_nowait() for _ in range(2)] == [FORGET, None] and bar.jobs.empty() and not bar.agent.hands.reason


def test_stop_on_a_draft_leaves_the_bar_idle(bar):
    bar.busy = True                                           # set while it got ready for these words
    bar.jobs.put(("now draw", "", Sentence(np.zeros(10), "now draw")))
    bar.stop()
    assert not bar.busy and bar.jobs.get_nowait() is None


def test_brave_while_speaking_and_live_captions_afterwards(bar, monkeypatch):
    ear, _, _, _ = ear_with(whole(""), monkeypatch)
    shown = []
    ear.partial, ear.peeked = shown.append, bar._peeked
    text = "Can you please open the Brave which is open now"
    ear._tell_peek(ear._ticket, text, False)
    ear._tell_peek(ear._ticket, text + " and over there I want you to search", False)
    bar.ui.get_nowait()()
    assert bar.jobs.get_nowait().title == "Brave" and bar.ui.empty()
    assert len(shown) == 2 and shown[-1].endswith("search")
    ear.retire()


def test_one_live_plan_even_when_the_final_request_changes(bar, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    ear, _, _, _ = ear_with(whole(""), monkeypatch)
    ear.preview, ear.peeked = bar._preview, bar._peeked
    for words in ("Click the first red", "Click the first red button", "Click the first red button and wait"):
        ear._tell_peek(ear._ticket, words, False)
    bar.ui.get_nowait()()
    draft, _, sentence = bar.jobs.get_nowait()
    assert sentence is ear._preview and bar.ui.empty()
    started, ran = threading.Event(), []
    bar.agent.hands.stopped = False
    def stream(*args, **kwargs):
        if not started.is_set():
            started.set()
            yield 'click "Red"\n'
        else:
            yield 'click "Blue"\ndone "Done."\n'
    bar.agent.model.stream = stream
    bar.agent.runner.run = lambda a: ran.append(a.raw) or Result("ok", "changed")
    with ThreadPoolExecutor(1) as pool:
        out = pool.submit(bar.agent.run, draft, "", lambda: bar._exact(sentence))
        assert started.wait(2) and not ran
        bar._heard("", False, sentence)
        sentence.write(0, "Click the blue button instead.")
        assert out.result(3).status == "done"
    assert ran == ['click "Blue"'] and bar.jobs.empty()
    ear.retire()


def test_final_transcript_uses_the_same_live_sentence(monkeypatch):
    ear, got, _, _ = ear_with(whole("Compare the totals for May and June."), monkeypatch)
    previews = []
    ear.preview = lambda text, sentence: previews.append(sentence)
    ear.quick = lambda *a: "Compare the totals for May"
    ear.feed(np.concatenate([LOUD(1.1), QUIET(0.95)]))
    assert len(previews) == 1 and got == previews
    assert previews[0].take(2) == "Compare the totals for May and June."
    ear.retire()


@pytest.mark.parametrize("text", ["Don't scroll down and read", "Scroll down until the end", "Click Delete and", "Send it and", "Press enter then"])
def test_no_uncertain_or_committing_early_input(text):
    assert not early_motion(text, True)


def test_scroll_is_applied_once(opener):
    a, ran = opener(open_already=True)
    a.open_early("", early_motion("Scroll down and read the article", False))
    assert a.run("Scroll down.", spoken=True).status == "done" and ran == ["scroll down 3"]


def test_late_batch_prefix_can_still_open_brave(bar, monkeypatch):
    from concurrent.futures import Future
    ear, _, _, _ = ear_with(whole(""), monkeypatch)
    ear.peeked = bar._peeked
    ear._last = sentence = Sentence(np.zeros(10), "")
    transcript = Future()
    transcript.set_result("Can you please open the Brave which is open now and over there I want you to")
    ear._exactly(sentence, 0, transcript, "", "")
    bar.ui.get_nowait()()
    assert bar.jobs.get_nowait().title == "Brave"
    ear.retire()


def test_live_question_starts_with_a_complete_clause(monkeypatch):
    ear, _, _, _ = ear_with(whole(""), monkeypatch)
    drafts = []
    ear.preview = lambda text, sentence: drafts.append(text)
    for text in ("What do you see on this page", "What do you see on this page and which are"):
        ear._tell_peek(ear._ticket, text, False)
    assert drafts == ["What do you see on this page"]
    ear.retire()


def test_open_before_a_second_sentence(bar):
    assert bar._peeked("Open Brave. Search for Wikipedia", False)
    bar.ui.get_nowait()()
    assert bar.jobs.get_nowait().title == "Brave"


@pytest.mark.parametrize("said, app", [
    ("Hey, listen, so I want you to open Brave and", "Brave"), ("Listen, I want you to open Brave and", "Brave"), ("hey listen i want you to open brave and", "brave"),
    ("Yo, that was crazy. Can you open Brave and", "Brave"), ("Yo, open Brave and", "Brave"),
    ("Search for mango and then can you please tell me how to open Brave and", ""), ("Listen to this and open Brave and", "")])
def test_a_few_words_before_the_request(said, app):
    assert opens_first(said, False) == app


def test_it_does_not_wait_for_the_word_after_the_name(bar):
    bar.agent.runner.apps._apps = {"Brave": "x", "Google Chrome": "y", "Chrome Remote Desktop": "z", "Settings": "s"}
    assert bar._peeked("Open Brave", False) and not bar._peeked("Open Bra", False)
    assert not bar._peeked("Open Chrome", False) and bar._peeked("Open Chrome and", False)      # may become Chrome Remote Desktop
    assert not bar._peeked("Open settings", False) and not bar._peeked("Don't open Brave", False)  # "settings of Brave"


class Scout:
    problem, warm = "", staticmethod(lambda: None)

    def __init__(self, text, wait=0.0, problem=""):
        self.text, self.wait, self.asked, self.fails = text, wait, 0, problem

    def _ask(self, sound, names):
        self.asked += 1
        time.sleep(self.wait)
        self.problem = self.fails
        return None if self.fails else self.text


def scouted(monkeypatch, bar, scout, idle=True, final="Open Brave and search for Wikipedia."):
    ear, got, _, _ = ear_with(whole(final), monkeypatch)
    ear.peeked, ear.scout, ear.scouting = bar._peeked, scout, lambda: idle
    ear.feed(np.concatenate([LOUD(2.5), QUIET(1.0)]))
    return ear, got


def test_the_chosen_service_opens_an_app_while_the_user_speaks(bar, monkeypatch):
    scout = Scout("Open Brave", 0.3)
    ear, got = scouted(monkeypatch, bar, scout)
    bar.ui.get_nowait()()
    assert bar.jobs.get_nowait().title == "Brave" and bar.ui.empty() and scout.asked == 1       # once
    assert got[0].early and got[0].take(1) == "Open Brave and search for Wikipedia."
    ear.retire()


def test_a_slow_answer_does_not_hold_up_the_exact_words(bar, monkeypatch):
    ear, got = scouted(monkeypatch, bar, Scout("Open Brave", 6))
    began = time.perf_counter()
    assert got[0].take(1) and time.perf_counter() - began < 0.5
    ear.retire()


def test_nobody_is_asked_when_nothing_can_begin_or_credit_is_gone(bar, monkeypatch):
    busy, broke = Scout("Open Brave"), Scout("", problem="402 no credit")
    ear, _ = scouted(monkeypatch, bar, busy, idle=False)
    ear.retire()
    assert not busy.asked
    ear, _ = scouted(monkeypatch, bar, broke)
    assert broke.asked == 1 and ear.scout is None
    ear.retire()


def test_the_model_on_this_pc_hears_nothing_unless_it_is_chosen(bar, monkeypatch):
    from sightline import models, voice
    monkeypatch.setitem(models.CONFIG, "OPENROUTER_API_KEY", "k")
    bar.heard = bar._warm = bar._log_speech = bar._not_heard = lambda *a, **k: None
    monkeypatch.setattr(voice.OnPC, "__call__", lambda *a, **k: pytest.fail("the model on this PC was used"))
    monkeypatch.setattr(voice.OnPC, "_load", lambda self: pytest.fail("the model on this PC was loaded"))
    online = bar._new_ear(voice.services("openrouter:a/b"))
    assert online.quick is None and online.scout.model == "a/b" and online.scout is not online.careful
    own = bar._new_ear(voice.services(models.PC_EARS))
    assert own.quick is own.careful and own.scout is None
    online.retire()
    own.retire()


def test_a_correction_during_a_task_is_heard_in_the_middle_of_the_sentence(bar, monkeypatch):
    bar.busy, bar.doing, bar.asides = True, "x", 0
    ear, _ = scouted(monkeypatch, bar, Scout("Don't click that"), final="Don't click that one, use the other.")
    bar.ui.get_nowait()()
    assert bar.agent.hands.reason and bar.interrupted == "x"
    ear.retire()
