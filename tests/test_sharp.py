"""Undoing the blur of a game that a browser has enlarged."""
import numpy as np
import pytest

from sightline.sharp import Sharp
from sightline.system import MAC

pytestmark = pytest.mark.skipif(MAC, reason="needs OpenCV")


def game(size=192):
    """Thin lines, dots and noise: what suffers most."""
    img = np.full((size, size, 3), (20, 18, 28), np.uint8)
    img[40:41, 10:180] = (242, 185, 80)
    img[60:160:7, 90:92] = (95, 176, 232)
    img[100:150, 20:70] = np.random.default_rng(3).integers(0, 255, (50, 50, 3))
    return img


def on_screen(img, wide, frame=(1, 1, 1, 1)):
    import cv2
    t, b, l, r = frame
    return cv2.copyMakeBorder(cv2.resize(img, (wide, wide), interpolation=cv2.INTER_LINEAR), t, b, l, r, cv2.BORDER_CONSTANT, value=(150, 150, 150))


@pytest.mark.parametrize("wide,frame", [(213, (1, 1, 1, 1)), (213, (0, 2, 1, 0)), (250, (0, 0, 0, 0)), (400, (3, 1, 2, 3))])
def test_the_picture_comes_back_as_it_was_drawn(wide, frame):
    s = Sharp((192, 192))
    got = s.draw(on_screen(game(), wide, frame))
    assert s.box == (frame[2], frame[0], frame[2] + wide, frame[0] + wide)
    assert np.abs(got.astype(int) - game().astype(int)).max() <= 3


def test_other_pictures_are_only_made_to_fit():
    s = Sharp((192, 192))
    noise = np.random.default_rng(1).integers(0, 255, (213, 213, 3), np.uint8)
    assert s.draw(noise).shape == (192, 192, 3) and s.box is None
    assert Sharp((192, 192)).draw(np.zeros((100, 100, 3), np.uint8)).shape == (192, 192, 3)
    same = game()
    assert Sharp((192, 192)).draw(same) is same


def test_an_empty_picture_gives_a_guess_that_later_ones_put_right():
    s = Sharp((192, 192))
    empty = np.full((192, 192, 3), (20, 18, 28), np.uint8)
    assert np.abs(s.draw(on_screen(empty, 213)).astype(int) - empty).max() <= 2       # the frame around it is left out
    assert s.box == (1, 1, 214, 214) and not s.sure
    s.box = (2, 2, 214, 214)                               # say it guessed wrong
    for _ in range(9):
        s.draw(on_screen(game(), 213))
        if s.looking:
            s.looking.join()
    assert s.sure and s.box == (1, 1, 214, 214)
    assert np.abs(s.draw(on_screen(game(), 213)).astype(int) - game().astype(int)).max() <= 3
