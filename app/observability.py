"""Tracing and structured logs.

One OpenTelemetry span per pipeline stage. Each finished trace is also stored in Neo4j with the data the
Retrieval Debugger replays. Logs are JSON lines and carry ids and measurements, never document or question text."""
import json
import logging
import logging.handlers
import os
import sys
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from opentelemetry import trace as otel
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import Status, StatusCode

from .settings import ROOT

LOG_FILE = ROOT / "logs" / "app.jsonl"
request_id: ContextVar[str] = ContextVar("request_id", default="-")
_current: ContextVar["Trace | None"] = ContextVar("trace", default=None)
_span: ContextVar["Span | None"] = ContextVar("span", default=None)
SECRET = ("key", "password", "secret", "authorization", "credential")
MAX_TRACES = int(os.getenv("MAX_TRACES", "2000"))

_provider = TracerProvider(resource=Resource.create({"service.name": "hybrid-rag"}))
if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
_tracer = _provider.get_tracer("hybrid-rag")


# What the person waiting sees while a stage runs
STAGES = {"understand_query": "Searching the documents", "rerank": "Comparing the passages with the question", "hop": "Finding the fact in between", "read_answer": "Reading the best passages",
          "table_reasoning": "Checking the tables", "llm_generate": "Writing the answer", "verify_claims": "Checking the answer against the sources", "find_conflicts": "Looking for contradictions"}


def redact(d):
    return {k: "[redacted]" if any(s in k.lower() for s in SECRET) else v for k, v in d.items()}


class JsonFormatter(logging.Formatter):
    def format(self, r):
        t, s = _current.get(), _span.get()
        out = {"ts": datetime.fromtimestamp(r.created, timezone.utc).isoformat(timespec="milliseconds"),
               "severity": r.levelname, "component": getattr(r, "component", r.name), "event": r.getMessage(),
               "request_id": request_id.get(), "trace_id": t.id if t else None, "span_id": s.id if s else None,
               **redact(getattr(r, "fields", {}))}
        if r.exc_info:
            out["exception"] = f"{r.exc_info[0].__name__}: {r.exc_info[1]}"
        return json.dumps(out, default=str, ensure_ascii=False)


def setup_logging():
    LOG_FILE.parent.mkdir(exist_ok=True)
    root = logging.getLogger("rag")
    if root.handlers:
        return
    root.setLevel(os.getenv("LOG_LEVEL", "INFO"))
    root.propagate = False
    for h in (logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=5_000_000, backupCount=3, encoding="utf-8", delay=True),
              logging.StreamHandler(sys.stderr)):
        h.setFormatter(JsonFormatter())
        root.addHandler(h)


_log = logging.getLogger("rag")


def log(event, component="app", level="INFO", exc=False, **fields):
    _log.log(getattr(logging, level), event, extra={"component": component, "fields": fields}, exc_info=exc)


class Span:
    def __init__(self, name, component, parent, sid):
        self.name, self.component, self.parent, self.id = name, component, parent, sid
        self.attrs, self.data, self.status, self.error = {}, None, "ok", None
        self.t0, self.ms = time.perf_counter(), None

    def set(self, **attrs):
        self.attrs |= attrs


class Trace:
    def __init__(self, kind, title):
        self.kind, self.title = kind, title
        self.id, self.started = uuid.uuid4().hex, datetime.now(timezone.utc).isoformat()
        self.spans, self.detail, self.memo = [], {}, {}
        self.emit = None  # (event, data) callback for the person waiting: progress, sources, draft


@contextmanager
def span(name, component, **attrs):
    parent, tr = _span.get(), _current.get()
    with _tracer.start_as_current_span(name, record_exception=False, set_status_on_exception=False) as o:
        ctx = o.get_span_context()
        s = Span(name, component, parent.id if parent else None, format(ctx.span_id, "016x"))
        s.set(**attrs)
        if tr:
            s.offset = round((s.t0 - tr.t0) * 1000, 1)
            tr.spans.append(s)
        token = _span.set(s)
        if tr and tr.emit and name in STAGES:
            tr.emit("progress", STAGES[name])
        try:
            yield s
        except Exception as e:
            s.status, s.error = "error", f"{type(e).__name__}: {e}"[:300]
            o.set_status(Status(StatusCode.ERROR, type(e).__name__))
            raise
        finally:
            s.ms = round((time.perf_counter() - s.t0) * 1000, 1)
            for k, v in redact(s.attrs).items():
                o.set_attribute(k, v if isinstance(v, (str, int, float, bool)) else json.dumps(v, default=str))
            log(name, component, "ERROR" if s.error else "INFO", ms=s.ms, status=s.status,
                **({"error_type": s.error.split(":")[0]} if s.error else {}), **s.attrs)
            _span.reset(token)


@contextmanager
def trace(kind, title=""):
    """Root of one request or job. Persisted to Neo4j even when the work fails."""
    tr = Trace(kind, title)
    tr.t0 = time.perf_counter()
    token = _current.set(tr)
    status, error = "ok", None
    try:
        with span(kind, "pipeline") as root:
            tr.id = format(otel.get_current_span().get_span_context().trace_id, "032x")
            yield tr
            status = root.status
    except Exception as e:
        status, error = "error", f"{type(e).__name__}: {e}"[:500]
        raise
    finally:
        try:
            _persist(tr, status, error)
        except Exception:
            log("trace_persist_failed", "observability", "ERROR", exc=True)
        _current.reset(token)


def current():
    return _current.get()


def _persist(tr, status, error):
    from .db import run
    spans = [{"id": s.id, "parent": s.parent, "name": s.name, "component": s.component, "offset": getattr(s, "offset", 0),
              "ms": s.ms, "status": s.status, "error": s.error, "attrs": redact(s.attrs)} for s in tr.spans]
    run("""MERGE (t:Trace {id:$id}) SET t.kind=$kind, t.title=$title, t.started=$started, t.ms=$ms, t.status=$status,
           t.error=$error, t.request_id=$rid, t.spans=$spans, t.detail=$detail""",
        id=tr.id, kind=tr.kind, title=tr.title[:300], started=tr.started, ms=spans[0]["ms"] if spans else 0, status=status,
        error=error, rid=request_id.get(), spans=json.dumps(spans, default=str), detail=json.dumps(tr.detail, default=str))
    run("MATCH (t:Trace) WITH t ORDER BY t.started DESC SKIP $n DETACH DELETE t", n=MAX_TRACES)


def read_logs(limit=200, level=None, component=None, trace_id=None):
    if not LOG_FILE.exists():
        return []
    out = []
    for line in reversed(LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if (level and r["severity"] != level) or (component and r["component"] != component) or (trace_id and r["trace_id"] != trace_id):
            continue
        out.append(r)
        if len(out) >= limit:
            break
    return out


def metrics(limit=300):
    """Latency, errors and token use, aggregated from the stored traces."""
    from .db import run
    rows = run("MATCH (t:Trace) RETURN t.kind AS kind, t.ms AS ms, t.status AS status, t.spans AS spans ORDER BY t.started DESC LIMIT $n", n=limit)

    def pct(xs, p):
        xs = sorted(xs)
        return xs[min(len(xs) - 1, int(p * len(xs)))] if xs else None
    kinds, stages, tokens = {}, {}, {"input": 0, "output": 0}
    for r in rows:
        kinds.setdefault(r["kind"], []).append(r)
        for s in json.loads(r["spans"])[1:]:
            stages.setdefault((s["component"], s["name"]), []).append(s)
            tokens["input"] += s["attrs"].get("input_tokens") or 0
            tokens["output"] += s["attrs"].get("output_tokens") or 0
    summary = lambda xs: {"count": len(xs), "errors": sum(x["status"] == "error" for x in xs),
                          "p50": pct([x["ms"] or 0 for x in xs], .5), "p95": pct([x["ms"] or 0 for x in xs], .95)}
    return {"window": len(rows), "kinds": {k: summary(v) for k, v in kinds.items()}, "llm_tokens": tokens,
            "stages": [{"component": c, "name": n, **summary(v)} for (c, n), v in sorted(stages.items(), key=lambda x: -(pct([y["ms"] or 0 for y in x[1]], .5)))]}
