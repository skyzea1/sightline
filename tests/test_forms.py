"""Filling in forms: a tick that did not arrive, dates in several parts, and one look at the whole form before it is saved."""
from dataclasses import replace

import numpy as np
import pytest

from test_goal import control, make  # noqa: F401 - make is a fixture
from test_reflex import RECT, blank, play  # noqa: F401 - play is a fixture
from sightline import runner as runner_module
from sightline.result import Result
from sightline.script import parse


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(runner_module.Runner, "REACT", 0.1)
    monkeypatch.setattr(runner_module.Runner, "_loaded", lambda self: None)
    monkeypatch.setattr(runner_module.Runner, "_picture", lambda self, *a: None)


def box(n, name, y, state="off"):
    return replace(control(n, "checkbox", name, (200, y, 300, y + 20)), state=state)


def test_a_tick_that_did_not_arrive_is_not_reported_as_done(play, quiet, monkeypatch):  # noqa: F811
    r = play(blank, [box(1, "Excel", 100)])
    monkeypatch.setattr(r, "_react", lambda *a, **k: (a[2](), Result("ok", 'now shows checkbox "SQL" (off)'))[1])
    result = r.do_click(parse('click "Excel"'))
    assert result.status == "fail" and '"Excel" is still off' in result.note


def test_a_tick_is_tried_again_where_the_checkbox_is_now(play, quiet, monkeypatch):  # noqa: F811
    def click(x, y):
        if len(r.world.clicks) == 1:
            r.controls[0] = box(1, "Excel", 300)         # the page was still scrolling
        else:
            r.controls[0] = replace(r.controls[0], state="on")
    r = play(blank, [box(1, "Excel", 100)], click=click)
    monkeypatch.setattr(r, "_react", lambda *a, **k: (a[2](), Result("ok", "fine"))[1])
    assert r.do_click(parse('click "Excel"')).status == "ok"
    assert [y for _, y in r.world.clicks] == [110, 310]


def test_a_tick_that_arrived_is_clicked_once(play, quiet, monkeypatch):  # noqa: F811
    r = play(blank, [box(1, "Excel", 100)], click=lambda x, y: r.controls.__setitem__(0, box(1, "Excel", 100, "on")))
    monkeypatch.setattr(r, "_react", lambda *a, **k: (a[2](), Result("ok", "fine"))[1])
    assert r.do_click(parse('click "Excel"')).status == "ok" and len(r.world.clicks) == 1


def parts(month="", day="", year="", at=0):
    values, names = (month, day, year), ("Month", "Day", "Year")
    return [replace(control(n + 1, "spinner", f"{name} Start date", (200 + 40 * n, 100, 235 + 40 * n, 120)), value=v, focused=n == at)
            for n, (name, v) in enumerate(zip(names, values))]


@pytest.mark.parametrize("text, after, status, words", [
    ("5", parts("5", at=1), "ok", "Month 5"),                                    # the cursor went on by itself
    ("05/14/2027", parts("5", "14", "2027", at=2), "ok", "Day 14, Year 2027"),
    ("05/14/2027", parts("5", "", "2027", at=2), "fail", "Day empty"),
])
def test_a_date_is_judged_by_all_its_parts(play, quiet, monkeypatch, text, after, status, words):  # noqa: F811
    r = play(blank, parts())
    r.hands.insert = lambda body: r.controls.__setitem__(slice(None), after) or True
    monkeypatch.setattr(r, "_is_command_line", lambda scene: False)
    result = r.do_type(parse(f'type "{text}"'))
    assert result.status == status and words in result.note, result
    assert not r.slow_apps


def test_the_whole_form_is_shown_with_ticks_and_empty_fields(play):  # noqa: F811
    r = play(blank)
    r.eyes.whole = lambda hwnd: [control(9, "edit", "Address and search bar"), replace(control(1, "edit", "City"), value="Oslo"), control(2, "edit", "Code"),
                                 box(3, "Excel", 100, "on"), box(4, "SQL", 130), control(5, "button", "Save")]
    assert r.form().split("\n") == ['edit "City": "Oslo"', 'edit "Code": empty', 'checkbox "Excel": on', 'checkbox "SQL": off']


FILL = 'type "Button 1" "a"\ntype "Button 2" "b"\ntype "Button 3" "c"\n'


def test_a_long_form_is_compared_once_before_it_is_saved(make):  # noqa: F811
    controls = [control(i, "edit", f"Button {i}") for i in range(1, 4)] + [control(4, "button", "Save draft")]
    a = make(FILL + 'click "Save draft"\n', 'click "Save draft"\nexpect "x"\ndone "Saved."\n', controls=controls)
    a.model.stream = (lambda real: lambda *args, deep=False, **kw: (deeps.append(deep), real(*args, **kw))[1])(a.model.stream)
    deeps, ran = [], []
    a.runner.form = lambda: 'edit "Code": empty'
    a.runner.run = lambda action: ran.append(action.raw) or Result("ok", "fine")
    assert a.run("fill in the form and save it").status == "done"
    assert deeps == [False, True] and 'edit "Code": empty' in a.model.asked[1][0]
    assert ran.count('click "Save draft"') == 1


def test_a_short_form_is_saved_at_once(make):  # noqa: F811
    a = make('type "Button 1" "a"\nclick "Save"\nexpect "x"\ndone "Saved."\n')
    a.runner.form = lambda: pytest.fail("not needed for one field")
    assert a.run("name it a and save").calls == 1
