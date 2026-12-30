"""Local Human Benchmark controls. No network or desktop access."""
from types import SimpleNamespace

import pytest

from test_goal import control
from sightline import benchmark
from sightline.result import Miss


@pytest.mark.parametrize("name,kind", benchmark.PAGES.items())
def test_matching_test_and_voice_input(name, kind):
    title = "Human Benchmark - " + name
    scene = SimpleNamespace(window=SimpleNamespace(title=title + " - Brave"),
                            controls=[control(1, "document", title)])
    assert benchmark.page(scene) == kind
    assert benchmark.requested("Yo, can you please play this game?", kind)
    assert benchmark.requested("Please play the game restarted.", kind)
    assert benchmark.requested("play " + name.split(" - ")[0], kind)
    assert not benchmark.requested("please play this game but don't click", kind)
    scene.controls.clear()
    assert not benchmark.page(scene)


@pytest.mark.parametrize("words", [
    "Yeah please play this game.", "Hey, please can you play this test?",
    "Yeah, now try again and play it, please.", "I want you to play this visual memory thing, please.",
])
def test_spoken_game_requests(words):
    assert benchmark.requested(words, "memory")
    assert not benchmark.requested(words + " but wait for me", "memory")
    assert not benchmark.requested("Don't " + words, "memory")


def test_repeated_flash_and_changed_prefix(monkeypatch):
    monkeypatch.setitem(benchmark.LIMITS, "sequence", 2)
    square = (40, 90)
    other = (190, 90)
    monkeypatch.setattr(benchmark.visual_memory, "flash", lambda img, count: [img] if img else [])
    for second in (square, other):
        frames = iter([square, square, None, second, second, None, square, None])
        run = object.__new__(benchmark.TestRun)
        run.sleep = lambda _: None
        run.frame = lambda: next(frames)
        run.region = (10, 20, 500, 500)
        run.wait = lambda *_: True
        clicks = []
        run.click = clicks.append
        if second == square:
            assert "level 3" in run.sequence()
            assert clicks == [(50, 110)] * 3
        else:
            with pytest.raises(Miss):
                run.sequence()
            assert clicks == [(50, 110)]


def test_typing_restores_soft_wrap_spaces():
    run = object.__new__(benchmark.TestRun)
    chars = [control(i, "text", ch, rect=(30, row, 40, row+10))
             for row in (30, 60) for i, ch in enumerate("The first line of the passage")]
    chars.append(control(100, "text", "Footer"))
    run.wait = lambda fn, reason: fn(chars)
    run.check = lambda: None
    output = []
    run.hands = SimpleNamespace(type_keys=output.append)
    run.score = lambda: "done"
    assert run.typing() == "done"
    assert "".join(output) == "The first line of the passage The first line of the passage"


def test_focus_loss_prevents_input(monkeypatch):
    run = object.__new__(benchmark.TestRun)
    run.window = SimpleNamespace(hwnd=17)
    run.hands = SimpleNamespace(check=lambda: None, meddled=False)
    monkeypatch.setattr(benchmark.desktop, "foreground", lambda: 23)
    with pytest.raises(Miss):
        run.click((15, 15))
