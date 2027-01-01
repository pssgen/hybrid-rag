"""Database tests use the throwaway database from docker-compose.test.yml, never the real one."""
import os

os.environ["NEO4J_URI"] = os.getenv("TEST_NEO4J_URI", "bolt://127.0.0.1:17690")
os.environ["NEO4J_PASSWORD"] = os.getenv("TEST_NEO4J_PASSWORD", "hybridrag-test")

os.environ["WARM_UP"] = "0"
os.environ["RAG_KEYSTORE"] = "memory"  # tests never touch the real credential store

import contextlib  # noqa: E402
import json as js  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402


def fake_model(monkeypatch, reply, status=200):
    """Replaces every OpenAI-compatible endpoint. reply(system, messages) -> text, sent in small pieces. Returns the recorded calls."""
    from app import providers
    calls = []

    @contextlib.contextmanager
    def stream(method, url, headers=None, json=None, **_):
        system, *messages = json["messages"]
        calls.append((system["content"], messages, {"url": url, "headers": headers, "body": json}))
        text = reply(system["content"], messages) if status == 200 else ""
        parts = [{"choices": [{"delta": {"content": text[i:i + 7]}}]} for i in range(0, len(text), 7)] + [{"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 7}}]
        yield httpx.Response(status, request=httpx.Request(method, url), text="".join(f"data: {js.dumps(p)}\n\n" for p in parts) + "data: [DONE]\n\n")
    monkeypatch.setattr(providers.httpx, "stream", stream)
    return calls


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.db import ping
    if not ping():
        pytest.skip("Start the test database: docker compose -p hybrid-rag-test -f docker-compose.test.yml up -d")
    # a run that was cut off leaves half-done jobs and documents behind, which would otherwise resume now
    from app.db import init_schema, run
    from app.indexing import delete_document
    init_schema()
    run("MATCH (j:Job) DETACH DELETE j")
    for d in run("MATCH (d:Document) WHERE d.collection <> 'sample' RETURN d.id AS id"):
        delete_document(d["id"])
    from app.main import app
    with TestClient(app) as c:
        yield c
