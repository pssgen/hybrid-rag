"""HTTP API. Long work runs as jobs; questions stream as JSON lines so sources appear before the answer."""
import contextvars
import json
import os
import queue
import threading
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import agents, assistant, evaluate as ev, indexing as ix, jobs, models, observability as obs, pipeline, providers
from .chunking import chunk_document
from .db import init_schema, ping, run
from .extraction import SUPPORTED, ExtractionError, expand_zip
from .providers import LLMError
from .settings import EMBED_MODELS, METHODS, RERANK_MODELS, ROOT, STRATEGIES, AppSettings, ChunkConfig, Filters, RetrievalConfig, get_settings, save_settings

MAX_BYTES = int(os.getenv("MAX_UPLOAD_MB", "100")) * 1_000_000


@asynccontextmanager
async def lifespan(_):
    obs.setup_logging()
    init_schema()
    moved = ix.migrate_phase1()
    missing = ix.missing_documents(ix.ensure_profile(get_settings().chunking))
    if (moved or missing) and not run("MATCH (j:Job {kind:'reindex'}) WHERE j.status IN ['queued','running'] RETURN 1 AS x LIMIT 1"):
        jobs.enqueue("reindex", "Updating the search index")
    jobs.start()
    threading.Thread(target=models.warm_up, daemon=True).start()
    obs.log("started")
    yield
    jobs.stop()


app = FastAPI(title="Hybrid RAG on Neo4j", lifespan=lifespan)
# Only known host names: stops other websites from reaching this local app through DNS rebinding.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver", *filter(None, os.getenv("ALLOWED_HOSTS", "").split(","))])


@app.middleware("http")
async def request_context(req: Request, call_next):
    rid = uuid.uuid4().hex[:12]
    token = obs.request_id.set(rid)
    try:
        origin = req.headers.get("origin")
        if req.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc != req.headers.get("host"):
            return JSONResponse({"detail": "Cross-site request refused"}, 403)
        try:
            res = await call_next(req)
        except Exception:
            obs.log("request_failed", "api", "ERROR", exc=True, method=req.method, path=req.url.path)
            return JSONResponse({"detail": f"Something went wrong. Look up request {rid} in Observability."}, 500, {"x-request-id": rid})
        res.headers["x-request-id"] = rid
        if req.url.path == "/" or req.url.path.startswith("/static"):
            # built files carry a hash in their name, so they never change
            res.headers["cache-control"] = "public, max-age=31536000, immutable" if req.url.path.startswith("/static/assets/") else "no-cache"
            res.headers["content-security-policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
        return res
    finally:
        obs.request_id.reset(token)


@app.exception_handler(ExtractionError)
@app.exception_handler(ValueError)
async def bad_value(_, e):
    return JSONResponse({"detail": str(e)[:500]}, 400)


# compressed here only: compressing the API would hold back streamed answers
app.mount("/static", GZipMiddleware(StaticFiles(directory=ROOT / "static"), minimum_size=1000))


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/health")
def health():
    ok = ping()
    return JSONResponse({"neo4j": ok}, 200 if ok else 503)


@app.get("/api/stats")
def stats():
    return run("""RETURN COUNT {(:Document)} AS documents, COUNT {(c:Chunk) WHERE c.profile=$p} AS chunks, COUNT {(:Table)} AS tables, COUNT {(:Image)} AS images,
                  COUNT {(:Entity)} AS entities, COUNT {(:Entity)-[:RELATED]->()} AS relations""", p=ix.profile_id(get_settings().chunking))[0]


@app.get("/api/options")
def options():
    return {"strategies": STRATEGIES, "embed_models": list(EMBED_MODELS), "rerank_models": RERANK_MODELS, "methods": METHODS, "presets": list(ev.PRESETS), "file_types": SUPPORTED,
            "collections": [r["c"] for r in run("MATCH (d:Document) RETURN DISTINCT d.collection AS c ORDER BY c")]}


# --- documents --------------------------------------------------------------------------------------------------
@app.get("/api/documents")
def documents(collection: str | None = None):
    return run("""MATCH (d:Document) WHERE $c IS NULL OR d.collection=$c RETURN d.id AS id, d.title AS title, d.filename AS filename, d.collection AS collection, d.type AS type, d.pages AS pages,
                  d.characters AS characters, d.warnings AS warnings, toString(d.created) AS created, COUNT {(d)-[:HAS_TABLE]->()} AS tables, COUNT {(d)-[:HAS_IMAGE]->()} AS images,
                  COUNT {(d)-[:HAS_CHUNK]->(c:Chunk) WHERE c.profile=$p} AS chunks,
                  [(d)-[x:INDEXED_IN]->(:Profile {id:$p}) | x{.strategy, .reason}][0] AS chunking, EXISTS {(d)-[:HAS_FILE]->()} AS has_file ORDER BY d.created DESC, d.title""", c=collection, p=ix.profile_id(get_settings().chunking))


@app.post("/api/documents")
def upload(files: list[UploadFile] = File(...), collection: str = Form("default", pattern=r"^[\w -]{1,40}$")):
    out = []
    for f in files:
        name = (f.filename or "untitled.txt").replace("\\", "/").split("/")[-1][:200]
        try:
            data = f.file.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ExtractionError(f"The file is larger than {MAX_BYTES // 1_000_000} MB.")
            if not data:
                raise ExtractionError("The file is empty.")
            if name.lower().endswith(".zip"):
                inner = list(expand_zip(data))
                if not inner:
                    raise ExtractionError("The archive holds no supported files.")
                out += [{"filename": n, **jobs.submit_file(n, d, collection, title=n)} for n, d in inner]
            elif "." + name.lower().rsplit(".", 1)[-1] not in SUPPORTED:
                raise ExtractionError("This file type is not supported.")
            else:
                out.append({"filename": name, **jobs.submit_file(name, data, collection)})
        except ExtractionError as e:  # one bad file does not lose the others
            out.append({"filename": name, "error": str(e)})
    return out


@app.post("/api/sample")
def sample():
    return {"jobs": ev.load_benchmark(wait=False)}


def _doc(doc_id):
    doc = ix.load_doc(doc_id)
    if not doc:
        raise HTTPException(404, "No such document")
    return doc


@app.get("/api/documents/{doc_id}")
def document(doc_id: str):
    doc = _doc(doc_id)
    d = run("MATCH (d:Document {id:$id}) RETURN d.title AS title, d.filename AS filename, d.collection AS collection, d.warnings AS warnings, EXISTS {(d)-[:HAS_FILE]->()} AS has_file", id=doc_id)[0]
    blocks = [{"i": i, "kind": b.kind, "text": b.text if b.kind != "table" else "", "page": b.page, "page_end": b.page_end, "level": b.level, "start": b.start, "end": b.end,
               "table": {k: b.table[k] for k in ("title", "headers", "rows", "row_refs", "units")} if b.table else None, "image": f"{doc_id}:i{i}" if b.image else None} for i, b in enumerate(doc.blocks)]
    ents = run("""MATCH (:Document {id:$id})-[:HAS_CHUNK]->(c:Chunk {profile:$p})-[:MENTIONS]->(e) RETURN e.name AS name, count(DISTINCT c) AS n ORDER BY n DESC, name LIMIT 30""", id=doc_id, p=ix.profile_id(get_settings().chunking))
    return {"id": doc_id, **d, "pages": doc.pages, "meta": doc.meta, "blocks": blocks, "entities": ents}


@app.get("/api/documents/{doc_id}/file")
def original(doc_id: str):
    r = run("MATCH (d:Document {id:$id})-[:HAS_FILE]->(f) RETURN d.filename AS n, f.data AS d", id=doc_id)
    if not r:
        raise HTTPException(404, "The original file is not stored")
    # always a download: an uploaded HTML file must never run inside this app's origin
    return Response(r[0]["d"], media_type="application/octet-stream", headers={"content-disposition": f"attachment; filename*=UTF-8''{quote(r[0]['n'].split('/')[-1])}", "x-content-type-options": "nosniff"})


@app.get("/api/images/{image_id}")
def image(image_id: str):
    r = run("MATCH (i:Image {id:$id}) WHERE i.png IS NOT NULL RETURN i.png AS d", id=image_id)
    if not r:
        raise HTTPException(404, "No such image")
    return Response(r[0]["d"], media_type="image/png", headers={"cache-control": "private, max-age=3600"})


@app.delete("/api/documents/{doc_id}")
def remove(doc_id: str):
    _answers.clear()
    if not ix.delete_document(doc_id):
        raise HTTPException(404, "No such document")
    return {"deleted": doc_id}


class Preview(BaseModel):
    document: str
    chunking: ChunkConfig


@app.post("/api/chunk-preview")
def chunk_preview(p: Preview):
    chunks = chunk_document(_doc(p.document), p.chunking)
    toks = sorted(c.tokens for c in chunks if c.indexed) or [0]
    return {"count": len(chunks), "indexed": sum(c.indexed for c in chunks), "tokens": {"min": toks[0], "median": toks[len(toks) // 2], "max": toks[-1]},
            "chunks": [{"text": c.text, "section": " > ".join(c.section), "page": c.page, "tokens": c.tokens, "kind": c.kind, "level": c.level, "indexed": c.indexed, "start": c.start, "end": c.end} for c in chunks[:60]]}


# --- jobs -------------------------------------------------------------------------------------------------------
@app.get("/api/jobs")
def job_list(active: bool = False):
    rows = run("""MATCH (j:Job) WHERE NOT $a OR j.status IN ['queued','running'] RETURN j.id AS id, j.kind AS kind, j.label AS label, j.status AS status, j.stage AS stage, j.progress AS progress, j.error AS error,
                  j.attempts AS attempts, j.trace_id AS trace_id, j.result AS result, toString(j.created) AS created ORDER BY j.created DESC LIMIT 100""", a=active)
    return [{**r, "result": json.loads(r["result"]) if r["result"] else None} for r in rows]


@app.post("/api/jobs/{jid}/retry")
def job_retry(jid: str):
    if not run("MATCH (j:Job {id:$id, status:'failed'}) SET j.status='queued', j.attempts=0, j.error=null, j.stage='Waiting', j.not_before=datetime() RETURN 1 AS x", id=jid):
        raise HTTPException(404, "No failed job with this id")
    jobs._wake.set()
    return {"id": jid}


@app.delete("/api/jobs/{jid}")
def job_dismiss(jid: str):
    if not run("MATCH (j:Job {id:$id}) WHERE j.status IN ['done','failed'] DELETE j RETURN 1 AS x", id=jid):
        raise HTTPException(404, "No finished job with this id")
    run("MATCH (f:File) WHERE NOT (f)<-[:HAS_FILE]-() AND NOT EXISTS {MATCH (j:Job) WHERE j.payload CONTAINS f.sha AND j.status<>'done'} DELETE f")
    return {"deleted": jid}


# --- questions --------------------------------------------------------------------------------------------------
class Ask(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    provider: Literal["extractive"] | None = None  # quote the sources even if a model is configured
    orchestrate: bool | None = None
    previous: str | None = Field(None, max_length=2000)
    chat: str | None = Field(None, pattern=r"^[\w-]{8,64}$")
    agent: str | None = Field(None, max_length=64)
    retrieval: dict | None = None
    filters: Filters | None = None

    def config(self):
        base = get_settings().retrieval
        cfg = RetrievalConfig(**{**base.model_dump(), **(self.retrieval or {})})
        return cfg.model_copy(update={"filters": self.filters}) if self.filters else cfg


_answers: OrderedDict = OrderedDict()


def _answer_key(a, question, previous, cfg):
    """Everything an answer depends on. Any change to the documents, settings or model gives a new key."""
    lib = run("""MATCH (d:Document) OPTIONAL MATCH (d)-[x:INDEXED_IN]->(p:Profile {id:$p}) RETURN count(DISTINCT d) AS n, toString(max(d.created)) AS newest, toString(max(x.at)) AS indexed, count(x) AS ready""",
              p=ix.profile_id(get_settings().chunking))[0]
    return json.dumps([question.strip().lower(), previous, a.provider, a.orchestrate, cfg.model_dump(mode="json"), get_settings().model_dump(mode="json"), lib], sort_keys=True)


def _remember(key, data):
    _answers[key] = data
    while len(_answers) > 200:
        _answers.popitem(last=False)


def _search(a, question, cfg, previous, emit):
    """The document pipeline with the answer cache in front."""
    key = _answer_key(a, question, previous, cfg)
    if hit := _answers.get(key):
        _answers.move_to_end(key)
        yield "answer", {**hit, "cached": True}
        return
    for name, data in pipeline.ask(question, cfg, a.provider, previous, orchestrate=a.orchestrate, emit=emit):
        if name == "answer" and not data.get("error"):  # a fallback answer must not outlive the outage
            _remember(key, data)
        yield name, data


@app.post("/api/ask")
def ask(a: Ask):
    """JSON lines: {"event": "progress"|"sources"|"draft"|"retrieval"|"answer"|"error", "data": ...}
    With a chat id, the message goes through the assistant: agents, small talk and follow-ups. Without one, straight to the documents."""
    cfg, q = a.config(), queue.Queue()
    emit = lambda name, data: q.put((name, data))

    def work():  # one thread from start to end, because the trace lives in context variables
        try:
            events = assistant.respond(a.question, a.chat, a.agent, lambda question, c, e: _search(a, question, c, None, e), emit) if a.chat else _search(a, a.question, cfg, a.previous, emit)
            for name, data in events:
                q.put((name, data))
        except (LLMError, ValueError) as e:
            q.put(("error", {"detail": str(e)}))
        except Exception:
            obs.log("question_failed", "api", "ERROR", exc=True)
            q.put(("error", {"detail": f"Something went wrong. Look up request {obs.request_id.get()} in Observability."}))
        q.put(None)
    threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True).start()

    def stream():
        while (item := q.get()) is not None:
            yield json.dumps({"event": item[0], "data": item[1]}, default=str) + "\n"
    return StreamingResponse(stream(), media_type="application/x-ndjson")


# --- agents and chats -------------------------------------------------------------------------------------------
class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    prompt: str = Field("", max_length=4000)
    collections: list[str] = Field([], max_length=50)
    documents: list[str] = Field([], max_length=500)


@app.get("/api/agents")
def agent_list():
    return agents.all_agents()


@app.post("/api/agents")
@app.put("/api/agents/{aid}")
def agent_save(a: AgentIn, aid: str | None = None):
    if aid and not any(x["id"] == aid and not x["builtin"] for x in agents.all_agents()):
        raise HTTPException(404, "No such agent, or it is the built-in one")
    if not a.name.strip():
        raise HTTPException(400, "Give the agent a name.")
    return {"id": agents.save({**a.model_dump(), "name": a.name.strip(), "prompt": a.prompt.strip()}, aid)}


@app.delete("/api/agents/{aid}")
def agent_delete(aid: str):
    if not agents.delete(aid):
        raise HTTPException(404, "No such agent, or it is the built-in one")
    return {"deleted": aid}


@app.get("/api/chats/{cid}")
def chat_get(cid: str):
    c = agents.chat_get(cid)
    return {"id": cid, "agent": c["agent"] if c else None, "turns": [{"q": t["message"], "a": t["payload"]} for t in c["turns"]] if c else []}


@app.delete("/api/chats/{cid}")
def chat_delete(cid: str):
    agents.chat_delete(cid)
    return {"deleted": cid}


@app.post("/api/search")
def search(a: Ask):
    return pipeline.ask_all(a.question, a.config(), a.provider, a.previous, only_search=True)["retrieval"]


@app.post("/api/answer")
def answer(a: Ask):
    try:
        return pipeline.ask_all(a.question, a.config(), a.provider, a.previous, orchestrate=a.orchestrate)["answer"]
    except LLMError as e:
        raise HTTPException(502, str(e)) from e


# --- settings and indexes ---------------------------------------------------------------------------------------
@app.get("/api/settings")
def settings_get():
    return {"settings": get_settings().model_dump(mode="json"), "defaults": AppSettings().model_dump(mode="json"), "calibration": pipeline.calibration()}


@app.put("/api/settings")
def settings_put(s: AppSettings):
    save_settings(s)
    n = len(ix.missing_documents(ix.ensure_profile(s.chunking)))
    return {"to_index": n, "job": jobs.enqueue("reindex", "Updating the search index") if n else None}


# --- model provider ---------------------------------------------------------------------------------------------
class ModelIn(BaseModel):
    provider: str = Field("", max_length=40)
    model: str = Field("", max_length=200)
    base_url: str = Field("", max_length=300)
    key: str | None = Field(None, max_length=1000, description="null keeps the saved key, an empty string removes it")

    def known(self):
        if self.provider not in providers.PROVIDERS:
            raise HTTPException(400, "Unknown provider")
        return self


@app.get("/api/model")
def model_get():
    """Never includes a key, only whether one is stored."""
    s = get_settings()
    return {"provider": s.provider, "model": s.model, "base_url": s.base_url,
            "providers": [{"id": k, "name": p["name"], "local": bool(p.get("local")), "custom": bool(p.get("custom")), "keys": p.get("keys"), "has_key": bool(providers.get_key(k, s.base_url))} for k, p in providers.PROVIDERS.items()]}


@app.put("/api/model")
def model_put(m: ModelIn):
    kept = None
    if m.provider:
        m.known()
        if m.key is not None:
            kept = providers.set_key(m.provider, m.key.strip(), m.base_url)
    _answers.clear()  # a new key can change answers without changing any setting
    save_settings(AppSettings(**{**get_settings().model_dump(), "provider": m.provider, "model": m.model.strip() if m.provider else "", "base_url": m.base_url.strip() if m.provider == "custom" else ""}))
    return {"provider": m.provider, "model": m.model, "key": kept}


@app.post("/api/model/list")
def model_list(m: ModelIn):
    """The provider's models. Uses the key being typed in if there is one, without saving it."""
    try:
        return {"models": providers.list_models(m.known().provider, m.base_url.strip(), (m.key or "").strip() or None)}
    except LLMError as e:
        raise HTTPException(502, str(e)) from e


@app.post("/api/model/test")
def model_test():
    """One tiny real request with the saved provider, key and model."""
    s = get_settings()
    if not s.provider:
        raise HTTPException(400, "No model is set up.")
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}
    try:
        json.loads(providers.complete_json(s.provider, s.model, "You are a connection test. Reply in JSON.", 'Return {"ok": true}.', schema, s.base_url))
    except ValueError as e:
        raise HTTPException(502, "The model answered, but not in the JSON format that answers need. Try another model.") from e
    except LLMError as e:
        raise HTTPException(502, str(e)) from e
    return {"ok": True}


@app.get("/api/profiles")
def profiles():
    active = ix.profile_id(get_settings().chunking)
    return [{**r, "config": json.loads(r["config"]), "active": r["id"] == active} for r in run("""MATCH (p:Profile) RETURN p.id AS id, p.strategy AS strategy, p.embed_model AS embed_model, p.config AS config,
            COUNT {(c:Chunk) WHERE c.profile=p.id} AS chunks, COUNT {(:Document)-[:INDEXED_IN]->(p)} AS documents ORDER BY p.created""")]


@app.delete("/api/profiles/{pid}")
def profile_delete(pid: str):
    if pid == ix.profile_id(get_settings().chunking):
        raise HTTPException(409, "This index is in use. Choose another chunking setup first.")
    if not ix.delete_profile(pid):
        raise HTTPException(404, "No such index")
    return {"deleted": pid}


# --- observability ----------------------------------------------------------------------------------------------
@app.get("/api/traces")
def traces(kind: str | None = None, status: str | None = None, limit: int = 60):
    return run("""MATCH (t:Trace) WHERE ($k IS NULL OR t.kind=$k) AND ($s IS NULL OR t.status=$s) RETURN t.id AS id, t.kind AS kind, t.title AS title, t.started AS started, t.ms AS ms, t.status AS status, t.error AS error
                  ORDER BY t.started DESC LIMIT $n""", k=kind, s=status, n=min(max(limit, 1), 500))


@app.get("/api/traces/{tid}")
def trace_get(tid: str):
    r = run("MATCH (t:Trace {id:$id}) RETURN t{.*} AS t", id=tid)
    if not r:
        raise HTTPException(404, "No such trace")
    t = r[0]["t"]
    return {**t, "spans": json.loads(t["spans"]), "detail": json.loads(t["detail"])}


@app.get("/api/logs")
def logs(level: str | None = None, component: str | None = None, trace_id: str | None = None, limit: int = 200):
    return obs.read_logs(min(max(limit, 1), 1000), level, component, trace_id)


@app.get("/api/metrics")
def metrics():
    return obs.metrics()


# --- evaluation -------------------------------------------------------------------------------------------------
class DatasetIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    collection: str = Field("default", max_length=40)
    description: str = Field("", max_length=500)


class Evidence(BaseModel):
    doc: str = Field(min_length=1, max_length=300)
    contains: list[str] = Field(min_length=1, max_length=10)


class CaseIn(BaseModel):
    q: str = Field(min_length=2, max_length=2000)
    answer: str | None = Field(None, max_length=1000)
    evidence: list[Evidence] = []
    type: str = Field("custom", max_length=40)
    split: Literal["dev", "test", "phase1"] = "test"
    conflict: bool = False


@app.get("/api/datasets")
def datasets():
    return run("MATCH (d:Dataset) RETURN d.id AS id, d.name AS name, d.collection AS collection, d.description AS description, COUNT {(d)-[:HAS_CASE]->()} AS cases, COUNT {(d)-[:HAS_RUN]->()} AS runs ORDER BY d.created")


@app.post("/api/datasets")
def dataset_create(d: DatasetIn):
    did = ix.new_id()
    ev.save_dataset(did, d.name, d.collection, d.description)
    return {"id": did}


@app.delete("/api/datasets/{did}")
def dataset_delete(did: str):
    if not run("MATCH (d:Dataset {id:$id}) RETURN 1 AS x", id=did):
        raise HTTPException(404, "No such dataset")
    run("MATCH (d:Dataset {id:$id}) OPTIONAL MATCH (d)-[:HAS_CASE|HAS_RUN]->(n) DETACH DELETE n, d", id=did)
    return {"deleted": did}


@app.get("/api/datasets/{did}/cases")
def case_list(did: str):
    return ev.cases(did)


@app.post("/api/datasets/{did}/cases")
@app.put("/api/datasets/{did}/cases/{cid}")
def case_save(did: str, c: CaseIn, cid: str | None = None):
    if not run("MATCH (d:Dataset {id:$id}) RETURN 1 AS x", id=did) or (cid and not run("MATCH (:Dataset {id:$d})-[:HAS_CASE]->(c:Case {id:$c}) RETURN 1 AS x", d=did, c=cid)):
        raise HTTPException(404, "No such dataset or question")
    return {"id": ev.save_case(did, c.model_dump(), cid)}


@app.delete("/api/datasets/{did}/cases/{cid}")
def case_delete(did: str, cid: str):
    if not run("MATCH (:Dataset {id:$d})-[:HAS_CASE]->(c:Case {id:$c}) DETACH DELETE c RETURN 1 AS x", d=did, c=cid):
        raise HTTPException(404, "No such question")
    return {"deleted": cid}


class Variant(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    orchestrate: bool | None = None
    preset: str | None = None
    retrieval: dict | None = None
    chunking: dict | None = None


class EvalIn(BaseModel):
    dataset: str = "benchmark"
    variants: list[Variant] = Field(min_length=1, max_length=20)
    provider: Literal["extractive", "model"] | None = None
    split: list[Literal["dev", "test", "phase1"]] | None = None


@app.post("/api/evaluate")
def evaluate(e: EvalIn):
    for v in e.variants:
        ev.variant_settings(v.model_dump())  # reject a bad configuration now, not halfway through the job
    return {"job": jobs.enqueue("evaluate", f"Evaluate {len(e.variants)} setups", **e.model_dump())}


@app.post("/api/calibrate/{did}")
def calibrate(did: str):
    return {"job": jobs.enqueue("calibrate", "Calibrate confidence", dataset=did)}


@app.get("/api/runs")
def runs(dataset: str | None = None):
    return [{"id": r["id"], "at": r["at"], **json.loads(r["s"])} for r in run("""MATCH (d:Dataset)-[:HAS_RUN]->(e:EvalRun) WHERE $d IS NULL OR d.id=$d
            RETURN e.id AS id, toString(e.at) AS at, e.summary AS s ORDER BY e.at DESC LIMIT 200""", d=dataset)]


@app.get("/api/runs/{rid}")
def run_get(rid: str):
    r = run("MATCH (e:EvalRun {id:$id}) RETURN e.summary AS s, e.rows AS r, toString(e.at) AS at", id=rid)
    if not r:
        raise HTTPException(404, "No such run")
    return {"id": rid, "at": r[0]["at"], **json.loads(r[0]["s"]), "rows": json.loads(r[0]["r"])}


@app.delete("/api/runs/{rid}")
def run_delete(rid: str):
    run("MATCH (e:EvalRun {id:$id}) DETACH DELETE e", id=rid)
    return {"deleted": rid}
