"""Downloads, finding files, buttons in other languages, and a question in the middle of a task."""
import os
import time
from types import SimpleNamespace

import pytest

from test_goal import make  # noqa: F401 - make is a fixture
from sightline.allow import foreign, kinds
from sightline.files import Downloads, find
from sightline.runner import LOADS, Result, Runner
from sightline.script import parse


def test_it_knows_what_has_arrived_and_what_is_still_coming(tmp_path):
    (tmp_path / "old.pdf").write_text("old")
    d = Downloads(tmp_path)
    assert d.tell() == ""
    (tmp_path / "report.xls").write_text("")                 # Firefox: an empty file and the part beside it
    (tmp_path / "report.xls.part").write_text("ab")
    assert d.news() == ([], ["report.xls.part"])
    (tmp_path / "report.xls.part").unlink()
    (tmp_path / "report.xls").write_text("x" * 2500)
    assert d.news() == ([("report.xls", 2500)], []) and "report.xls (2 KB)" in d.tell() and "old.pdf" not in d.tell()
    d.begin()
    assert d.tell() == "" and Downloads(tmp_path / "nowhere").tell() == ""


@pytest.fixture
def runner(tmp_path):
    r = Runner.__new__(Runner)
    r.downloads, r.hurry, r._waited, r._forever = Downloads(tmp_path), False, True, set()
    r.watch = SimpleNamespace(check=lambda *a: "")
    r.hands = SimpleNamespace(sleep=time.sleep, meddled=False)
    r.eyes = SimpleNamespace(scene=lambda hwnd=0: SimpleNamespace(controls=[], readable=True, window=None))
    r.on_timer = lambda left, what: None
    return r


def test_waiting_for_a_download(runner, tmp_path):
    result = runner.do_wait(parse("wait download 1"))
    assert result.status == "fail" and "no new file" in result.note
    (tmp_path / "a.csv.crdownload").write_text("a")
    result = runner.do_wait(parse("wait download 1"))
    assert result.status == "fail" and "still downloading" in result.note
    os.rename(tmp_path / "a.csv.crdownload", tmp_path / "a.csv")
    result = runner.do_wait(parse("wait download"))
    assert result.status == "ok" and result.proves and "a.csv" in result.note
    runner._waited = True
    result = runner.do_wait(parse("wait download 1"))        # the next export: the first file does not count again
    assert result.status == "fail" and "no other new file" in result.note
    (tmp_path / "b.csv").write_text("b")
    result = runner.do_wait(parse("wait download"))
    assert result.status == "ok" and "b.csv" in result.note and "a.csv" not in result.note


def test_no_click_while_the_page_is_loading(runner):
    shown = [["加载中…"], ["加载中…"], ["用户分析"]]
    runner.eyes = SimpleNamespace(scene=lambda: SimpleNamespace(controls=[SimpleNamespace(name=n) for n in (shown.pop(0) if len(shown) > 1 else shown[0])]))
    runner._loaded()
    assert shown == [["用户分析"]]
    for words in ("Loading...", "Loading", "Please wait", "加载中", "Cargando…"):
        assert LOADS.fullmatch(words), words
    for words in ("Loading dock", "Downloads", "Unloading", "Wait"):
        assert not LOADS.fullmatch(words), words


def test_a_question_that_comes_up_ends_the_wait(runner):
    runner.watch.check = lambda *a: 'a window came up: "Save As"'
    result = runner.do_wait(parse("wait download 5"))
    assert result.status == "fail" and "Save As" in result.note


def test_finding_files(tmp_path):
    (tmp_path / "Work" / "node_modules").mkdir(parents=True)
    (tmp_path / "Work" / "Invoice March 2026.pdf").write_text("x")
    (tmp_path / "Work" / "node_modules" / "invoice march.js").write_text("x")
    (tmp_path / "invoice.txt").write_text("x")
    assert [p.name for p, *_ in find("invoice march", [tmp_path])] == ["Invoice March 2026.pdf"]
    assert {p.name for p, *_ in find("INVOICE", [tmp_path])} == {"Invoice March 2026.pdf", "invoice.txt"}
    assert not find("holiday", [tmp_path]) and len(find("", [tmp_path])) == 2


def test_the_words_for_waiting():
    assert parse("wait download").words == ("download",) and parse("wait for the download 90").amount == 90
    assert parse('wait "Download" 20').text == "Download" and parse("wait 2").amount == 2000
    assert parse('files "tax 2025"').text == "tax 2025" and parse("files").text == ""


def test_risky_buttons_in_other_languages():
    for word, kind in (("群发", "send"), ("群发消息", "send"), ("发送", "send"), ("删除", "delete"), ("发表", "post"), ("立即支付", "pay"), ("送信", "send"), ("삭제", "delete"),
                       ("Eliminar cuenta", "delete"), ("Supprimer", "delete"), ("Löschen", "delete"), ("Оплатить", "pay"), ("确认", "confirm")):
        assert kind in kinds(word) and foreign(word), word
    for word in ("已发送", "发表记录", "下载数据明细", "确定", "取消", "数据", "不同意", "Descargar", "Save"):
        assert not foreign(word), word


def test_a_question_does_not_end_the_task_it_interrupted(make):  # noqa: F811
    said = []
    a = make('done "12,806 users."\n', 'click "Button 1"\n', 'done "Exported."\n', 'done "Exported."\n')
    a.say = said.append
    a.runner.run = lambda action: Result("ok", "fine", proves=True)
    out = a.run("how many users are there?", during="export the data as Excel")
    assert said == ["12,806 users."] and out.status == "done" and out.answer == "Exported." and out.actions == 1
    assert "export the data as Excel" in a.model.asked[1][0] and "how many users are there?" in a.model.asked[1][0]


@pytest.mark.parametrize("words", ["why are you doing that?", "what is the weather instead?", "write the weather in the search field"])
def test_other_words_are_left_to_the_model(make, words):  # noqa: F811
    a = make('done "Sorry, I left it."\n')
    out = a.run(words, during="export the data")
    assert out.answer == "Sorry, I left it." and len(a.model.asked) == 1


def test_the_model_is_told_which_file_came(make, tmp_path):  # noqa: F811
    a = make('click "Button 1"\n', 'done "ok"\n', 'done "ok"\n')
    a.runner.downloads = Downloads(tmp_path)

    def run(action):
        (tmp_path / "users.xls").write_text("x")
        return Result("ok", "fine")
    a.runner.run = run
    a.run("export the users")
    assert "Downloads folder" not in a.model.asked[0][0] and "users.xls" in a.model.asked[1][0]
