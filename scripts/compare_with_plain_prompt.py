"""Does the pipeline answer better than the bare model? Same model, same passages, and a plain one-line instruction as the baseline.

python scripts/compare_with_plain_prompt.py dev|test [--docs DIR] [--load] [--model NAME] [--provider ollama] [--only pipeline|plain] [--alone] [--mixed]
Documents and questions are in sample/answers. --alone asks with just the one document in scope; otherwise every loaded document is searched.
--mixed changes the document with every question, so a local model cannot reuse what it has read: the slowest case. Run each system with
--only for fair times, because alternating makes the model read both instructions again every time.
Uses the database in NEO4J_URI, and only its collections 'answers' and 'sample'."""
import argparse
import json
import logging
import re
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import evaluate as ev, indexing as ix, jobs, pipeline, providers  # noqa: E402
from app.answering import ABSENT, SILENT, passages  # noqa: E402
from app.db import init_schema, run  # noqa: E402
from app.settings import ROOT, AppSettings, Filters  # noqa: E402

PLAIN = "Answer only from the passages below, or say that it is not there."


def grade(case, text):
    """right, refused or wrong. Every pattern in 'must' has to occur; without 'must' the documents do not hold the answer."""
    text = re.sub(r"\[\d+\]", "", text)
    refused = not text.strip() or bool(ABSENT.search(text) or SILENT.search(text)) or text.startswith("The documents do not cover")
    if case["must"] is None:
        return "right" if refused else "wrong"
    return "right" if all(re.search(p, text, re.I) for p in case["must"]) else "refused" if refused else "wrong"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("split", choices=["dev", "test", "all"])
    ap.add_argument("--docs", default=str(ROOT / "sample" / "answers"))
    ap.add_argument("--load", action="store_true", help="also load and search the benchmark documents")
    ap.add_argument("--alone", action="store_true")
    ap.add_argument("--mixed", action="store_true")
    ap.add_argument("--provider", default="ollama")
    ap.add_argument("--model", default="qwen2.5-coder:7b")
    ap.add_argument("--only", choices=["pipeline", "plain"])
    o = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    logging.getLogger("rag").setLevel(logging.CRITICAL)
    init_schema()
    jobs.start()
    st = AppSettings(provider=o.provider, model=o.model)
    todo = [j["job"] for f in sorted(Path(o.docs).iterdir()) if f.name != "questions.json" for j in [jobs.submit_file(f.name, f.read_bytes(), "answers")] if j.get("job")]
    jobs.wait(todo, 300)
    if o.load:
        ev.load_benchmark()
    jobs.stop()
    ix.sync_profile(st.chunking)
    ids = {r["f"].rsplit(".", 1)[0]: r["id"] for r in run("MATCH (d:Document {collection:'answers'}) RETURN d.filename AS f, d.id AS id")}
    pool = run("MATCH (d:Document) WHERE d.collection IN $c RETURN d.id AS id", c=["answers", "sample"] if o.load else ["answers"])
    cases = [c for c in json.loads((Path(o.docs) / "questions.json").read_text(encoding="utf-8")) if o.split in ("all", c["split"])]
    if o.mixed:
        turn = {}
        cases.sort(key=lambda c: turn.setdefault(c["doc"], []).append(1) or len(turn[c["doc"]]))
    pipeline.ask_all("Which model is loaded?", st=st, save=False)  # loading the models is not part of an answer's time
    print(f"{len(cases)} questions, {1 if o.alone else len(pool)} documents, {o.model}", flush=True)
    score = {}
    for c in cases:
        cfg = st.retrieval.model_copy(update={"filters": Filters(documents=[ids[c["doc"]]] if o.alone else [d["id"] for d in pool])})
        seen, t0 = {}, time.perf_counter()
        emit = lambda name, data: seen.setdefault(name, time.perf_counter() - t0) if name != "partial" or data else None
        if o.only != "plain":
            res = dict(pipeline.ask(c["q"], cfg, st=st, save=False, emit=emit))["answer"]
            row = (grade(c, res["answer"]), time.perf_counter() - t0, res["answer"], res["doubts"], seen.get("sources", 0), seen.get("partial", 0), res["retried"])
            hits = res["hits"]
            score.setdefault("pipeline", []).append(row)
            print(f"pipeline {row[0]:8}{row[1]:6.1f}s  sources {row[4]:.1f}s, first words {row[5]:.1f}s{', retried' if row[6] else ''} | {c['q']} | {row[2]!r} {'DOUBT ' + str(row[3]) if row[3] else ''}", flush=True)
        else:
            hits = dict(pipeline.ask(c["q"], cfg, st=st, save=False, only_search=True))["retrieval"]["hits"]
        if o.only != "pipeline":
            t0 = time.perf_counter()
            text = providers.complete(st, PLAIN, [{"role": "user", "content": f"{passages(hits)}\n\nQuestion: {c['q']}"}])
            row = (grade(c, text), time.perf_counter() - t0, text, [], 0, 0, False)
            score.setdefault("plain", []).append(row)
            print(f"plain    {row[0]:8}{row[1]:6.1f}s | {c['q']} | {row[2][:300]!r}", flush=True)
    for name, rows in score.items():
        t = sorted(r[1] for r in rows)
        n = {k: sum(r[0] == k for r in rows) for k in ("right", "refused", "wrong")}
        print(f"== {name}: {n}, wrong and marked {sum(r[0] == 'wrong' and bool(r[3]) for r in rows)}, right but marked {sum(r[0] == 'right' and bool(r[3]) for r in rows)}, "
              f"retried {sum(r[6] for r in rows)}, seconds median {statistics.median(t):.1f}, 90% {t[int(len(t) * .9)]:.1f}, max {t[-1]:.1f}")


if __name__ == "__main__":
    main()
