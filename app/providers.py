"""Language model providers. Most speak the OpenAI chat format; Anthropic is called through its own SDK.

Keys are kept in the operating system's credential store (Windows Credential Manager, macOS Keychain, Secret Service),
or in memory where there is none, such as in a container. They are never returned by the API, logged or stored in Neo4j."""
import json
import os
import re
from urllib.parse import urlsplit

import httpx

from .observability import log, span

SERVICE = "hybrid-rag"
PROVIDERS = {
    "openai": {"name": "OpenAI", "url": "https://api.openai.com/v1", "keys": "https://platform.openai.com/api-keys"},
    "anthropic": {"name": "Anthropic", "url": "https://api.anthropic.com", "keys": "https://console.anthropic.com/settings/keys"},
    "google": {"name": "Google Gemini", "url": "https://generativelanguage.googleapis.com/v1beta/openai", "keys": "https://aistudio.google.com/apikey"},
    "mistral": {"name": "Mistral", "url": "https://api.mistral.ai/v1", "keys": "https://console.mistral.ai/api-keys"},
    "groq": {"name": "Groq", "url": "https://api.groq.com/openai/v1", "keys": "https://console.groq.com/keys"},
    "deepseek": {"name": "DeepSeek", "url": "https://api.deepseek.com/v1", "keys": "https://platform.deepseek.com/api_keys"},
    "xai": {"name": "xAI", "url": "https://api.x.ai/v1", "keys": "https://console.x.ai"},
    "openrouter": {"name": "OpenRouter", "url": "https://openrouter.ai/api/v1", "keys": "https://openrouter.ai/keys"},
    "together": {"name": "Together AI", "url": "https://api.together.xyz/v1", "keys": "https://api.together.ai/settings/api-keys"},
    "ollama": {"name": "Ollama", "url": os.getenv("OLLAMA_URL", "http://127.0.0.1:11434"), "local": True},
    "lmstudio": {"name": "LM Studio", "url": os.getenv("LMSTUDIO_URL", "http://127.0.0.1:1234/v1"), "local": True},
    "custom": {"name": "Other (OpenAI-compatible)", "url": "", "custom": True},
}
_memory: dict[str, str] = {}


class LLMError(RuntimeError):
    """Safe to show to the user."""


# --- keys -------------------------------------------------------------------------------------------------------
def _slot(provider, base_url=""):
    # a key for a custom endpoint belongs to that host, so changing the address never sends it somewhere else
    return f"custom:{urlsplit(base_url).netloc}" if provider == "custom" else provider


def _store():
    if os.getenv("RAG_KEYSTORE") == "memory":
        return None
    try:
        import keyring
        from keyring.backends import fail
        return None if isinstance(keyring.get_keyring(), fail.Keyring) else keyring
    except Exception:
        return None


def set_key(provider, key, base_url=""):
    slot, ks = _slot(provider, base_url), _store()
    _memory.pop(slot, None)
    if ks:
        try:
            if key:
                ks.set_password(SERVICE, slot, key)
            elif ks.get_password(SERVICE, slot):
                ks.delete_password(SERVICE, slot)
            return "saved" if key else None
        except Exception as e:
            log("keystore_failed", "providers", "WARNING", error_type=type(e).__name__)
    if key:
        _memory[slot] = key
    return "until restart" if key else None


def get_key(provider, base_url=""):
    slot, ks = _slot(provider, base_url), _store()
    if slot in _memory:
        return _memory[slot]
    if ks:
        try:
            if k := ks.get_password(SERVICE, slot):
                return k
        except Exception as e:
            log("keystore_failed", "providers", "WARNING", error_type=type(e).__name__)
    return os.getenv(f"{provider.upper()}_API_KEY") if provider != "custom" else None


# --- calls ------------------------------------------------------------------------------------------------------
def _base(provider, base_url):
    url = (base_url if provider == "custom" else PROVIDERS[provider]["url"]).rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise LLMError("Enter the address of the endpoint, starting with http:// or https://.")
    return url + "/v1" if provider == "ollama" and not url.endswith("/v1") else url


def _headers(provider, base_url, key=None):
    key = key or get_key(provider, base_url)
    if not key and not (PROVIDERS[provider].get("local") or PROVIDERS[provider].get("custom")):
        raise LLMError(f"Add an API key for {PROVIDERS[provider]['name']} in Model settings.")
    return {"authorization": f"Bearer {key}"} if key else {}


def _explain(name, e):
    if isinstance(e, httpx.HTTPStatusError):
        c = e.response.status_code
        return {401: f"{name} rejected the API key.", 403: f"{name} refused access with this key.", 404: f"{name} does not know this model or address.",
                429: f"{name} is limiting requests or the account has no credit left. Try again later."}.get(c, f"{name} answered with error {c}.")
    if isinstance(e, httpx.TimeoutException):
        return f"{name} took too long to answer."
    return f"{name} is not reachable. Check the address and that it is running."


def list_models(provider, base_url="", key=None):
    """Model names, which doubles as the connection test."""
    name = PROVIDERS[provider]["name"]
    if provider == "anthropic":
        import anthropic
        k = key or get_key(provider)
        if not k:
            raise LLMError("Add an API key for Anthropic in Model settings.")
        try:
            return [m.id for m in anthropic.Anthropic(api_key=k, timeout=15, max_retries=1).models.list(limit=100)]
        except anthropic.AuthenticationError as e:
            raise LLMError("Anthropic rejected the API key.") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"Anthropic answered with error {e.status_code}.") from e
        except anthropic.AnthropicError as e:
            raise LLMError("Anthropic is not reachable.") from e
    try:
        r = httpx.get(_base(provider, base_url) + "/models", headers=_headers(provider, base_url, key), timeout=15)
        r.raise_for_status()
        ids = [m["id"].removeprefix("models/") for m in r.json()["data"]]
    except httpx.HTTPError as e:
        raise LLMError(_explain(name, e)) from e
    except (ValueError, KeyError, TypeError) as e:
        raise LLMError(f"{name} did not return a list of models. Is the address right?") from e
    skip = re.compile(r"embed|whisper|tts|dall-e|moderation|image|audio|realtime|transcri|rerank|guard", re.I)
    return sorted(i for i in ids if not skip.search(i))


def is_local(provider, base_url=""):
    return bool(PROVIDERS[provider].get("local")) or provider == "custom" and urlsplit(base_url).hostname in ("localhost", "127.0.0.1", "::1", "host.docker.internal")


def complete(st, system, messages, on_text=None, max_tokens=None):
    """One reply as text. on_text(text so far) is called while it is being written."""
    name = PROVIDERS[st.provider]["name"]
    with span("llm_generate", "llm", provider=st.provider, model=st.model) as s:
        text, usage = (_anthropic if st.provider == "anthropic" else _openai)(st, name, system, messages, on_text or (lambda _: None), max_tokens)
        s.set(input_tokens=usage[0], output_tokens=usage[1])
    if not text.strip():
        raise LLMError(f"{name} returned an empty answer. Try another model.")
    return text.strip()


def _openai(st, name, system, messages, on_text, max_tokens):
    url, headers, local = _base(st.provider, st.base_url) + "/chat/completions", _headers(st.provider, st.base_url), is_local(st.provider, st.base_url)
    body = {"model": st.model, "messages": [{"role": "system", "content": system}, *messages], "stream": True}
    # the same question should give the same answer, and a small model must not ramble; some hosted models refuse these settings
    extra = {"temperature": 0, "max_tokens": max_tokens or 220, "stream_options": {"include_usage": True}} if local else {"stream_options": {"include_usage": True}}
    for more in (extra, {}):
        try:
            with httpx.stream("POST", url, headers=headers, json={**body, **more}, timeout=httpx.Timeout(600 if local else 120, connect=8)) as r:
                if r.status_code in (400, 422) and more:
                    continue
                r.raise_for_status()
                text, usage = "", {}
                for line in r.iter_lines():
                    if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                        continue
                    j = json.loads(line[5:])
                    if j.get("error"):
                        raise LLMError(f"{name} stopped with an error.")
                    usage = j.get("usage") or usage
                    if part := ((j.get("choices") or [{}])[0].get("delta") or {}).get("content"):
                        text += part
                        on_text(text)
                return text, (usage.get("prompt_tokens"), usage.get("completion_tokens"))
        except httpx.HTTPError as e:
            raise LLMError(_explain(name, e)) from e
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
            raise LLMError(f"{name} returned an answer in an unknown format.") from e


def _anthropic(st, name, system, messages, on_text, max_tokens):
    import anthropic
    key = get_key("anthropic")
    if not key:
        raise LLMError("Add an API key for Anthropic in Model settings.")
    try:
        with anthropic.Anthropic(api_key=key, timeout=120).messages.stream(model=st.model, max_tokens=16000, system=system, messages=messages) as r:
            text = ""
            for part in r.text_stream:
                text += part
                on_text(text)
            end = r.get_final_message()
    except anthropic.AuthenticationError as e:
        raise LLMError("Anthropic rejected the API key.") from e
    except anthropic.RateLimitError as e:
        raise LLMError("Anthropic is limiting requests. Try again later.") from e
    except anthropic.NotFoundError as e:
        raise LLMError("Anthropic does not know this model.") from e
    except anthropic.APIStatusError as e:
        raise LLMError(f"Anthropic answered with error {e.status_code}.") from e
    except anthropic.AnthropicError as e:
        raise LLMError("Anthropic is not reachable.") from e
    if end.stop_reason != "end_turn":
        raise LLMError(f"Anthropic stopped without a full answer ({end.stop_reason}).")
    return text, (end.usage.input_tokens, end.usage.output_tokens)
