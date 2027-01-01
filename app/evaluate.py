"""Evaluation datasets, experiments and confidence calibration. Every number comes from running the real pipeline.

CLI: python -m app.evaluate [--split test] [--provider extractive] [--methods all|final] [--json out.json]"""
import argparse
import json
import math
import re
import statistics
import sys
import time

import numpy as np

from . import indexing as ix, jobs, orchestrator, pipeline
from .db import init_schema, run
from .models import cosine_matrix, embed
from .settings import ROOT, AppSettings, ChunkConfig, Filters, RetrievalConfig, get_settings

K = 5
BENCH = ROOT / "sample" / "benchmark"
_plain = dict(dedup=1.0, decompose=False, multi_hop=False, adaptive=False)
PRESETS = {
    "Vector only": dict(methods=["vector"], reranker="none", **_plain), "BM25 only": dict(methods=["bm25"], reranker="none", **_plain),
    "Graph only": dict(methods=["graph"], reranker="none", **_plain), "Hybrid": dict(methods=["vector", "bm25", "graph"], reranker="none", **_plain),
    "Hybrid + cross-encoder": dict(methods=["vector", "bm25", "graph"], reranker="cross-encoder", **_plain),
    "Hybrid + blended rerank": dict(reranker="blend", **_plain), "Fixed default": {}, "Orchestrator": {}}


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


def correct(answer, claims, expected):
    """The expected value must appear as a whole token sequence in the answer or its claims."""
    if not expected:
        return None
    t = lambda s: " " + " ".join(re.findall(r"[\w.%]+", re.sub(r"(?<=\d),(?=\d{3})", "", str(s).lower()))).replace(". ", " ").rstrip(".") + " "
    want = t(expected).strip()
    text = t(answer) + t(" ".join(c["text"] for c in claims))
    return f" {want} " in text or (not want[0].isdigit() and want in text)


def mean(xs):
    xs = [float(x) for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


def run_case(c, st, cfg, provider, orchestrate=False):
    """provider None measures retrieval only."""
    t0, row = time.perf_counter(), {"id": c["id"], "q": c["q"], "type": c["type"], "split": c["split"], "expected": c["answer"]}
    from .observability import trace
    with trace("evaluation_question", c["q"]) as t:
        if orchestrate:
            o = orchestrator.Orchestrator(c["q"], st, cfg, provider or "extractive")
            for _ in o.steps():
                pass
            r, done = o.best
            row |= {"strategy": t.detail["plan"]["strategy"], "attempts": len(t.detail["attempts"])}
        else:
            r, done = pipeline.Retrieval(c["q"], st, cfg).execute(), None
        row["retrieval_ms"] = round((time.perf_counter() - t0) * 1000)
        row["trace_id"] = t.id
        if c["evidence"]:
            row |= rank_metrics(r.pool, c["evidence"]) | context_metrics(r.ctx, c["evidence"])
        if provider:
            a = done or pipeline.answer_question(r, provider)
            pipeline.finish(t, r, a)
            drafted = [x for x in a["claims"] + a["rejected"] if x.get("source")]
            ok = correct(a["draft"], drafted, c["answer"]) if c["evidence"] else False
            row |= {"answered": a["answerable"], "answer": a["answer"][:300], "reason": a["reason"], "confidence": a["confidence"], "features": a["features"], "drafted": bool(drafted), "draft_correct": bool(ok),
                    "correct": bool(a["answerable"] and ok) if c["evidence"] else None, "abstained_right": a["answerable"] == bool(c["evidence"]), "answer_ms": round((time.perf_counter() - t0) * 1000) - row["retrieval_ms"],
                    "draft_faithfulness": mean(x["status"] == "verified" for x in drafted) if drafted else None, "conflict_found": bool(a["conflicts"]) if c["conflict"] else None, "false_conflict": bool(a["conflicts"]) if not c["conflict"] and a["answerable"] else None}
            if a["claims"]:
                by = {i: h for i, h in enumerate(r.ctx, 1)}
                row["citation_accuracy"] = mean(any(has(by[x["source"]], e) for e in c["evidence"]) for x in a["claims"])
                row["relevancy"] = round(float(cosine_matrix(embed([c["q"]]), embed([a["answer"] + " " + a["claims"][-1]["text"]]))[0][0]), 4)
    return row


def summarize(rows):
    ev = [r for r in rows if "recall" in r]
    out = {m: mean(r[m] for r in ev) for m in ("recall", "precision", "mrr", "ndcg", "map", "complete", "context_precision", "context_recall", "context_tokens")}
    if any("attempts" in r for r in rows):
        out["searches_per_question"] = mean(r["attempts"] for r in rows)
    out["retrieval_ms"] = round(statistics.median(r["retrieval_ms"] for r in rows)) if rows else None
    out["by_type"] = {t: {"n": len(x), "complete": mean(r.get("complete") for r in x), "correct": mean(r.get("correct") for r in x)} for t in sorted({r["type"] for r in rows}) if (x := [r for r in rows if r["type"] == t])}
    multi = [r for r in ev if r["type"] == "multi-hop"]
    out["multi_hop_coverage"] = mean(r["recall"] for r in multi)
    if any("answered" in r for r in rows):
        no = [r for r in rows if "recall" not in r]
        given = [r for r in rows if r["answered"]]
        out |= {"correct": mean(r["correct"] for r in ev), "answer_precision": mean(r["draft_correct"] for r in given), "wrong_answers": sum(not r["draft_correct"] for r in given), "answers_given": len(given),
                "faithfulness": mean(r["draft_faithfulness"] for r in rows), "citation_accuracy": mean(r.get("citation_accuracy") for r in rows if "recall" in r), "relevancy": mean(r.get("relevancy") for r in rows),
                "abstention_accuracy": mean(r["abstained_right"] for r in rows), "refused_unanswerable": mean(not r["answered"] for r in no), "wrongly_refused": mean(not r["answered"] for r in ev),
                "conflicts_found": mean(r["conflict_found"] for r in rows), "false_conflicts": sum(bool(r["false_conflict"]) for r in rows), "answer_ms": round(statistics.median(r["answer_ms"] for r in rows)),
                "brier": mean((r["confidence"] - r["draft_correct"]) ** 2 for r in rows if r["drafted"])}
    return out


def evaluate(ds_id, name, st: AppSettings, cfg: RetrievalConfig, provider=None, split=None, experiment=None, progress=None, save=True, orchestrate=False):
    ds = run("MATCH (d:Dataset {id:$id}) RETURN d.collection AS c, d.name AS n", id=ds_id)
    if not ds:
        raise ValueError("Unknown dataset")
    todo = cases(ds_id, split)
    if not todo:
        raise ValueError("The dataset has no questions in this split.")
    cfg = cfg.model_copy(update={"filters": Filters(collection=ds[0]["c"] or None)})
    ix.sync_profile(st.chunking, ds[0]["c"] or None)
    missing = [f"{c['q']} ({e['doc']})" for c in todo for e in c["evidence"] if not _doc_has(ds[0]["c"], e)]
    rows = []
    for i, c in enumerate(todo, 1):
        rows.append(run_case(c, st, cfg, provider, orchestrate))
        if progress:
            progress(i, len(todo))
    n = run("MATCH (c:Chunk {profile:$p})<-[:HAS_CHUNK]-(d:Document) WHERE $c IS NULL OR d.collection=$c RETURN count(c) AS n", p=ix.profile_id(st.chunking), c=ds[0]["c"] or None)[0]["n"]
    res = {"name": name, "dataset": ds_id, "dataset_name": ds[0]["n"], "split": split or ["all"], "questions": len(todo), "chunks": n, "k": K, "provider": provider, "orchestrated": orchestrate, "config": cfg.model_dump(mode="json"),
           "chunking": st.chunking.model_dump(mode="json"), "metrics": summarize(rows), "labels_missing": missing}
    if save:
        rid = ix.new_id()
        run("""MATCH (d:Dataset {id:$ds}) CREATE (e:EvalRun {id:$id, name:$name, experiment:$x, at:datetime(), summary:$s, rows:$r}) CREATE (d)-[:HAS_RUN]->(e)""", ds=ds_id, id=rid, name=name, x=experiment, s=json.dumps(res), r=json.dumps(rows))
        res["id"] = rid
    return res, rows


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


def orchestrated(v):
    """Presets and single-setting variants are fixed setups by definition."""
    return v["orchestrate"] if v.get("orchestrate") is not None else v.get("preset") == "Orchestrator"


@jobs.handler("evaluate")
def _job(jid, dataset, variants, provider=None, split=None):
    ids = []
    for n, v in enumerate(variants):
        st, cfg = variant_settings(v)
        step = lambda i, m: jobs.update(jid, stage=f"{v['name']}: question {i} of {m}", progress=(n + i / m) / len(variants))
        jobs.update(jid, stage=f"{v['name']}: preparing the index", progress=n / len(variants))
        ids.append(evaluate(dataset, v["name"], st, cfg, provider, split, jid, step, orchestrate=orchestrated(v))[0]["id"])
    return {"runs": ids}


# --- calibration ------------------------------------------------------------------------------------------------
def fit(rows, l2=0.05, steps=4000):
    """Logistic regression on drafted answers: how likely is this draft correct?"""
    X, y = np.array([r["features"] for r in rows]), np.array([float(r["draft_correct"]) for r in rows])
    w, b = np.zeros(X.shape[1]), 0.0
    for _ in range(steps):
        p = 1 / (1 + np.exp(-(X @ w + b)))
        w -= 0.5 * (X.T @ (p - y) / len(y) + l2 * w / len(y))
        b -= 0.5 * float((p - y).mean())
    return {"bias": round(float(b), 4), "w": [round(float(v), 4) for v in w]}


def brier(rows, cal):
    return mean((pipeline.confidence(r["features"], cal) - r["draft_correct"]) ** 2 for r in rows)


def calibrate(ds_id, provider="extractive"):
    """Fit on every question outside the test split, and keep the result only if it also helps on the test split."""
    st = get_settings()
    _, rows = evaluate(ds_id, "Calibration", st, st.retrieval, provider, save=False, orchestrate=st.orchestrate)
    fit_on, held = [r for r in rows if r["drafted"] and r["split"] != "test"], [r for r in rows if r["drafted"] and r["split"] == "test"]
    if len(fit_on) < 15 or len({r["draft_correct"] for r in fit_on}) < 2 or len(held) < 5:
        raise ValueError("Calibration needs at least 15 answered questions outside the test split, with both right and wrong answers, and 5 in it.")
    cal, old = fit(fit_on), pipeline.calibration()
    a, b = brier(held, old), brier(held, cal)
    kept = b < a
    if kept:
        run("MERGE (c:Settings {id:'calibration'}) SET c.json=$j, c.updated=datetime()", j=json.dumps({**cal, "source": ds_id, "provider": provider}))
    return {"fitted_on": len(fit_on), "tested_on": len(held), "brier_before": a, "brier_after": b, "kept": kept}


@jobs.handler("calibrate")
def _calibrate(jid, dataset, provider="extractive"):
    jobs.update(jid, stage="Running the evaluation set", progress=0.1)
    return calibrate(dataset, provider)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", nargs="*")
    ap.add_argument("--provider", default="extractive")
    ap.add_argument("--variants", nargs="*", default=["Orchestrator"])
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
        res, rows = evaluate("benchmark", name, st, cfg, None if o.provider == "none" else o.provider, o.split, orchestrate=name == "Orchestrator")
        allr.append((res, rows))
        print(name, json.dumps({k: v for k, v in res["metrics"].items() if k != "by_type"}))
        print("  by type", {k: (v["complete"], v["correct"], v["n"]) for k, v in res["metrics"]["by_type"].items()}, "labels missing:", res["labels_missing"])
    if o.json:
        with open(o.json, "w", encoding="utf-8") as f:
            json.dump(allr, f, ensure_ascii=False)
