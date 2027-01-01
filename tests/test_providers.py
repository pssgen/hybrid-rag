import httpx
import pytest

from app import providers as p
from app.settings import AppSettings
from tests.conftest import fake_model

def st(provider="ollama", **k):
    return AppSettings(provider=provider, model="m", **k)


def ask(s, **k):
    return p.complete(s, "sys", [{"role": "user", "content": "u"}], **k)


def test_replies_are_streamed(monkeypatch):
    calls, seen = fake_model(monkeypatch, lambda s, m: "One two three four"), []
    assert ask(st(), on_text=seen.append) == "One two three four"
    assert len(seen) == 3 and seen[-1] == "One two three four" and seen[1].startswith(seen[0])
    body = calls[0][2]["body"]
    assert calls[0][2]["url"].endswith(":11434/v1/chat/completions") and calls[0][2]["headers"] == {} and body["temperature"] == 0 and body["max_tokens"]


def test_simpler_request_when_an_endpoint_refuses_a_setting(monkeypatch):
    calls = fake_model(monkeypatch, lambda s, m: "", 400)
    with pytest.raises(p.LLMError, match="error 400"):
        ask(st())
    assert len(calls) == 2 and "temperature" not in calls[1][2]["body"]


def test_missing_key_is_explained_before_any_request(monkeypatch):
    calls = fake_model(monkeypatch, lambda s, m: "x")
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    with pytest.raises(p.LLMError, match="Mistral"):
        ask(st("mistral"))
    assert not calls


def test_an_empty_reply_is_an_error(monkeypatch):
    fake_model(monkeypatch, lambda s, m: " ")
    with pytest.raises(p.LLMError, match="empty"):
        ask(st())


def test_environment_key_is_used_and_saved_key_wins(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "env-key")
    assert p.get_key("groq") == "env-key"
    assert p.set_key("groq", "typed") == "until restart" and p.get_key("groq") == "typed"
    p.set_key("groq", "")
    assert p.get_key("groq") == "env-key"


def test_model_list_hides_models_that_cannot_chat(monkeypatch):
    monkeypatch.setattr(p.httpx, "get", lambda url, **k: httpx.Response(200, request=httpx.Request("GET", url), json={"data": [{"id": "models/chat-b"}, {"id": "chat-a"}, {"id": "text-embedding-3"}]}))
    assert p.list_models("ollama") == ["chat-a", "chat-b"]


def test_anthropic_goes_through_its_own_sdk(monkeypatch):
    import anthropic
    seen = {}

    class Stream:
        text_stream = ["Hel", "lo"]

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def get_final_message(self):
            return type("R", (), {"stop_reason": "end_turn", "usage": type("U", (), {"input_tokens": 3, "output_tokens": 2})})
    monkeypatch.setattr(anthropic, "Anthropic", lambda **k: seen.update(key=k["api_key"]) or type("C", (), {"messages": type("M", (), {"stream": lambda self, **k: seen.update(k) or Stream()})()}))
    p.set_key("anthropic", "k1")
    parts = []
    assert ask(st("anthropic"), on_text=parts.append) == "Hello" and parts == ["Hel", "Hello"]
    p.set_key("anthropic", "")
    assert seen["key"] == "k1" and seen["model"] == "m" and seen["system"] == "sys"


def test_settings_of_an_older_version_keep_what_still_exists():
    from app.settings import _known
    old = {**AppSettings(provider="ollama", model="m").model_dump(), "orchestrate": True, "min_confidence": 0.4}
    old["retrieval"] |= {"adaptive": True, "context_tokens": 1100, "top_k": 9}
    new = AppSettings(**_known(AppSettings, old))
    assert new.model == "m" and new.retrieval.top_k == 9
