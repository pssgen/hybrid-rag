"""Background jobs, queued in Neo4j so they survive a restart."""
import hashlib
import json
import threading
import time
from pathlib import PurePosixPath

from neo4j.exceptions import ServiceUnavailable, SessionExpired, TransientError

from . import indexing as ix
from .db import run, write_tx
from .extraction import ExtractionError, extract
from .observability import log, trace
from .settings import get_settings

RETRY = (TransientError, ServiceUnavailable, SessionExpired, ConnectionError, TimeoutError)
MAX_ATTEMPTS = 3
HANDLERS = {}
_wake, _stop = threading.Event(), threading.Event()
_threads = []


def handler(kind):
    return lambda fn: HANDLERS.setdefault(kind, fn)


def enqueue(kind, label, **payload):
    jid = ix.new_id()
    run("CREATE (:Job {id:$id, kind:$kind, label:$label, payload:$p, status:'queued', stage:'Waiting', progress:0.0, attempts:0, created:datetime(), not_before:datetime()})",
        id=jid, kind=kind, label=label, p=json.dumps(payload))
    _wake.set()
    return jid


def update(jid, **props):
    run("MATCH (j:Job {id:$id}) SET j += $p", id=jid, p=props)


def claim():
    """Take one job. The write lock makes sure two workers never get the same one."""
    def tx(t):
        r = t.run("""MATCH (j:Job {status:'queued'}) WHERE j.not_before <= datetime() WITH j ORDER BY j.created LIMIT 1
                     SET j._lock=true WITH j WHERE j.status='queued' SET j.status='running', j.attempts=j.attempts+1, j.started=datetime() REMOVE j._lock RETURN j{.*} AS j""").single()
        return r and r["j"]
    return write_tx(tx)


def work(job):
    jid = job["id"]
    try:
        with trace(job["kind"], job["label"]) as t:
            update(jid, trace_id=t.id)
            result = HANDLERS[job["kind"]](jid, **json.loads(job["payload"]))
        update(jid, status="done", stage="Done", progress=1.0, result=json.dumps(result or {}), error=None)
    except ExtractionError as e:  # the file itself is the problem; trying again cannot help
        update(jid, status="failed", stage="Failed", error=str(e))
    except Exception as e:
        again = isinstance(e, RETRY) and job["attempts"] < MAX_ATTEMPTS
        log("job_failed", "jobs", "WARNING" if again else "ERROR", exc=True, job=jid, kind=job["kind"], attempt=job["attempts"], will_retry=again)
        if again:
            run("MATCH (j:Job {id:$id}) SET j.status='queued', j.stage='Retrying', j.not_before=datetime()+duration({seconds:$s})", id=jid, s=2 ** job["attempts"])
        else:
            update(jid, status="failed", stage="Failed", error=f"{type(e).__name__}: {e}"[:500])


after_reading = None  # called once new documents are in and nothing else is waiting


def _loop():
    fresh = False
    while not _stop.is_set():
        try:
            job = claim()
        except Exception:
            log("job_poll_failed", "jobs", "WARNING", exc=True)
            _stop.wait(3)
            continue
        if job:
            work(job)
            fresh = fresh or job["kind"] == "ingest"
        elif fresh and after_reading and not run("MATCH (j:Job {status:'running'}) RETURN 1 AS x LIMIT 1"):
            fresh = False
            threading.Thread(target=after_reading, daemon=True).start()
        else:
            _wake.wait(1.5)
            _wake.clear()


def start(workers=2):
    """Jobs that were running when the app stopped go back in the queue, unless they have failed that way too often."""
    run("""MATCH (j:Job {status:'running'}) SET j.status=CASE WHEN j.attempts>=$m THEN 'failed' ELSE 'queued' END,
           j.stage=CASE WHEN j.attempts>=$m THEN 'Failed' ELSE 'Resuming after restart' END, j.error=CASE WHEN j.attempts>=$m THEN 'Interrupted repeatedly' ELSE null END""", m=MAX_ATTEMPTS)
    _stop.clear()
    _threads[:] = [threading.Thread(target=_loop, daemon=True, name=f"job-{i}") for i in range(workers)]
    for t in _threads:
        t.start()


def stop():
    _stop.set()
    _wake.set()
    for t in _threads:
        t.join(timeout=5)


def wait(ids, timeout=300):
    end = time.time() + timeout
    while time.time() < end:
        rows = run("MATCH (j:Job) WHERE j.id IN $ids RETURN j{.*} AS j", ids=ids)
        if all(r["j"]["status"] in ("done", "failed") for r in rows):
            return [r["j"] for r in rows]
        time.sleep(0.3)
    raise TimeoutError("jobs did not finish")


def submit_file(filename, data, collection="default", title=None):
    """Store the file, then process it in the background."""
    sha = hashlib.sha256(data).hexdigest()
    doc_id = hashlib.sha256(f"{collection}\0{filename}\0{sha}".encode()).hexdigest()[:16]
    title = title or (filename if PurePosixPath(filename).suffix.lower() in _code() else str(PurePosixPath(filename).with_suffix("")))
    if run("MATCH (d:Document {id:$id, status:'ready'}) RETURN 1 AS x", id=doc_id):
        return {"id": doc_id, "title": title, "duplicate": True}
    busy = run("MATCH (j:Job {doc:$d}) WHERE j.status IN ['queued','running'] RETURN j.id AS id", d=doc_id)
    if busy:
        return {"id": doc_id, "title": title, "job": busy[0]["id"], "duplicate": False}
    run("MERGE (f:File {sha:$s}) ON CREATE SET f.data=$d, f.bytes=$n", s=sha, d=data, n=len(data))
    jid = enqueue("ingest", filename, doc_id=doc_id, filename=filename, title=title, collection=collection, sha=sha)
    update(jid, doc=doc_id)
    return {"id": doc_id, "title": title, "job": jid, "duplicate": False}


def _code():
    from .extraction.text import CODE
    return CODE


@handler("ingest")
def ingest(jid, doc_id, filename, title, collection, sha):
    st = get_settings()
    update(jid, stage="Reading the file", progress=0.1)
    data = run("MATCH (f:File {sha:$s}) RETURN f.data AS d", s=sha)[0]["d"]
    doc = extract(filename, data, st)
    update(jid, stage="Building the graph", progress=0.5)
    ix.store_document(doc_id, doc.meta.get("title") if filename.lower().endswith((".html", ".htm")) and doc.meta.get("title") else title, filename, collection, sha, doc)
    update(jid, stage="Chunking and embedding", progress=0.7)
    out = ix.index_document(doc_id, st.chunking)
    return {"document": doc_id, **out, "tables": sum(b.kind == "table" for b in doc.blocks), "warnings": doc.warnings}


@handler("reindex")
def reindex(jid, config=None, collection=None):
    from .settings import ChunkConfig
    cfg = ChunkConfig(**config) if config else get_settings().chunking
    return {"profile": ix.sync_profile(cfg, collection, lambda i, n: update(jid, stage=f"Indexing document {i} of {n}", progress=i / n))}
