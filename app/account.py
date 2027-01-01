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
    d, steps, open_ = t.detail, [], []
    add = lambda state, text: steps.append({"state": state, "text": text})
    plan, attempts = d.get("plan"), d.get("attempts") or []
    if d["rewritten"] != d["original"]:
        add("done", f"Read the question as “{d['rewritten']}”, using the previous question.")
    if plan:
        add("done", f"Chose to search {STRATEGY_TEXT(plan['strategy'])}, because {plan['reason']}.")
    for i, a in enumerate(attempts):
        x = d if a.get("chosen") else a["detail"]
        add("done" if i == 0 else "retry", f"{'Searched' if i == 0 else 'Searched again'} {_join(METHODS[m] for m in a['methods'])}{f' in {_n(plan['facts']['documents'], 'document')}' if i == 0 else ''}: {_n(a['candidates'], 'passage')} found, {a['passages']} kept.")
        for q in x["queries"]:
            if q["kind"] == "expanded":
                kept = any(s.name == "adaptive_round" and s.attrs.get("kept") for s in t.spans)
                add("retry", "The evidence looked thin, so related words from the best passages were searched as well" + ("." if kept else ", but that found nothing better."))
        for h in x["hops"]:
            if h["answer"]:
                add("done", f"{'Worked out' if h.get('how') == 'inferred' else 'Found'} the fact in between: {h['answer']}." + (" The document does not say this directly; it fits because the next step then has a clear answer." if h.get("how") == "inferred" else ""))
            else:
                add("failed", f"Could not find the fact in between: {h['question']}")
        if a["weakness"]:
            last = i == len(attempts) - 1
            add("failed", f"{'Result not good enough' if not last else 'Stopped here'}: {a['weakness']}." + ("" if last else " Tried another way."))
    if d.get("stopped"):
        add("skipped", f"No wider search: {d['stopped']}, so more results would not help.")
    if not attempts:
        add("done", f"Searched {_join(METHODS[m] for m in d['config']['methods'])} with fixed settings: {_n(len(d['chunks']), 'passage')} found, {len(r.ctx)} kept.")
    spans = [s for s in t.spans if s.name == "rerank"]
    if spans:
        add("done", f"Reordered the passages with a second model that reads each one against the question ({_n(sum(s.attrs.get('candidates', 0) for s in spans), 'comparison')}).")
    if res["method"] == "table" and res["claims"]:
        c = res["claims"][0]
        add("done", f"{'Read the value from' if c['operation'] == 'lookup' else 'Calculated the answer from'} {_n(len(c['cells']), 'table cell')} and repeated it as a check.")
    elif res["method"] == "comparison" and res["claims"]:
        add("done", "Took one value for each side from a sentence about exactly that thing, and calculated the difference.")
    elif any(s.name == "table_reasoning" and s.attrs.get("tables") for s in t.spans):
        add("skipped", "No table calculation: the question does not match the rows and columns of the tables found.")
    if any(c.get("method") == "quote" for c in res["claims"]):
        add("done", "The model gave no statement that passed the checks, so the sentence that answers the question was quoted instead.")
    if d.get("llm_error"):
        add("failed", f"The language model could not be used: {d['llm_error']} The sources are quoted instead.")
    elif res["claims"] and res["method"] == "extractive":
        add("done", "Quoted the sentence that answers the question." if not r.st.provider or res["provider"] == "extractive" else "Answered with a quote.")
    used = {m for q in d["queries"] for m in q["results"]} | {m for a in attempts for m in a["methods"]}
    if "graph" in used and not d["entities"]:
        add("skipped", "Linked names were no help: the question contains no name known from the documents.")
    elif attempts and "graph" not in used:
        add("skipped", "Did not follow linked names: not needed for this kind of question.")
    checked = [c for c in res["claims"] + res["rejected"] if c.get("source")]
    if checked:
        good = sum(c["status"] == "verified" for c in checked)
        add("done" if good == len(checked) else "failed", f"Checked {_n(len(checked), 'statement')} against the sources: {good} confirmed" + (f", {len(checked) - good} withheld." if good < len(checked) else "."))
    if res["claims"] and any(s.name == "find_conflicts" for s in t.spans):
        add("done", f"Looked for contradictions in the other passages: {_n(len(res['conflicts']), 'conflict')} found." if res["conflicts"] else "Looked for contradictions in the other passages: none found.")

    for c in res["rejected"]:
        open_.append(f"{c['text']} ({c['reason'] or 'the answer as a whole was not reliable enough'})")
    for c in res["conflicts"]:
        open_.append(f"The sources disagree. {c['title']} says: “{c['other']}”")
    s = r.sufficiency
    if s["missing_identifiers"]:
        open_.append(f"{_join(s['missing_identifiers'])} does not occur in the passages found.")
    elif not res["answerable"] and s["missing_terms"]:
        open_.append(f"These words of the question were not found in the evidence: {', '.join(s['missing_terms'][:5])}.")
    open_ += res["notes"]
    cited = {(c["doc"], h["page"]) for c in res["claims"] if (h := r.ctx[c["source"] - 1]) and h["page"]}
    for doc, page in cited:
        for p in run("MATCH (d:Document {id:$d})-[:HAS_PAGE]->(p:Page {number:$n}) WHERE p.method='ocr' RETURN d.title AS t, p.confidence AS c", d=doc, n=page):
            open_.append(f"Page {page} of {p['t']} was read from an image ({p['c']:.0%} certain), so small reading errors are possible.")
    retries = max(len(attempts) - 1, 0)
    summary = ("Answered" if res["answerable"] else "Not answered") + f" after {_n(len(attempts) or 1, 'search').replace('searchs', 'searches')}"
    summary += f", {_n(sum(c['status'] == 'verified' for c in res['claims']), 'statement')} confirmed" if res["answerable"] else ""
    return {"summary": summary + ".", "steps": steps, "unconfirmed": open_, "retries": retries}


def STRATEGY_TEXT(name):
    from .orchestrator import STRATEGIES
    return "for " + STRATEGIES[name][0]
