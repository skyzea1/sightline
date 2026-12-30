import pytest

from sightline import models
from sightline.models import Model, levels_of, nearest


def test_nearest_effort():
    assert nearest("high", ["none", "low", "high", "max"]) == "high"
    assert nearest("medium", ["none", "low", "high", "max"]) == "low"      # never more than was asked for
    assert nearest("none", ["low", "medium", "high"]) == "low"
    assert nearest("", ["none", "low"]) == "none"
    assert nearest("high", []) == ""


def test_efforts_of_providers():
    assert levels_of("deepseek", "deepseek-flash") == ["none", "low", "high", "max"]
    assert "none" not in levels_of("moonshot", "kimi-k3.2-flash")
    assert "minimal" not in levels_of("gemini", "gemini-4-pro")
    assert levels_of("anthropic", "claude-haiku-5-5") == []


def test_each_provider_hears_the_effort_its_own_way(monkeypatch):
    monkeypatch.setattr(models, "CONFIG", {p.key: "k" for p in models.PROVIDERS.values() if p.key})
    monkeypatch.setattr(models, "CHOICE", {})
    assert Model("openrouter:a/b", "low").extra["reasoning"] == {"effort": "low"}
    assert Model("openrouter:a/b", "none").extra["reasoning"] == {"enabled": False}
    assert Model("deepseek", "none").extra == {"thinking": {"type": "disabled"}}
    assert Model("deepseek", "high").extra == {"thinking": {"type": "enabled"}, "reasoning_effort": "high"}
    assert Model("groq:x", "medium").extra == {"reasoning_effort": "medium"}
    assert Model("anthropic", "high").extra == {}
    assert Model("deepseek", "high")._length(1200) == 13200                # thinking gets room of its own
    assert Model("deepseek", "high", {"most": 8000})._length(1200) == 8000


def test_a_key_is_saved_without_touching_the_rest(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("# note\nGROQ_API_KEY=old\nSIGHTLINE_VISION=never\n", encoding="utf-8")
    monkeypatch.setattr(models, "ENV", env)
    monkeypatch.setattr(models, "CONFIG", {})
    models.save_env("GROQ_API_KEY", " new \n")
    models.save_env("OPENAI_API_KEY", "x")
    from sightline import secrets
    assert env.read_text(encoding="utf-8").splitlines() == ["# note", "SIGHTLINE_VISION=never"]
    assert models.CONFIG["GROQ_API_KEY"] == "new" and models.CONFIG["OPENAI_API_KEY"] == "x"
    assert secrets.load_vault(secrets.vault_for(env)) == {"GROQ_API_KEY": "new", "OPENAI_API_KEY": "x"}
    for wrong in ("", "two words", "a\nB=c"):
        try:
            models.save_env("GROQ_API_KEY", wrong)
            raise AssertionError(wrong)
        except ValueError:
            pass


def test_a_host_that_refuses_pictures_gets_the_words_alone(monkeypatch):
    import httpx
    import json
    monkeypatch.setitem(models.CONFIG, "OPENROUTER_API_KEY", "x")
    asked, broken = [], False

    def handle(request):
        content = json.loads(request.content)["messages"][1]["content"]
        asked.append(content)
        if broken or isinstance(content, list):
            return httpx.Response(400, json={"error": {"message": "The worker rejected the request. Check its input and parameters."}})
        return httpx.Response(200, text='data: {"choices": [{"delta": {"content": "look"}}]}\n\ndata: [DONE]\n')

    def fresh():
        m = Model("openrouter:deepseek/deepseek-v4.1-flash-1214")
        m.http = httpx.Client(transport=httpx.MockTransport(handle))
        m.vision = True
        return m
    m = fresh()
    assert "".join(m.stream("s", "what now", "abcd")) == "look"
    assert isinstance(asked[0], list) and asked[1:] == ["what now" + models.UNSENT] and not m.vision
    broken, m = True, fresh()                 # refused without the picture too: then that was not the reason
    with pytest.raises(models.ModelError):
        "".join(m.stream("s", "what now", "abcd"))
    assert m.vision
