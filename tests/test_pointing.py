""""Play this", "look here": what the user points at with the mouse."""
import base64
import io
import time

import pytest

from test_goal import control, make  # noqa: F401 - make is a fixture
from sightline import agent as agent_module, pointing
from sightline.pointing import Pointing, points, resting


@pytest.mark.parametrize("said", ["Play this.", "Look here", "Watch this", "What is this?", "Click that", "what's that", "Click where I'm pointing", "Read what is under my mouse", "the one over there", "Open these"])
def test_words_that_point(said):
    assert points(said)


@pytest.mark.parametrize("said", ["Open Brave", "Scroll down", "I think that it works", "Is there a bus?", "Play some music", ""])
def test_words_that_do_not(said):
    assert not points(said)


def test_where_the_mouse_rested():
    stood = [(n * 0.04, 500 + n % 2, 300) for n in range(20)]
    left = [(0.8 + n * 0.04, 500 + 60 * n, 300 + 30 * n) for n in range(1, 8)]
    came = [(n * 0.04 - 0.4, 50 * n, 20 * n) for n in range(10)]
    x, y = resting(came + stood + left)
    assert abs(x - 500) <= 2 and y == 300
    circling = [(n * 0.04, 400 + (40 if n % 4 < 2 else -40), 200 + (40 if n % 4 in (1, 2) else -40)) for n in range(20)]
    assert max(abs(a - b) for a, b in zip(resting(circling), (400, 200))) <= 40
    assert resting([]) is None


@pytest.fixture
def desk(monkeypatch):
    at = {"mouse": (700, 400), "window": 1, "pid": 5}
    monkeypatch.setattr(pointing.desktop, "cursor", lambda: at["mouse"])
    monkeypatch.setattr(pointing.desktop, "root_at", lambda x, y: at["window"])
    monkeypatch.setattr(pointing.desktop, "pid_of", lambda hwnd: at["pid"])
    monkeypatch.setattr(pointing.desktop, "OWN_PIDS", {99})
    monkeypatch.setattr(agent_module.desktop, "title", lambda hwnd: "Holiday Video - Player")
    return at


def test_the_place_is_from_while_they_spoke_not_from_later(desk):
    voice, sent = [time.perf_counter()], [0]
    p = Pointing(lambda: sent[0], lambda: voice[0])
    p.start()
    time.sleep(0.4)
    voice[0] = time.perf_counter() - 0.35                   # they fell silent, and then moved the mouse away
    desk["mouse"] = (10, 10)
    time.sleep(0.3)
    assert p.spot(True) == (700, 400) and p.spot(False) == (10, 10)
    sent[0] = 1                                             # from now on Sightline moves it
    time.sleep(0.1)
    seen = len(p.trail)
    time.sleep(0.1)
    assert len(p.trail) == seen
    desk["pid"] = 99
    assert p.spot(True) is None                             # on Sightline's own bar


def test_the_model_is_told_what_is_there(make, desk):  # noqa: F811
    a = make('click #2\n', 'done "ok"\n', 'done "ok"\n', controls=[control(1, "group", "Everything", (0, 0, 1600, 900)), control(2, "button", "Song two", (650, 380, 750, 420)), control(3, "button", "Other", (0, 0, 50, 50))])
    a.pointing = lambda spoken: desk["mouse"]
    a.run("Play this.", spoken=True)
    first, _, _ = a.model.asked[0]
    assert 'mouse points at #2 button "Song two"' in first and not a.model.asked[0][1]      # the list is enough, so no picture
    assert "When the user spoke, their mouse pointed at button" in a.model.asked[1][0]
    a.run("Open Notepad and write hello")
    assert "mouse point" not in a.model.asked[2][0]


def test_something_without_a_name_is_shown_in_a_picture(make, desk):  # noqa: F811
    a = make('done "A red bird."\n', controls=[control(1, "image", "photo", (0, 0, 1200, 800))])
    a.pointing, rings, old = lambda spoken: desk["mouse"], [], a.eyes.screen.jpeg
    a.eyes.screen.jpeg = lambda rect, edge=1280, ring=None, **kwargs: (rings.append(ring), old(rect, edge, **kwargs))[1]
    a.run("What is this?", spoken=True)
    assert a.model.asked[0][1] and rings == [(700, 400)] and "magenta ring" in a.model.asked[0][0]


def test_another_window_is_brought_up_first(make, desk):  # noqa: F811
    desk["window"] = 2
    a = make('done "ok"\n')
    a.pointing = lambda spoken: desk["mouse"]
    a.run("Watch this", spoken=True)
    assert 'points into another window, "Holiday Video - Player"' in a.model.asked[0][0]


def test_the_ring_is_at_the_right_place_and_only_in_the_picture():
    np = pytest.importorskip("numpy")
    from PIL import Image

    from sightline.eyes import Screen
    s, img = Screen.__new__(Screen), np.zeros((900, 1600, 3), np.uint8)
    s.crop = lambda rect, fresh=False: (img, (100, 50, 1700, 950))
    data, size, _ = s.jpeg((100, 50, 1700, 950), 800, ring=(900, 500))
    got = np.asarray(Image.open(io.BytesIO(base64.b64decode(data)))).astype(int)
    ys, xs = np.nonzero(got.sum(axis=2) > 200)
    assert size == (800, 450) and abs(xs.mean() - 400) < 2 and abs(ys.mean() - 225) < 2
    assert not img.any() and not s.shown.any() and got[225, 400].sum() < 60
