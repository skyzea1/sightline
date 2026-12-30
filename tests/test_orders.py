"""What went wrong in real sessions: a training that never started, twenty tabs that were closed, a chat that would not hide."""
from types import SimpleNamespace

import pytest

from test_follow import app  # noqa: F401 - app is a fixture
from test_goal import make  # noqa: F401 - make is a fixture
from sightline import agent, runner
from sightline.aim import requested, strays
from sightline.eyes import Control, Scene
from sightline.runner import Result, Runner
from sightline.script import parse, whole
from sightline.system import desktop
from sightline.voice import chat_wish

AIMLAB = desktop.Window(5, "aimlab_tb", "UnityWndClass", 50, "AimLab_tb.exe", (0, 0, 1920, 1080))
BRAVE = desktop.Window(7, "wosu! - Brave", "Chrome_WidgetWin_1", 70, "brave.exe", (0, 0, 1000, 700))


@pytest.mark.parametrize("line, parts", [
    ("click 800,252, and aim red as the next line", ["click 800,252", "aim red"]),
    ('click "Play again", and aim as the next line', ['click "Play again"', "aim"]),
    ('click "Retry" and then rhythm rings z x', ['click "Retry"', "rhythm rings z x"]),
    ('click "Search and aim high"', ['click "Search and aim high"']),
    ("click #4 #5", ["click #4 #5"])])
def test_a_click_and_the_skill_on_one_line(line, parts):
    assert list(whole([line])) == parts
    assert all(parse(p) for p in parts)


@pytest.mark.parametrize("said", ["I want you to play this game.", "Play this game, please.", "I mean not click. It's a shooting game. It's Aimlabs game.", "Keep shooting at the balls.",
                                  "What are you doing? Play properly.", "Play this game and beat it, right?", "Please finish this.", "Please fast."])
def test_an_order_to_play_what_is_open(said):
    assert requested(said)


@pytest.mark.parametrize("said", ["Please play the six-shot ultimate game.", "Okay, stop it. Close Aimlabs.", "Don't play this", "Why can't you shoot fast like this?", "Go to the settings", "open Brave", ""])
def test_everything_else_is_left_to_the_model(said):
    assert not requested(said)


def training(a, monkeypatch, hidden=True):
    did, state = [], {"hidden": hidden}
    monkeypatch.setattr(agent.desktop, "pointer_hidden", lambda: state["hidden"], raising=False)
    a.runner.look = lambda: Scene(AIMLAB, [])

    def run(action):
        did.append(action.verb + (" " + action.text if action.text else ""))
        state["hidden"] = False
        return Result("weak", "shot 200 times, 190 targets went; the training is over", look=True)
    a.runner.run = run
    return did


def test_an_open_training_is_played_at_once_without_asking_the_model(make, monkeypatch):  # noqa: F811
    a = make('done "I played it."\n', 'done "I played it."\n')
    did = training(a, monkeypatch)
    a.run("Play this game, please.")
    assert did == ["aim"]


@pytest.mark.parametrize("hidden", [True, False])
@pytest.mark.parametrize("said", ["Type example42.", "What time is it?", "Find my downloads.", "Read this menu."])
def test_trainer_in_front_does_not_redirect_general_requests_to_gameplay(make, monkeypatch, hidden, said):
    a = make('ignore\n', 'done "Okay."\n')
    did = training(a, monkeypatch, hidden)
    assert a.run(said, spoken=True).status == "done"
    assert not did
    assert all("This is an aim trainer" not in prompt for prompt, *_ in a.model.asked)


def test_a_colour_that_the_user_never_said_is_dropped(make, monkeypatch):  # noqa: F811
    a = make('aim red\n', 'done "Played."\n', 'done "Played."\n')
    did = training(a, monkeypatch)
    a.run("Please play the six-shot ultimate game.")
    assert did[0] == "aim"
    b = make('aim red\n', 'done "Played."\n', 'done "Played."\n')
    did = training(b, monkeypatch)
    b.run("Play the six-shot game and only hit the red ones")
    assert did[0] == "aim red"


def test_a_click_in_an_open_training_is_the_player(monkeypatch):
    r = SimpleNamespace(_in_training=lambda: True, do_aim=lambda a: Result("weak", a.verb))
    assert Runner.do_click(r, parse("click 800,252")).note == "aim"
    assert Runner.do_click(r, parse('click "CLICK TO BEGIN"')).note == "aim"
    assert "Escape" in Runner.do_click(r, parse('click "Restart"')).note


def browser(monkeypatch, task, tabs):
    asked = []
    monkeypatch.setattr(runner.desktop, "activate", lambda *a: True)
    monkeypatch.setattr(runner.desktop, "title", lambda h: BRAVE.title)
    controls = [Control(n + 1, "tab", f"Tab {n}", (n * 40, 5, n * 40 + 38, 30)) for n in range(tabs)]
    r = SimpleNamespace(task=task, window=lambda n: BRAVE if n.lower() == "brave" else None, eyes=SimpleNamespace(scene=lambda s=0: Scene(BRAVE, controls)), _ask=lambda q, refused, *_: asked.append(q))
    Runner._many_tabs(r, BRAVE)
    return asked


@pytest.mark.parametrize("task, tabs, asks", [("Not this one, the brave which is already open. Close this.", 23, True), ("Close this one, see the taskbar", 9, True),
                                              ("Close Brave", 23, False), ("close this window", 23, False), ("Not this one. Close this.", 1, False)])
def test_a_window_full_of_tabs_is_not_closed_by_a_misunderstanding(monkeypatch, task, tabs, asks):
    asked = browser(monkeypatch, task, tabs)
    assert bool(asked) is asks and (not asks or f"{tabs} tabs" in asked[0])


@pytest.mark.parametrize("task, started", [("Open Brave, which is already open.", False), ("open Brave", False), ("open a new Brave window", True)])
def test_a_browser_that_is_open_comes_forward_with_its_tabs(monkeypatch, task, started):
    began = []

    def start(_app):
        began.append(1)
        raise OSError
    for name, what in (("activate", lambda *a: True), ("title", lambda h: BRAVE.title), ("windows", lambda *a, **k: [BRAVE]), ("foreground", lambda: 1),
                       ("is_settings_page", lambda s: False), ("is_path", lambda s: False), ("open_app", start)):
        monkeypatch.setattr(runner.desktop, name, what)
    r = SimpleNamespace(task=task, apps=SimpleNamespace(find=lambda n: ("Brave", "id")), window_of=lambda n: BRAVE)
    if started:
        with pytest.raises(OSError):
            Runner.do_open(r, parse('open "Brave"'))
    else:
        assert "already open" in Runner.do_open(r, parse('open "Brave"')).note
    assert bool(began) is started


@pytest.mark.parametrize("said, wish", [("Don't show me the chat below your bot. Hide the chat.", False), ("Don't show me the chat, you know, below your bot.", False), ("Hide the chat", False),
                                        ("show me your chat again", True), ("hide the chat in Discord", None), ("open the chat with Tom", None), ("Hide the taskbar", None)])
def test_its_own_chat(said, wish):
    assert chat_wish(said) is wish


def test_the_chat_is_hidden_without_the_model(app):  # noqa: F811
    app.opened = app.subtitles = True
    app._save, app._fit, app._fill, app._show_status = lambda **changes: None, lambda: None, lambda: None, lambda: None
    app.submit("Don't show me the chat below your bot. Hide the chat.", spoken=True)
    assert not app.opened and not app.subtitles and app.jobs.empty()
    app.submit("show me your chat", spoken=True)
    assert app.opened and app.subtitles


@pytest.mark.parametrize("task, name, stray", [
    ("Please play the Gridshot ultimate game.", "Next task", True), ("Please play the six-shot ultimate game.", "Start training", True),
    ("Play this game again", "Next task", True), ("Play the next task", "Next task", False), ("play three trainings", "Next task", False),
    ("Please play the Gridshot ultimate game.", "Play again", False), ("Please play the Gridshot ultimate game.", None, False)])
def test_no_other_training_is_begun(task, name, stray):
    assert strays(task, name) is stray


def test_windows_on_top_of_the_game_are_left_out(monkeypatch):
    from sightline import reflex
    rects = {1: (0, 0, 1920, 1080), 2: (1240, 20, 1900, 900), 5: AIMLAB.rect, 9: (0, 0, 500, 500)}
    monkeypatch.setattr(reflex.desktop, "windows", lambda *a, **k: [SimpleNamespace(hwnd=h) for h in rects])
    monkeypatch.setattr(reflex.desktop, "frame_rect", rects.get)
    assert Runner._over(5, AIMLAB.rect) == [(1240, 20, 1900, 900)]          # not the clear sheet, and not what is behind


def test_keep_shooting_is_no_question(make):  # noqa: F811
    a = make('write "Program watches the screen"\n')
    a.out, a.log = SimpleNamespace(history=[]), None
    a.runner.note = lambda *k: pytest.fail("nobody asked for writing")
    assert a.aside("Keep shooting at the balls.", "play the game")
    assert "keep shooting" in a.out.history[0].lower()
