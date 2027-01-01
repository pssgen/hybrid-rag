"""The plain-language account shown with each answer. Every line is derived from what this run recorded."""
from .db import run

METHODS = {"vector": "by meaning", "bm25": "by keywords", "exact": "for exact names and codes", "graph": "through linked names"}


def _join(xs):
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1] if xs else ""


def _n(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def account(t, r, res):
    """{summary, steps: [{state, text}], unconfirmed: [text]}; state: done | retry | skipped | failed"""
    d, steps = t.detail, []
    add = lambda state, text: steps.append({"state": state, "text": text})
    if d["rewritten"] != d["original"]:
        add("done", f"Read the question as “{d['rewritten']}”, using the previous question.")
    add("done", f"Searched {_join(METHODS[m] for m in d['config']['methods'])}: {_n(len(d['chunks']), 'passage')} found.")
    for h in d["hops"]:
        add(*(("done", f"Found the fact in between: {h['answer']}. Then searched for that.") if h["answer"] else ("failed", f"Could not find the fact in between: {h['question']}")))
    model = f"{r.st.model}"
    if res["method"] == "passages":
        if res["error"]:
            add("failed", f"The model could not be used: {res['error']}")
        else:
            add("skipped", "No answer was written, because no model is connected.")
    elif r.ctx:
        add("done", f"Gave {model} " + ("the full text of the documents, because they are short." if d["whole"] else f"the best {_n(len(r.ctx), 'passage')} to read."))
        if res["retried"]:
            add("retry", "The first reply came without a quote that is in the passages, so the model was asked once more.")
        good = sum(q["found"] for q in res["quotes"])
        if not res["answerable"]:
            add("done", f"{model} found no answer in them.")
        else:
            add("done" if good else "failed", f"Looked up {_n(len(res['quotes']), 'quote')} in the passages: {good} found.")
            if good:
                add("failed" if res["doubts"] else "done", "Compared the answer's numbers and names with the quoted text: " + (f"{_n(len(res['doubts']), 'point')} could not be confirmed." if res["doubts"] else "all confirmed."))
    open_ = list(res["doubts"])
    for doc, page in {(q["doc"], q["page"]) for q in res["quotes"] if q["found"] and q.get("page")}:
        for p in run("MATCH (d:Document {id:$d})-[:HAS_PAGE]->(p:Page {number:$n}) WHERE p.method='ocr' RETURN d.title AS t, p.confidence AS c", d=doc, n=page):
            open_.append(f"Page {page} of {p['t']} was read from an image ({p['c']:.0%} certain), so small reading errors are possible.")
    summary = "These passages fit best." if res["method"] == "passages" else "No answer in the documents." if not res["answerable"] else "Answered, but not everything could be confirmed." if res["doubts"] else "Answered, and the quotes were confirmed."
    return {"summary": summary, "steps": steps, "unconfirmed": open_}
