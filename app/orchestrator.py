"""Chooses how to answer each question, checks the evidence, and tries another way when it is weak.

Plain rules over the question and the indexed documents, not a language model: fast, repeatable, and each choice has a stated reason."""
import re

from . import pipeline, query as qy, retrieval as rt
from .db import run
from .observability import current, span
from .providers import LLMError
from .settings import RetrievalConfig
from .tableqa import COMPARE, OPS

MAX_ATTEMPTS = 3
GOOD = 0.6   # a first answer this confident ends the search
RETRY = 0.8  # an answer found only by searching longer has to be clearer, because longer searches also find more wrong ones

# Every strategy runs all search methods, which takes milliseconds: leaving one out saved nothing and lost evidence when measured.
# Changing the weights per kind of question, and searching tables separately, were measured too: neither ever helped and both
# added wrong answers, so the first search always uses the configured settings.
# What differs is which extra searches run and how much evidence is kept.
ALL = ["vector", "bm25", "exact", "graph"]
STRATEGIES = {
    "exact": ("the names and codes in the question", dict(methods=ALL, multi_hop=False, decompose=False)),
    "tables": ("rows and columns that match the question", dict(methods=ALL, multi_hop=False, decompose=False)),
    "chain": ("one fact at a time across documents", dict(methods=ALL, multi_hop=True)),
    "parts": ("each part of the question on its own", dict(methods=ALL, decompose=True, top_k=8, context_tokens=1500)),
    "meaning": ("passages with the same meaning", dict(methods=ALL, multi_hop=False, decompose=False)),
    "explain": ("passages that describe the topic", dict(methods=ALL, multi_hop=False, decompose=False, top_k=8, context_tokens=1500)),
    "wide": ("everything, with more candidates", dict(methods=ALL, depth=80, rerank_pool=30, top_k=8, context_tokens=1600, tables_first=True, llm_rewrite=True)),
}
FALLBACK = {"exact": ["wide"], "tables": ["wide"], "chain": ["wide"], "parts": ["wide"], "meaning": ["wide"], "explain": ["wide"]}


def classify(q, filters, pid):
    """(strategy, reason, facts)"""
    codes, step, parts = sorted(qy.codes(q)), qy.nested(q), qy.decompose(q)
    scope = rt.Scope(filters, pid)
    d = "" if scope.docs is None else "WHERE d.id IN $docs"
    facts = run(f"""MATCH (d:Document {{status:'ready'}}) {d} OPTIONAL MATCH (d)-[:HAS_TABLE]->(t) RETURN count(DISTINCT d) AS documents, collect(t{{.headers, .title}}) AS tables""", docs=scope.docs)[0]
    terms = qy.content_terms(q)
    heads = max((len(terms & qy.content_terms(" ".join(t["headers"]) + " " + (t["title"] or ""))) for t in facts["tables"]), default=0)
    op = next((o for o, p in OPS if re.search(p, q, re.I)), "filter" if COMPARE.search(q) else None)
    facts = {"documents": facts["documents"], "tables": len(facts["tables"]), "table_match": heads, "codes": codes}
    if step:
        return "chain", "the question depends on another fact that has to be found first", facts
    if parts:
        return "parts", f"the question has {len(parts)} parts", facts
    if heads >= 2 or (heads and op):
        return "tables", "its words match the columns of a table" + (" and it asks for a calculation or comparison" if op else ""), facts
    if qy.is_open(q):
        return "explain", "it asks for an explanation, not a single fact", facts
    if codes:
        return "exact", f"it names {', '.join(codes[:3])}", facts
    if rt.query_entities(q):
        return "exact", "it mentions a name that occurs in the documents", facts
    return "meaning", "it uses no name or code from the documents, so the wording may differ", facts


def weakness(r, res, retry=False):
    """Why an attempt is not good enough, or None."""
    if not res["answerable"]:
        return res["reason"].rstrip(".")
    if res["confidence"] < (RETRY if retry else GOOD) and not res["conflicts"]:
        return f"the answer was only {res['confidence']:.0%} certain"
    return None


def unrelated(r):
    """Nothing found is even about the topic: a wider search would only bring worse passages."""
    s = r.sufficiency
    return s["top_rerank"] < -8 and s["coverage"] < 0.5 and s["reader_margin"] < -8


class Orchestrator:
    def __init__(self, question, st, base: RetrievalConfig, provider, previous=None):
        self.question, self.st, self.base, self.provider, self.previous = question, st, base, provider, previous
        self.best = None

    def steps(self):
        """Runs the attempts and yields a short line before each, for the progress display."""
        t = current()
        q = qy.follow_up(qy.clean_query(self.question), self.previous)
        pid = pipeline.profile_id(self.st.chunking)
        with span("choose_strategy", "orchestrator") as s:
            first, why, facts = classify(q, self.base.filters, pid)
            s.set(strategy=first, reason=why)
        t.detail["plan"] = {"strategy": first, "reason": why, "facts": facts}
        attempts, tried, llm_error, stop = [], [], None, None
        # The wider search rephrases the question with the connected model. Without one it only repeats the same words: measured,
        # that rescued none of the questions it was tried on and took seconds each time. The first search then widens itself instead.
        queue = [first, *(FALLBACK[first] if self.provider == "model" else [])][:MAX_ATTEMPTS]
        while queue:
            name = queue.pop(0)
            label, over = STRATEGIES[name]
            yield f"Searching {label}" if not attempts else f"Searching again: {label}"
            with span("attempt", "orchestrator", number=len(attempts) + 1, strategy=name) as s:
                # a weak first search is followed by the wider one, so it does not also search again within itself
                inner = {} if attempts or not queue else {"adaptive": False}
                cfg = RetrievalConfig(**{**self.base.model_dump(), **over, **inner, "filters": self.base.filters.model_dump()})
                r = pipeline.Retrieval(self.question, self.st, cfg, self.previous).execute()
                found = {k: t.detail[k] for k in ("queries", "rounds", "hops", "dropped", "sufficiency", "config", "parts", "entities", "original", "rewritten", "profile", "chunking", "context", "chunks")}
                hopeless = bool(r.sufficiency["missing_identifiers"] and not self._exists(r)) or unrelated(r)
                # a model call is expensive: while the evidence is weak and another search is left, search first
                use = self.provider
                if use == "model" and (llm_error or (not r.sufficiency["sufficient"] and queue and not hopeless)):
                    use = "extractive"
                if use == "model":
                    yield "Writing and checking the answer"
                try:
                    res = pipeline.answer_question(r, use)
                except LLMError as e:
                    llm_error = str(e)
                    res = pipeline.answer_question(r, "extractive")
                weak = weakness(r, res, bool(attempts))
                if weak and hopeless and queue:
                    stop = "nothing in the documents is about this" if unrelated(r) else "the name or code occurs nowhere"
                s.set(accepted=not weak, confidence=res["confidence"], weakness=weak)
            attempts.append({"strategy": name, "label": label, "weakness": weak, "confidence": res["confidence"], "answerable": res["answerable"], "passages": len(r.ctx),
                             "candidates": len(r.chunks), "methods": cfg.methods, "detail": found})
            tried.append((r, res, found, weak))
            if not weak or hopeless:
                break
        t.detail["stopped"] = stop
        self._choose(t, tried, attempts, llm_error)

    def _exists(self, r):
        """Do the question's identifiers occur anywhere in the searched documents?"""
        scope = rt.Scope(self.base.filters, r.pid)
        return any(rt._fulltext("ex", f'"{c.replace("-", " ")}"', 1, scope) for c in r.sufficiency["missing_identifiers"])

    def _choose(self, t, tried, attempts, llm_error):
        def value(i):
            r, res, _, weak = tried[i]
            usable = res["answerable"] and (i == 0 or not weak)  # searching longer also finds more wrong answers
            return (usable, res["confidence"] if usable else 0, r.sufficiency["sufficient"], -i)
        k = max(range(len(tried)), key=value)
        r, res, found, _ = tried[k]
        if k or (res["answerable"] and not value(k)[0]):
            if res["answerable"] and not value(k)[0]:  # every answer came from a doubtful retry: stay with the first refusal
                k = 0
                r, res, found, _ = tried[0]
        t.detail |= found
        for i, a in enumerate(attempts):
            a["chosen"] = i == k
            if i == k:
                a.pop("detail")  # already at the top level of the trace
        t.detail["attempts"] = attempts
        t.detail["llm_error"] = llm_error
        res["error"] = llm_error
        self.best = (r, res)
