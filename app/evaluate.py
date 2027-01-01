"""Evaluation datasets and experiments. Every number comes from running the real pipeline.

CLI: python -m app.evaluate [--split test] [--answers] [--variants Hybrid Default] [--json out.json]
--answers also lets the connected model answer each question."""
import argparse
import json
import math
import re
import statistics
import sys
import time

from . import indexing as ix, jobs, pipeline
from .db import init_schema, run
from .settings import ROOT, AppSettings, ChunkConfig, Filters, RetrievalConfig, get_settings

K = 5
BENCH = ROOT / "sample" / "benchmark"
_plain = dict(dedup=1.0, decompose=False, multi_hop=False)
PRESETS = {
    "Vector only": dict(methods=["vector"], reranker="none", **_plain), "BM25 only": dict(methods=["bm25"], reranker="none", **_plain),
    "Graph only": dict(methods=["graph"], reranker="none", **_plain), "Hybrid": dict(methods=["vector", "bm25", "graph"], reranker="none", **_plain),
    "Hybrid + cross-encoder": dict(methods=["vector", "bm25", "graph"], reranker="cross-encoder", **_plain),
    "Hybrid + blended rerank": dict(reranker="blend", **_plain), "Default": {}}


# --- datasets ---------------------------------------------------------------------------------------------------
def save_dataset(ds_id, name, collection, description=""):
    run("MERGE (d:Dataset {id:$id}) ON CREATE SET d.created=datetime() SET d.name=$n, d.collection=$c, d.description=$d", id=ds_id, n=name, c=collection, d=description)


def save_case(ds_id, case, cid=None):
    cid = cid or ix.new_id()
    run("""MATCH (d:Dataset {id:$ds}) MERGE (c:Case {id:$id}) ON CREATE SET c.created=datetime() SET c.question=$q, c.split=$s, c.type=$t, c.evidence=$e, c.answer=$a, c.conflict=$x MERGE (d)-[:HAS_CASE]->(c)""",
        ds=ds_id, id=cid, q=case["q"], s=case.get("split", "test"), t=case.get("type", "custom"), e=json.dumps(case.get("evidence", [])), a=case.get("answer"), x=bool(case.get("conflict")))
    return cid


def cases(ds_id, split=None):
    rows = run("""MATCH (:Dataset {id:$id})-[:HAS_CASE]->(c:Case) WHERE $s IS NULL OR c.split IN $s
                  RETURN c.id AS id, c.question AS q, c.split AS split, c.type AS type, c.evidence AS evidence, c.answer AS answer, c.conflict AS conflict ORDER BY c.id""", id=ds_id, s=split)
    return [{**r, "evidence": json.loads(r["evidence"])} for r in rows]


def load_benchmark(wait=True):
    """Ingest the invented sample documents into their own collection and register the question set."""
    files = sorted((ROOT / "sample").glob("*.md")) + sorted(f for f in BENCH.iterdir() if f.name != "questions.json")
    subs = [jobs.submit_file(f.name, f.read_bytes(), "sample") for f in files]
    save_dataset("benchmark", "Benchmark (invented documents)", "sample", "26 questions from the first version plus tables, scans, images, Office files, code, conflicts and unanswerable questions.")
    for i, c in enumerate(json.loads((BENCH / "questions.json").read_text(encoding="utf-8"))):
        save_case("benchmark", c, f"benchmark:{i:03}")
    todo = [s["job"] for s in subs if s.get("job")]
    if wait and todo:
        bad = [j for j in jobs.wait(todo, 600) if j["status"] == "failed"]
        if bad:
            raise RuntimeError("; ".join(f"{j['label']}: {j['error']}" for j in bad))
    return todo


# --- scoring ----------------------------------------------------------------------------------------------------
def norm(s):
    return re.sub(r"[\W_]+", "", str(s).lower())


def has(hit, ev):
    text = re.sub(r"\s+", " ", hit["text"]).lower()
    return norm(hit["title"]) == norm(ev["doc"]) and all(re.sub(r"\s+", " ", c).lower() in text for c in ev["contains"])


def rank_metrics(hits, evidence, k=K):
    """Each evidence item is one thing to find. A passage gains only for evidence not already found above it."""
    found, gains, rel = set(), [], []
    for h in hits[:k]:
        m = {i for i, e in enumerate(evidence) if has(h, e)}
        gains.append(len(m - found))
        rel.append(bool(m))
        found |= m
    n = len(evidence)
    first = next((i for i, g in enumerate(gains, 1) if g), None)
    dcg = sum(g / math.log2(i + 1) for i, g in enumerate(gains, 1))
    ap, cum = 0.0, 0
    for i, g in enumerate(gains, 1):
        cum += g
        ap += g * min(cum / i, 1.0)
    return {"recall": len(found) / n, "precision": sum(rel) / max(len(rel), 1), "mrr": 1 / first if first else 0.0, "ndcg": min(dcg / sum(1 / math.log2(i + 1) for i in range(1, n + 1)), 1.0),
            "map": ap / n, "complete": float(len(found) == n)}


def context_metrics(ctx, evidence):
    rel = [any(has(h, e) for e in evidence) for h in ctx]
    prec = [sum(rel[:i + 1]) / (i + 1) for i, r in enumerate(rel) if r]
    return {"context_precision": sum(prec) / len(prec) if prec else 0.0, "context_recall": sum(any(has(h, e) for h in ctx) for e in evidence) / len(evidence), "context_tokens": sum(h["tokens"] for h in ctx)}


def correct(answer, expected):
    """The expected value must appear as a whole token sequence in the answer."""
    if not expected:
        return None
    t = lambda s: " " + " ".join(re.findall(r"[\w.%]+", re.sub(r"(?<=\d),(?=\d{3})", "", str(s).lower()))).replace(". ", " ").rstrip(".") + " "
    want = t(expected).strip()
    return f" {want} " in t(answer) or (not want[0].isdigit() and want in t(answer))


def mean(xs):
    xs = [float(x) for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


def run_case(c, st, cfg, answers):
    """answers False measures retrieval only."""
    from .observability import trace
    t0, row = time.perf_counter(), {"id": c["id"], "q": c["q"], "type": c["type"], "split": c["split"], "expected": c["answer"]}
    with trace("evaluation_question", c["q"]) as t:
        r = pipeline.Retrieval(c["q"], st, cfg).execute()
        row |= {"retrieval_ms": round((time.perf_counter() - t0) * 1000), "trace_id": t.id}
        if c["evidence"]:
            row |= rank_metrics(r.pool, c["evidence"]) | context_metrics(r.ctx, c["evidence"])
        if answers:
            a = pipeline.answer_question(r)
            if a["error"]:
                raise RuntimeError(a["error"])
            pipeline.finish(t, r, a)
            ok = bool(a["answerable"] and c["evidence"] and correct(a["answer"], c["answer"]))
            row |= {"answered": a["answerable"], "answer": a["answer"][:300], "doubts": a["doubts"], "outcome": "right" if ok or not (a["answerable"] or c["evidence"]) else "wrong" if a["answerable"] else "refused",
                    "answer_ms": round((time.perf_counter() - t0) * 1000) - row["retrieval_ms"]}
    return row


def summarize(rows):
    ev = [r for r in rows if "recall" in r]
    out = {m: mean(r[m] for r in ev) for m in ("recall", "precision", "mrr", "ndcg", "map", "complete", "context_precision", "context_recall", "context_tokens")}
    out["retrieval_ms"] = round(statistics.median(r["retrieval_ms"] for r in rows)) if rows else None
    share = lambda x: mean(r["outcome"] == "right" for r in x) if x and "outcome" in x[0] else None
    out["by_type"] = {t: {"n": len(x), "complete": mean(r.get("complete") for r in x), "right": share(x)} for t in sorted({r["type"] for r in rows}) if (x := [r for r in rows if r["type"] == t])}
    out["multi_hop_coverage"] = mean(r["recall"] for r in ev if r["type"] == "multi-hop")
    if rows and "outcome" in rows[0]:
        bad = [r for r in rows if r["outcome"] == "wrong"]
        out |= {k: sum(r["outcome"] == k for r in rows) for k in ("right", "refused", "wrong")}
        out |= {"wrong_marked": sum(bool(r["doubts"]) for r in bad), "right_marked": sum(bool(r["doubts"]) for r in rows if r["outcome"] == "right" and r["answered"]), "answer_ms": round(statistics.median(r["answer_ms"] for r in rows))}
    return out


def evaluate(ds_id, name, st: AppSettings, cfg: RetrievalConfig, answers=False, split=None, experiment=None, progress=None):
    ds = run("MATCH (d:Dataset {id:$id}) RETURN d.collection AS c, d.name AS n", id=ds_id)
    if not ds:
        raise ValueError("Unknown dataset")
    if answers and not st.provider:
        raise ValueError("Connect a model first. Without one there are no answers to measure.")
    todo = cases(ds_id, split)
    if not todo:
        raise ValueError("The dataset has no questions in this split.")
    cfg = cfg.model_copy(update={"filters": Filters(collection=ds[0]["c"] or None)})
    ix.sync_profile(st.chunking, ds[0]["c"] or None)
    missing = [f"{c['q']} ({e['doc']})" for c in todo for e in c["evidence"] if not _doc_has(ds[0]["c"], e)]
    rows = []
    for i, c in enumerate(todo, 1):
        rows.append(run_case(c, st, cfg, answers))
        if progress:
            progress(i, len(todo))
    n = run("MATCH (c:Chunk {profile:$p})<-[:HAS_CHUNK]-(d:Document) WHERE $c IS NULL OR d.collection=$c RETURN count(c) AS n", p=ix.profile_id(st.chunking), c=ds[0]["c"] or None)[0]["n"]
    res = {"name": name, "dataset": ds_id, "dataset_name": ds[0]["n"], "split": split or ["all"], "questions": len(todo), "chunks": n, "k": K, "provider": st.model if answers else None, "config": cfg.model_dump(mode="json"),
           "chunking": st.chunking.model_dump(mode="json"), "metrics": summarize(rows), "labels_missing": missing}
    rid = ix.new_id()
    run("""MATCH (d:Dataset {id:$ds}) CREATE (e:EvalRun {id:$id, name:$name, experiment:$x, at:datetime(), summary:$s, rows:$r}) CREATE (d)-[:HAS_RUN]->(e)""", ds=ds_id, id=rid, name=name, x=experiment, s=json.dumps(res), r=json.dumps(rows))
    return {**res, "id": rid}, rows


def _doc_has(collection, ev):
    """A label whose text is nowhere in the extracted document points at an extraction error or a wrong label."""
    for r in run("MATCH (d:Document {status:'ready'}) WHERE $c IS NULL OR d.collection=$c RETURN d.id AS id, d.title AS t", c=collection or None):
        if norm(r["t"]) == norm(ev["doc"]):
            text = re.sub(r"\s+", " ", ix.load_doc(r["id"]).text).lower()
            return all(re.sub(r"\s+", " ", c).lower() in text for c in ev["contains"])
    return False


def variant_settings(v):
    """A variant overrides parts of the saved settings: {name, preset?, retrieval?, chunking?}"""
    st = get_settings()
    chunk = ChunkConfig(**{**st.chunking.model_dump(), **(v.get("chunking") or {})})
    cfg = RetrievalConfig(**{**st.retrieval.model_dump(), **PRESETS.get(v.get("preset") or "", {}), **(v.get("retrieval") or {})})
    return st.model_copy(update={"chunking": chunk}), cfg


@jobs.handler("evaluate")
def _job(jid, dataset, variants, provider=None, split=None):
    ids = []
    for n, v in enumerate(variants):
        st, cfg = variant_settings(v)
        step = lambda i, m: jobs.update(jid, stage=f"{v['name']}: question {i} of {m}", progress=(n + i / m) / len(variants))
        jobs.update(jid, stage=f"{v['name']}: preparing the index", progress=n / len(variants))
        ids.append(evaluate(dataset, v["name"], st, cfg, provider == "model", split, jid, step)[0]["id"])
    return {"runs": ids}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", nargs="*")
    ap.add_argument("--answers", action="store_true")
    ap.add_argument("--variants", nargs="*", default=["Default"])
    ap.add_argument("--chunking", help="JSON overrides")
    ap.add_argument("--json")
    o = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    import logging
    logging.getLogger("rag").setLevel(logging.CRITICAL)
    init_schema()
    jobs.start()
    load_benchmark()
    jobs.stop()
    allr = []
    for name in o.variants:
        st, cfg = variant_settings({"name": name, "preset": name, "chunking": json.loads(o.chunking) if o.chunking else None})
        res, rows = evaluate("benchmark", name, st, cfg, o.answers, o.split)
        allr.append((res, rows))
        print(name, json.dumps({k: v for k, v in res["metrics"].items() if k != "by_type"}))
        print("  by type", {k: (v["complete"], v["right"], v["n"]) for k, v in res["metrics"]["by_type"].items()}, "labels missing:", res["labels_missing"])
    if o.json:
        with open(o.json, "w", encoding="utf-8") as f:
            json.dump(allr, f, ensure_ascii=False)
