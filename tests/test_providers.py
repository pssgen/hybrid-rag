import json

import httpx
import pytest

from app import providers as p

SCHEMA = {"type": "object"}


def reply(monkeypatch, *responses):
    seen, queue = [], list(responses)

    def post(url, headers=None, json=None, **_):
        seen.append({"url": url, "headers": headers, "body": json})
        status, content = queue.pop(0)
        return httpx.Response(status, request=httpx.Request("POST", url), json={"choices": [{"message": {"content": content}}], "usage": {}})
    monkeypatch.setattr(p.httpx, "post", post)
    return seen


def test_falls_back_when_an_endpoint_does_not_know_json_schema(monkeypatch):
    seen = reply(monkeypatch, (400, ""), (400, ""), (200, 'Sure!\n```json\n{"a": 1}\n```'))
    assert json.loads(p.complete_json("ollama", "m", "s", "u", SCHEMA)) == {"a": 1}
    assert [x["body"].get("response_format", {}).get("type") for x in seen] == ["json_schema", "json_object", None]
    assert seen[0]["url"].endswith(":11434/v1/chat/completions") and seen[0]["headers"] == {}


def test_missing_key_is_explained_before_any_request(monkeypatch):
    seen = reply(monkeypatch)
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    with pytest.raises(p.LLMError, match="Mistral"):
        p.complete_json("mistral", "m", "s", "u", SCHEMA)
    assert not seen


def test_no_json_is_an_error(monkeypatch):
    reply(monkeypatch, (200, "I cannot do that."))
    with pytest.raises(p.LLMError, match="usable"):
        p.complete_json("ollama", "m", "s", "u", SCHEMA)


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

    class Messages:
        def create(self, **k):
            seen.update(k)
            return type("R", (), {"stop_reason": "end_turn", "content": [type("B", (), {"type": "text", "text": '{"ok": true}'})], "usage": type("U", (), {"input_tokens": 3, "output_tokens": 2})})
    monkeypatch.setattr(anthropic, "Anthropic", lambda **k: seen.update(key=k["api_key"]) or type("C", (), {"messages": Messages()}))
    p.set_key("anthropic", "k1")
    assert p.complete_json("anthropic", "some-model", "s", "u", SCHEMA) == '{"ok": true}'
    p.set_key("anthropic", "")
    assert seen["key"] == "k1" and seen["model"] == "some-model" and seen["output_config"]["format"]["type"] == "json_schema"
