"""End to end through HTTP, against the throwaway database."""
import json
import threading
import time
import uuid

import httpx
import pytest

from app import indexing as ix, jobs, providers
from app.db import run

dumps = json.dumps  # the fake endpoint has a parameter called json
TAG = "ZQ" + uuid.uuid4().hex[:6].upper() + "9"
COL = "t" + uuid.uuid4().hex[:8]
DOC = f"""# {TAG} Notes
## {TAG} Probe
The {TAG} probe was calibrated by Team Zephyrine in March 2024.

## Team Zephyrine
Team Zephyrine is led by Quillon Marsh and works in Trondheim.

## Costs
Table 1: Cost of the {TAG} probe

| Item | 2023 (EUR) | 2024 (EUR) |
|---|---|---|
| Housing | 120 | 150 |
| Sensor | 300 | 280 |
"""


def finish(client, res):
    js = jobs.wait([x["job"] for x in res if x.get("job")], 90)
    assert all(j["status"] == "done" for j in js), js
    return js


def upload(client, name, data, col=COL):
    return client.post("/api/documents", files=[("files", (name, data))], data={"collection": col}).json()


@pytest.fixture(scope="module")
def doc(client):
    res = upload(client, f"{TAG}.md", DOC.encode())
    finish(client, res)
    yield res[0]["id"]
    client.delete(f"/api/documents/{res[0]['id']}")


def ask(client, q, **k):
    lines = [json.loads(x) for x in client.post("/api/ask", json={"question": q, "filters": {"collection": COL}, **k}).text.splitlines()]
    return {x["event"]: x["data"] for x in lines}


def test_question_over_two_sections_with_citations_and_trace(client, doc):
    a = ask(client, f"Who leads the team that calibrated {TAG}?")["answer"]
    assert a["answerable"] and "Quillon Marsh" in a["answer"] and all(c["status"] == "verified" for c in a["claims"])
    c = next(c for c in a["claims"] if "Quillon" in c["text"])
    full = ix.load_doc(doc).text
    assert full[c["doc_start"]:c["doc_end"]] == c["quote"]  # the citation points at exact characters of the document
    t = client.get(f"/api/traces/{a['trace_id']}").json()
    d = t["detail"]
    assert d["hops"][0]["answer"] == "Team Zephyrine" and set(d["queries"][0]["results"]) == {"vector", "bm25", "exact", "graph"}
    assert d["rounds"][0]["reranked"][0]["score"] is not None and d["context"] and d["answer"]["claims"][0]["checks"]["quote_in_source"]
    names = {s["name"] for s in t["spans"]}
    assert {"choose_strategy", "understand_query", "search_vector", "search_bm25", "search_graph", "fuse", "rerank", "build_context", "read_answer", "verify_claims", "find_conflicts", "save_provenance"} <= names
    # answer -> claim -> passage -> document, as a path in the graph
    assert run("""MATCH (:Question)-[:HAS_RUN]->(r:RetrievalRun {id:$id})-[:PRODUCED]->(:Claim {status:'verified'})-[:CITES]->(c:Chunk)<-[:HAS_CHUNK]-(d:Document {id:$d}) RETURN count(*) AS n""", id=a["trace_id"], d=doc)[0]["n"]


def test_table_answers_are_calculated_from_cells(client, doc):
    a = ask(client, f"What is the total 2024 cost of the {TAG} probe?")["answer"]
    assert a["answer"] == "430 EUR" and a["claims"][0]["method"] == "calculation" and len(a["claims"][0]["cells"]) == 2


@pytest.mark.parametrize("q", ["What is the capital of Mongolia?", f"Who designed the {TAG} probe's logo?", "What caused INC-0000?"])
def test_refuses_without_evidence(client, doc, q):
    a = ask(client, q)["answer"]
    assert not a["answerable"] and "sufficient evidence" in a["answer"] and a["reason"] and not a["claims"]


def test_sources_appear_before_the_answer_and_repeats_are_instant(client, doc):
    q = {"question": f"Who calibrated the {TAG} probe exactly?", "filters": {"collection": COL}}
    events = [json.loads(x)["event"] for x in client.post("/api/ask", json=q).text.splitlines()]
    assert events.index("sources") < events.index("draft") < events.index("answer") and events.count("answer") == 1
    t0 = time.time()
    again = [json.loads(x) for x in client.post("/api/ask", json=q).text.splitlines()]
    assert [x["event"] for x in again] == ["answer"] and again[0]["data"]["cached"] and time.time() - t0 < 1
    res = upload(client, "extra.md", f"# Extra\nThe {TAG} probe is blue.\n".encode())  # a changed library must not serve old answers
    finish(client, res)
    assert len(client.post("/api/ask", json=q).text.splitlines()) > 1
    client.delete(f"/api/documents/{res[0]['id']}")


def test_follow_up_question(client, doc):
    assert "Trondheim" in ask(client, "Where does it work?", previous="Who leads Team Zephyrine?")["answer"]["answer"]


def test_conflict_between_documents(client, doc):
    res = upload(client, "other.md", f"# Memo\n## {TAG} Probe\nThe {TAG} probe was calibrated by Team Aldebaran in March 2024.\n".encode())
    finish(client, res)
    try:
        a = ask(client, f"Who calibrated the {TAG} probe?")["answer"]
        assert a["answerable"] and a["conflicts"] and {a["conflicts"][0]["title"]} <= {"other", TAG}
    finally:
        client.delete(f"/api/documents/{res[0]['id']}")


class FakeModel:
    """Stands in for an OpenAI-compatible endpoint."""

    def __init__(self, answer, status=200):
        self.answer, self.status, self.seen = answer, status, []

    def post(self, url, headers=None, json=None, **_):
        self.seen.append({"url": url, "auth": (headers or {}).get("authorization"), "body": json})
        req = httpx.Request("POST", url)
        if self.status != 200:
            return httpx.Response(self.status, request=req)
        return httpx.Response(200, request=req, json={"choices": [{"message": {"content": dumps(self.answer)}}], "usage": {"prompt_tokens": 11, "completion_tokens": 7}})


@pytest.fixture
def model(client, monkeypatch):
    """Configures a custom endpoint and removes it again."""
    def setup(answer, status=200):
        fake = FakeModel(answer, status)
        monkeypatch.setattr(providers.httpx, "post", fake.post)
        r = client.put("/api/model", json={"provider": "custom", "model": "m1", "base_url": "http://llm.test/v1", "key": "sk-secret-777"})
        assert r.status_code == 200 and "sk-secret-777" not in r.text
        return fake
    yield setup
    client.put("/api/model", json={"provider": "custom", "model": "m1", "base_url": "http://llm.test/v1", "key": ""})
    client.put("/api/model", json={"provider": ""})


def test_model_answers_are_verified(client, doc, model):
    fake = model({"answerable": True, "claims": [{"text": f"The {TAG} probe was calibrated by Team Zephyrine.", "source": 1, "quote": "was calibrated by Team Zephyrine"}]})
    a = ask(client, f"Who calibrated the {TAG} probe?")["answer"]
    assert a["answerable"] and a["provider"] == "model" and a["claims"][0]["status"] == "verified"
    assert fake.seen[0]["url"] == "http://llm.test/v1/chat/completions" and fake.seen[0]["auth"] == "Bearer sk-secret-777" and fake.seen[0]["body"]["response_format"]["json_schema"]["strict"]
    s = next(s for s in client.get(f"/api/traces/{a['trace_id']}").json()["spans"] if s["name"] == "llm_generate")
    assert s["attrs"]["input_tokens"] == 11 and s["attrs"]["output_tokens"] == 7


def test_fabricating_model_is_caught_and_reported(client, doc, model):
    model({"answerable": True, "claims": [{"text": f"The {TAG} probe was calibrated by NASA.", "source": 1, "quote": "calibrated by NASA"}, {"text": "It costs 999 euros.", "source": 7, "quote": "999"}]})
    a = ask(client, f"Who calibrated the {TAG} probe?")["answer"]
    assert "NASA" not in a["answer"] and "999" not in a["answer"] and len(a["rejected"]) == 2 and "Zephyrine" in a["answer"]  # the real sentence is quoted instead
    assert any("NASA" in x for x in a["account"]["unconfirmed"]) and any("2 withheld" in x["text"] for x in a["account"]["steps"])


@pytest.mark.parametrize("status,words", [(401, "rejected the API key"), (429, "limiting requests"), (500, "error 500")])
def test_failing_model_falls_back_to_quoting_and_says_so(client, doc, model, status, words):
    model({}, status)
    a = ask(client, f"Who calibrated the {TAG} probe?")["answer"]
    assert a["answerable"] and "Zephyrine" in a["answer"]
    assert any(words in x["text"] and x["state"] == "failed" for x in a["account"]["steps"])


def test_key_stays_on_the_server(client, doc, model):
    model({"answerable": False, "claims": []})
    a = ask(client, f"Who calibrated the {TAG} probe?")["answer"]
    seen = client.get("/api/model").text + client.get("/api/settings").text + client.get("/api/logs?limit=1000").text + client.get(f"/api/traces/{a['trace_id']}").text + json.dumps(run("MATCH (s:Settings) RETURN s.json AS j"))
    assert "sk-secret-777" not in seen and next(p for p in client.get("/api/model").json()["providers"] if p["id"] == "custom")["has_key"]
    # a key saved for one custom host is not used for another
    assert providers.get_key("custom", "http://other.test/v1") is None


def test_model_settings_validation(client):
    assert client.put("/api/model", json={"provider": "nope", "model": "x"}).status_code == 400
    assert client.put("/api/model", json={"provider": "openai", "model": ""}).status_code in (400, 422)
    assert client.put("/api/model", json={"provider": "custom", "model": "x", "base_url": "ftp://x"}).status_code in (400, 422)
    assert client.post("/api/model/list", json={"provider": "custom", "base_url": "http://127.0.0.1:9/v1"}).status_code == 502
    assert client.get("/api/model").json()["provider"] == ""


def test_orchestrator_explains_itself(client, doc):
    out = ask(client, f"Who leads the team that calibrated {TAG}?")
    acc = out["answer"]["account"]
    t = client.get(f"/api/traces/{out['answer']['trace_id']}").json()["detail"]
    assert t["plan"]["strategy"] == "chain" and "depends on another fact" in acc["steps"][0]["text"]
    assert any("Team Zephyrine" in s["text"] for s in acc["steps"]) and any("confirmed" in s["text"] for s in acc["steps"]) and not acc["unconfirmed"]


def test_orchestrator_retries_with_a_model_and_reports_it(client, doc, model):
    model({"answerable": False, "claims": []})
    a = ask(client, "Where was Team Zephyrine founded?")["answer"]
    t = client.get(f"/api/traces/{a['trace_id']}").json()["detail"]
    assert len(t["attempts"]) >= 2 and a["account"]["retries"] >= 1
    assert sum(s["state"] == "retry" for s in a["account"]["steps"]) == a["account"]["retries"]
    assert any("founded" in x for x in a["account"]["unconfirmed"])


def test_unrelated_questions_are_refused_without_a_second_search(client, doc):
    a = ask(client, "What is the capital of Mongolia?")["answer"]
    assert not a["answerable"] and a["account"]["retries"] == 0


def test_orchestrator_does_not_retry_for_codes_that_exist_nowhere(client, doc):
    a = ask(client, "What caused INC-0000?")["answer"]
    assert a["account"]["retries"] == 0 and "INC-0000" in a["reason"]


def test_chunking_is_chosen_per_document(client, doc):
    from app.chunking import choose_strategy
    from app.extraction import extract
    from app.settings import AppSettings
    pick = lambda name, data: choose_strategy(extract(name, data.encode(), AppSettings()))[0]
    assert pick("a.py", "def f():\n    return 1\n" * 30) == "code" and pick("a.csv", "a,b\n" + "x,1\n" * 30) == "table"
    assert pick("a.txt", "This is one long sentence about valves and pumps. " * 300) == "parent_child"
    d = next(d for d in client.get("/api/documents").json() if d["id"] == doc)
    assert d["chunking"]["strategy"] == "structure" and "headings" in d["chunking"]["reason"]


def test_strategy_switch_keeps_both_indexes(client, doc):
    from app.settings import ChunkConfig
    cfg = ChunkConfig(strategy="parent_child", size=30, overlap=0, parent_size=200)
    pid = ix.sync_profile(cfg, COL)
    assert run("MATCH (c:Chunk {profile:$p})-[:CHILD_OF]->(:Chunk) RETURN count(c) AS n", p=pid)[0]["n"] and ix.missing_documents(pid, COL) == []
    old = run("MATCH (c:Chunk {doc:$d}) WHERE c.profile <> $p RETURN count(c) AS n", d=doc, p=pid)[0]["n"]
    assert old and client.delete(f"/api/profiles/{pid}").status_code == 200
    assert run("MATCH (c:Chunk {doc:$d}) RETURN count(c) AS n", d=doc)[0]["n"] == old


def test_failed_file_does_not_stop_others_and_duplicates_are_skipped(client, doc):
    r = client.post("/api/documents", files=[("files", ("x.exe", b"no")), ("files", ("empty.txt", b"")), ("files", (f"{TAG}.md", DOC.encode()))], data={"collection": COL}).json()
    assert r[0]["error"] and r[1]["error"] and r[2]["duplicate"]
    bad = upload(client, "broken.pdf", b"%PDF-1.4 broken")
    j = jobs.wait([bad[0]["job"]], 30)[0]
    assert j["status"] == "failed" and "damaged" in j["error"] and j["attempts"] == 1  # no pointless retries
    assert client.delete(f"/api/jobs/{j['id']}").status_code == 200


def test_transient_failure_is_retried(client, monkeypatch):
    calls = []

    def flaky(jid, **_):
        calls.append(1)
        if len(calls) < 2:
            raise ConnectionError("blip")
        return {"ok": True}
    monkeypatch.setitem(jobs.HANDLERS, "flaky", flaky)
    j = jobs.wait([jobs.enqueue("flaky", "flaky test")], 30)[0]
    assert j["status"] == "done" and j["attempts"] == 2


def test_interrupted_ingestion_resumes_after_restart(client):
    """A crash in the middle: the job is 'running' with a half-written index. A restart must finish it, without duplicates."""
    jobs.stop()
    try:
        res = upload(client, "crash.md", f"# Crash\nThe {TAG} crash note mentions Ulriken.\n".encode())
        job = jobs.claim()
        assert job["id"] == res[0]["job"]
        p = json.loads(job["payload"])
        from app.extraction import extract
        from app.settings import get_settings
        ix.store_document(p["doc_id"], p["title"], p["filename"], p["collection"], p["sha"], extract("crash.md", b"# Crash\nhalf", get_settings()))
    finally:
        jobs.start()
    assert jobs.wait([job["id"]], 60)[0]["status"] == "done"
    n = run("MATCH (d:Document {id:$d})-[:HAS_CHUNK]->(c) RETURN count(c) AS n, collect(c.text)[0] AS t", d=p["doc_id"])[0]
    assert n["n"] == 1 and "Ulriken" in n["t"]
    client.delete(f"/api/documents/{p['doc_id']}")


def test_concurrent_questions_keep_their_traces_apart(client, doc):
    qs, out = ["Who leads Team Zephyrine?", f"Who calibrated the {TAG} probe?", "Where does Team Zephyrine work?", "What is the capital of Mongolia?"], {}
    ts = [threading.Thread(target=lambda q=q: out.update({q: ask(client, q)["answer"]})) for q in qs]
    [t.start() for t in ts]
    [t.join(120) for t in ts]
    assert [out[q]["answerable"] for q in qs] == [True, True, True, False] and len({a["trace_id"] for a in out.values()}) == 4
    for q, a in out.items():
        t = client.get(f"/api/traces/{a['trace_id']}").json()
        assert t["title"] == q and sum(s["name"] == "fuse" for s in t["spans"]) <= 8


def test_large_document(client):
    text = "# Big\n" + "\n\n".join(f"## Item {i}\nEntry {i} of the register describes valve V-{i:04} installed at position {i * 3}." for i in range(1500))
    t0 = time.time()
    res = upload(client, "big.md", text.encode())
    finish(client, res)
    took = time.time() - t0
    a = ask(client, "At which position is valve V-1234 installed?")["answer"]
    assert "3702" in a["answer"], a
    client.delete(f"/api/documents/{res[0]['id']}")
    assert took < 90


def test_deleting_removes_everything(client):
    res = upload(client, "gone.md", f"# Gone\nThe Xylophantic Gizmoid{TAG} was built by Team Vanishing Point.\n".encode())
    finish(client, res)
    d = res[0]["id"]
    assert run("MATCH (e:Entity) WHERE e.name CONTAINS 'Vanishing' RETURN count(e) AS n")[0]["n"]
    client.delete(f"/api/documents/{d}")
    assert not run("MATCH (n) WHERE n.id STARTS WITH $d OR n.doc=$d RETURN n LIMIT 1", d=d) and not run("MATCH (e:Entity) WHERE e.name CONTAINS 'Vanishing' RETURN e.name AS n")
    assert client.delete(f"/api/documents/{d}").status_code == 404


def test_first_version_documents_are_migrated(client):
    words = [f"w{i}" for i in range(250)]
    run("""CREATE (d:Document {id:'legacytest', title:'Legacy paper', created:datetime()}) WITH d UNWIND $c AS c
           CREATE (d)-[:HAS_CHUNK]->(:Chunk {id:'legacytest:'+c.pos, pos:c.pos, heading:'', title:'Legacy paper', text:c.text})""",
        c=[{"pos": 0, "text": " ".join(words[:130])}, {"pos": 1, "text": " ".join(words[105:235])}, {"pos": 2, "text": " ".join(words[210:])}])
    assert "legacytest" in ix.migrate_phase1()
    assert ix.load_doc("legacytest").text.split() == words  # nothing lost, nothing repeated
    assert ix.migrate_phase1() == []
    client.delete("/api/documents/legacytest")


def test_settings_validation(client):
    s = client.get("/api/settings").json()["settings"]
    assert client.put("/api/settings", json={**s, "chunking": {**s["chunking"], "size": 50, "overlap": 60}}).status_code == 422
    assert client.put("/api/settings", json={**s, "surprise": 1}).status_code == 422


def test_question_text_is_not_logged(client, doc):
    secret = f"Who is Zanzibarian{TAG}?"
    ask(client, secret)
    assert "Zanzibarian" not in client.get("/api/logs?limit=1000").text


def test_other_websites_are_refused(client):
    assert client.post("/api/sample", headers={"origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/stats", headers={"host": "evil.example"}).status_code == 400


def test_uploaded_html_is_served_as_download(client):
    res = upload(client, "p.html", b"<h1>Hi</h1><script>alert(1)</script><p>Body text here.</p>")
    finish(client, res)
    r = client.get(f"/api/documents/{res[0]['id']}/file")
    assert r.headers["content-disposition"].startswith("attachment") and r.headers["content-type"] == "application/octet-stream"
    assert "alert" not in ix.load_doc(res[0]["id"]).text
    client.delete(f"/api/documents/{res[0]['id']}")


def test_dataset_editing_and_experiment(client, doc):
    d = client.post("/api/datasets", json={"name": "mini", "collection": COL}).json()["id"]
    good = {"q": "Who leads Team Zephyrine?", "answer": "Quillon Marsh", "evidence": [{"doc": TAG, "contains": ["Quillon Marsh"]}]}
    c = client.post(f"/api/datasets/{d}/cases", json=good).json()["id"]
    client.post(f"/api/datasets/{d}/cases", json={"q": "What is the capital of Mongolia?", "type": "unanswerable"})
    assert client.put(f"/api/datasets/{d}/cases/{c}", json={**good, "type": "people"}).json()["id"] == c
    j = client.post("/api/evaluate", json={"dataset": d, "provider": "extractive", "variants": [{"name": "BM25", "preset": "BM25 only"}, {"name": "Full", "preset": "Orchestrator"}]}).json()["job"]
    assert jobs.wait([j], 120)[0]["status"] == "done"
    rs = client.get(f"/api/runs?dataset={d}").json()
    assert {r["name"] for r in rs} == {"BM25", "Full"} and all(r["metrics"]["recall"] == 1 for r in rs)
    full = next(r for r in rs if r["name"] == "Full")
    assert full["metrics"]["correct"] == 1 and full["metrics"]["abstention_accuracy"] == 1 and full["config"]["methods"] and len(client.get(f"/api/runs/{full['id']}").json()["rows"]) == 2
    assert client.post("/api/evaluate", json={"dataset": d, "variants": [{"name": "x", "chunking": {"strategy": "nope"}}]}).status_code == 400
    assert client.delete(f"/api/datasets/{d}").status_code == 200 and client.get(f"/api/runs?dataset={d}").json() == []
