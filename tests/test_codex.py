import copy
import json
import queue
from unittest.mock import Mock

import pytest

from sightline import codex, models


@pytest.fixture
def server(monkeypatch):
    """Exercise the protocol without starting Codex or using a subscription."""
    monkeypatch.setattr(models, "CONFIG", {"OPENAI_API_KEY": "unused"})
    monkeypatch.setattr(models, "CHOICE", {})
    fake = object.__new__(codex._Server)
    fake.number, fake.inbox = 0, queue.Queue()
    fake.proc, fake.close = Mock(), Mock()
    fake.proc.poll.return_value = None
    fake.requests = []
    fake.account = {"type": "chatgpt"}
    fake.events = []

    def send(method, params=None, id=None):
        fake.requests.append((method, params))
        if id is None:
            return
        results = {
            "initialize": {}, "account/read": {"account": fake.account},
            "model/list": {"data": [{"model": "test", "displayName": "Test", "inputModalities": ["text", "image"],
                                     "supportedReasoningEfforts": [{"reasoningEffort": "low"}]}]},
            "thread/start": {"thread": {"id": "t"}}, "turn/start": {"turn": {"id": "r"}},
            "thread/unsubscribe": {},
        }
        fake.inbox.put(json.dumps({"id": id, "result": results[method]}))
        if method == "turn/start":
            for event, data in fake.events:
                fake.inbox.put(json.dumps({"method": event, "params": {"threadId": "t", "turnId": "r", **data}}))

    fake.send = send
    monkeypatch.setattr(codex, "_Server", lambda: fake)
    return fake


def test_codex_is_opt_in_and_lists_account_models(server):
    assert models.pick()[0] == "openai"
    assert "codex" not in models.SPEECH
    assert models.list_models("codex") == [models.Offer("test", "Test", vision=True, levels=["low"])]
    server.close.assert_called_once()


@pytest.mark.parametrize("account", [None, {"type": "apiKey"}])
def test_codex_requires_chatgpt_before_sending_any_input(server, account):
    server.account = account
    with pytest.raises(models.ModelError, match="codex login"):
        list(models.Model("codex").stream("system", "private", "screen"))
    assert [name for name, _ in server.requests] == ["initialize", "initialized", "account/read"]
    server.close.assert_called_once()


def answer(text):
    return [("item/started", {"item": {"type": "agentMessage", "id": "a", "phase": "final_answer"}}),
            ("item/agentMessage/delta", {"itemId": "a", "delta": text})]


def test_codex_streams_only_the_answer_and_keeps_pictures_in_order(server):
    server.events = [
        ("item/started", {"item": {"type": "agentMessage", "id": "c", "phase": "commentary"}}),
        ("item/agentMessage/delta", {"itemId": "c", "delta": "ignore\n"}),
        *answer("click #"),
        ("item/agentMessage/delta", {"itemId": "a", "turnId": "other", "delta": "9"}),
        ("item/agentMessage/delta", {"itemId": "a", "delta": "2"}),
        ("thread/tokenUsage/updated", {"tokenUsage": {"last": {"inputTokens": 5, "outputTokens": 2, "cachedInputTokens": 1}}}),
        ("turn/completed", {"turn": {"id": "r", "status": "completed"}}),
    ]
    model = models.Model("codex:test", "low")
    model.warm()
    assert list(model.stream("system", "task", "new", earlier=[("before", "old")])) == ["click #", "2"]
    calls = dict(server.requests)
    thread = calls["thread/start"]
    assert thread["ephemeral"] and thread["model"] == "test" and "system" in thread["baseInstructions"]
    assert thread["environments"] == [] and thread["sandbox"] == "read-only"
    turn = calls["turn/start"]
    assert turn["effort"] == "low"
    assert [item.get("text") or item.get("url") for item in turn["input"]] == [
        "task", "before", "data:image/jpeg;base64,old", "The screen now:", "data:image/jpeg;base64,new"]
    assert (model.timing.tokens_in, model.timing.tokens_out, model.timing.tokens_cached) == (5, 2, 1)
    assert calls["thread/unsubscribe"] == {"threadId": "t"}
    copy.copy(model).apart().close()
    server.close.assert_not_called()
    model.close()
    server.close.assert_called_once()


def test_codex_never_flushes_a_truncated_command(server):
    server.events = [*answer("click #1\nclick #"), ("turn/completed", {"turn": {"id": "r", "status": "failed"}})]
    lines = models.lines(models.Model("codex").stream("system", "task"))
    assert next(lines) == "click #1"
    with pytest.raises(models.IncompleteReply):
        next(lines)
    server.close.assert_called_once()


def test_stop_during_silent_reasoning_closes_server(server):
    model = models.Model("codex")
    server.events = [("item/started", {"item": {"type": "reasoning"}})]

    def stop():
        if model.thinking:
            raise InterruptedError

    model.tick = stop
    with pytest.raises(InterruptedError):
        next(model.stream("system", "task"))
    server.close.assert_called_once()
    assert not model.thinking
