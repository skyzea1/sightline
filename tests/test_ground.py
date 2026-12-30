"""What Sightline checks itself, so that a weak model does less harm: names, rows, numbers, repeats, and the short instructions."""
import pytest

from test_goal import control, make  # noqa: F401 - make is a fixture
from sightline import agent as agent_module, brief, ground
from sightline.eyes import Scene
from sightline.models import ModelError
from sightline.runner import Result
from sightline.script import parse
from sightline.window import Window


def rows(*names, button="Open"):
    """One button of the same name in each row, and beside it what the row is about."""
    out = []
    for n, name in enumerate(names):
        y = 100 + n * 40
        out += [control(2 * n + 1, "text", name, (10, y, 200, y + 30)), control(2 * n + 2, "button", button, (220, y, 300, y + 30))]
    return out


def did(a):
    done = []
    a.runner.run = lambda action: (done.append(action), Result("ok", "fine"))[1]
    return done


def window(n, title, exe):
    known = {"hwnd": n, "title": title, "exe": exe, "cls": "x", "pid": n, "rect": (0, 0, 9, 9)}
    return Window(**{f: known[f] for f in Window.__dataclass_fields__})


@pytest.mark.parametrize("line, id_, said, near", [
    ('click #22 "Sixshot"', 22, "Sixshot", ""),
    ('click #22 link "Sixshot"', 22, "Sixshot", ""),
    ('click button #22', 22, "", ""),
    ('click #28 "Add to cart" by "Rye bread"', 28, "Add to cart", "Rye bread"),
])
def test_a_number_with_its_name_is_understood(line, id_, said, near):
    t = parse(line).target
    assert (t.id, t.said, t.near) == (id_, said, near)


def test_the_text_to_type_is_not_taken_for_a_name():
    assert (parse('type #3 "hello"').target.said, parse('type #3 "hello"').text) == ("", "hello")
    assert (parse('type #3 "Email" "a@b.c"').target.said, parse('type #3 "Email" "a@b.c"').text) == ("Email", "a@b.c")
    assert (parse('set #5 "Oslo"').text, parse('set #5 "Brightness" 30').text) == ("Oslo", "30")
    assert [t.id for t in parse("click #1 #2 #3").more] == [2, 3]


@pytest.mark.parametrize("said, name", [("six shot", "Sixshot"), ("motion shots", "Motionshot"), ("next page button", "Next page"), ("level 2", "Level 2")])
def test_speech_finds_the_one_that_is_written_differently(said, name):
    scene = Scene(None, [control(n, "button", x, (0, n * 40, 90, n * 40 + 30)) for n, x in enumerate(["Sixshot", "Motionshot", "Next page", "Level 1", "Level 2", "Log in"], 1)])
    assert ground.spelled(said, scene).name == name


@pytest.mark.parametrize("said", ["level 3", "the first one", "shot", "purple dragon", "x"])
def test_a_doubtful_name_finds_nothing(said):
    scene = Scene(None, [control(n, "button", x, (0, n * 40, 90, n * 40 + 30)) for n, x in enumerate(["Level 1", "Level 2", "Gridshot", "Spidershot"], 1)])
    assert ground.spelled(said, scene) is None


def test_two_of_the_same_name_are_not_guessed():
    assert ground.spelled("open", Scene(None, rows("Budget", "Report"))) is None


def test_a_click_by_name_needs_no_model(make):  # noqa: F811
    a = make(controls=[control(1, "button", "Log in"), control(2, "link", "Sixshot", (10, 90, 90, 120))])
    done = did(a)
    out = a.run("Click six shot.")
    assert (out.status, out.calls, done[0].target.id) == ("done", 0, 2)


@pytest.mark.parametrize("task", ["Click six shot and then click log in", "Don't click six shot", "Where is six shot?", "Click it"])
def test_other_requests_go_to_the_model(make, task):  # noqa: F811
    a = make('done "ok"\n', 'done "ok"\n', controls=[control(1, "button", "Log in"), control(2, "link", "Sixshot", (10, 90, 90, 120))])
    did(a)
    assert a.run(task).calls


def test_a_name_that_belongs_to_another_number_wins(make):  # noqa: F811
    a = make('click #1 "Save"\n', 'done "Saved."\n', controls=[control(1, "button", "Cancel"), control(2, "button", "Save", (10, 90, 90, 120))])
    done = did(a)
    a.run("keep what I wrote")
    assert done[0].target.id == 2


def test_a_name_that_is_nowhere_is_not_clicked(make):  # noqa: F811
    a = make('click #1 "Publish"\n', 'done "There is no such button."\n', controls=[control(1, "button", "Cancel"), control(2, "button", "Save", (10, 90, 90, 120))])
    done = did(a)
    a.run("put it online")
    assert not done and '#1 on the list is button "Cancel", not "Publish"' in a.model.asked[1][0]


def test_the_wrong_row_is_questioned_once(make):  # noqa: F811
    a = make("click #2\n", "click #4\n", 'done "ok"\n', controls=rows("Meeting minutes.docx", "Annual report.pdf"))
    done = did(a)
    a.run("open the report")
    assert [x.target.id for x in done] == [4] and "The request fits #4" in a.model.asked[1][0]


def test_a_model_that_insists_may_go_on(make):  # noqa: F811
    a = make("click #2\n", "click #2\n", 'done "ok"\n', controls=rows("Meeting minutes.docx", "Annual report.pdf"))
    done = did(a)
    a.run("open the one above the report")
    assert [x.target.id for x in done] == [2]


def test_the_same_failure_three_times_is_the_end(make):  # noqa: F811
    a = make(*['open "Word Sam"\n'] * 5)
    a.runner.apps._apps = {"Word": "w", "Paint": "p"}
    a.runner.run = lambda action: Result("fail", "no installed app is called that")
    out = a.run("Open Word Sam.")
    assert (out.status, out.calls, out.answer) == ("failed", 3, 'I can\'t find "Word Sam". Did you mean Word?')


@pytest.mark.parametrize("answer, closes, said", [("Yes, please.", ['close "Brave"'], "fine"), ("no", [], "Okay, I left it open.")])
def test_a_misheard_window_is_never_closed_unasked(make, monkeypatch, answer, closes, said):  # noqa: F811
    asked = []
    a = make(ask=lambda q: (asked.append(q), answer)[1])
    monkeypatch.setattr(agent_module.desktop, "windows", lambda minimized=False: [window(5, "News - Brave", "brave.exe"), window(6, "Untitled - Paint", "mspaint.exe")])
    done = did(a)
    out = a.run("Close brain.")
    assert asked == ['I heard "brain". Do you want me to close Brave?'] and [x.raw for x in done] == closes and out.answer == said


def test_yes_with_a_condition_is_not_a_yes():
    assert not any(agent_module._YES.match(x) for x in ("yes, but save it first", "yes the other one", "okay no", "sure, after the download"))


def small(a):
    a.model.provider = "ollama"
    ask = a.model.stream
    a.model.systems = []
    a.model.stream = lambda system, text, image="", max_tokens=1200, **more: (a.model.systems.append(system), ask(system, text, image, **more))[1]
    return a


def test_a_local_model_gets_short_instructions(make):  # noqa: F811
    a = small(make('done "ok"\n', 'done "ok"\n'))
    a.run("tidy up")
    assert len(a.model.systems[0]) < len(agent_module.SYSTEM) / 10 and "ignore" not in a.model.systems[0] + a.model.asked[0][0]
    a.run("draw a circle around it")
    assert "draw circle" in a.model.asked[1][0] and "draw circle" not in a.model.asked[0][0]


@pytest.mark.parametrize("setting, provider, short", [("auto", "ollama", True), ("auto", "openrouter", False), ("full", "ollama", False), ("short", "openrouter", True)])
def test_who_gets_them(setting, provider, short):
    class M:
        pass
    M.provider = provider
    assert brief.wanted(M(), setting) is short


def test_instructions_that_do_not_fit_are_replaced_by_the_short_ones(make):  # noqa: F811
    a = make('done "ok"\n')
    ask, systems = a.model.stream, []

    def stream(system, text, image="", max_tokens=1200, **more):
        systems.append(system)
        if len(systems) == 1:
            raise ModelError("answered 400: the prompt is longer than the context length", 400)
        yield from ask(system, text, image, **more)
    a.model.stream = stream
    assert a.run("tidy up").status == "done" and len(systems[1]) < len(systems[0]) / 10


def test_a_small_model_asks_before_it_clicks_something_else(make):  # noqa: F811
    asked = []
    a = small(make("click #1\n", ask=lambda q: (asked.append(q), "no")[1], controls=[control(1, "button", "Basket"), control(2, "button", "Account", (10, 90, 90, 120))]))
    done = did(a)
    out = a.run("Click the purple dragon")
    assert not done and asked == ['I can\'t see "purple dragon" here. Should I click "Basket"?'] and out.answer == "Okay, I left it alone."


def test_a_small_model_does_not_send_a_form_by_accident(make):  # noqa: F811
    fields = [control(1, "edit", "First name"), control(2, "edit", "Search", (10, 90, 90, 120))]
    a = small(make('type #1 "Maria\\n"\n', 'done "ok"\n', 'done "ok"\n', 'type #2 "shoes\\n"\n', 'done "ok"\n', 'done "ok"\n', controls=fields))
    done = did(a)
    a.run("my first name is Maria")
    assert done[0].text == "Maria"
    a.model.replies[:] = ['type #2 "shoes\\n"\n', 'done "ok"\n', 'done "ok"\n']
    a.run("search for shoes")
    assert done[1].text == "shoes\n"


def test_what_the_request_names_stays_on_a_short_list(monkeypatch):
    monkeypatch.setattr(agent_module.desktop, "windows", lambda minimized=False: [])
    many = [control(n, "button", f"Thing {'abcdefghij'[n % 10]}{n}", (0, n * 40, 90, n * 40 + 30)) for n in range(1, 200)] + [control(200, "button", "Checkout", (0, 8000, 90, 8030))]
    scene = Scene(window(1, "Shop", "brave.exe"), many)
    assert '"Checkout"' in agent_module.describe(scene, 40, task="go to the checkout") and '"Checkout"' not in agent_module.describe(scene, 40)
