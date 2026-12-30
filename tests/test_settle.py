"""Waiting for a picture that stands still. The clock and the screen are made up."""
from types import SimpleNamespace

import numpy as np
import pytest

from sightline import runner as module
from sightline.runner import Runner


@pytest.fixture
def settle(monkeypatch):
    def run(picture):
        now = [0.0]
        r = object.__new__(Runner)
        r._lively = False
        r.hands = SimpleNamespace(sleep=lambda s: now.__setitem__(0, now[0] + s))
        r.eyes = SimpleNamespace(screen=SimpleNamespace(thumb=lambda rect: picture(now[0])))
        monkeypatch.setattr(module.time, "perf_counter", lambda: now[0])
        monkeypatch.setattr(module.desktop, "foreground", lambda: 1)
        monkeypatch.setattr(module.desktop, "frame_rect", lambda h: (0, 0, 100, 100))
        r.settle()
        return now[0], r._lively
    return run


def bar(x):
    """A white bar that has come so far across a black picture."""
    img = np.zeros((40, 100, 3), np.int16)
    img[:, :int(x)] = 255
    return img


def test_a_still_picture_takes_little_time(settle):
    seconds, lively = settle(lambda t: bar(10))
    assert seconds < 0.2 and not lively


def test_it_waits_for_a_movement_to_end(settle):
    seconds, lively = settle(lambda t: bar(min(t, 0.6) * 100))
    assert 0.7 < seconds < 0.9 and not lively


def test_a_slow_movement_adds_up(settle):
    """Each look differs from the one before by less than one part in a hundred, but it is moving."""
    seconds, _ = settle(lambda t: bar(min(t, 0.8) * 15))
    assert seconds > 0.8


def test_a_film_never_stands_still(settle):
    seconds, lively = settle(lambda t: bar(50 if int(t * 25 + 0.01) % 2 else 90))
    assert 1.4 < seconds < 1.7 and lively
