"""One question from text to checked answer: find passages, let the model read them once, check its quotes.
Every step is recorded in the trace for the Retrieval Debugger."""
import contextvars
import uuid
from concurrent.futures import ThreadPoolExecutor

from . import answering, query as qy, reranking as rr, retrieval as rt
from .db import run
from .indexing import ensure_profile, load_doc, missing_documents, profile_id
from .models import count_tokens, qa
from .observability import current, log, span, trace
from .providers import LLMError, is_local
from .settings import AppSettings, RetrievalConfig, get_settings

_pool = ThreadPoolExecutor(12, thread_name_prefix="search")
NEAR = 7.0  # a passage scored this far below the best one is left out: reading it costs time and invites mistakes


def _brief(h, **kw):
    return {"id": h["id"], "title": h["title"], "heading": h["heading"], "page": h["page"], "kind": h["kind"], "tokens": h["tokens"], "snippet": h["text"][:280], **kw}


class Retrieval:
    def __init__(self, question, st: AppSettings, cfg: RetrievalConfig, previous=None, other=None):
        """other: a second reading of a follow-up question, searched as well."""
        self.original, self.st, self.cfg, self.other = question, st, cfg, other
        self.q = qy.follow_up(qy.clean_query(question), previous)
        self.pid, self.model = profile_id(st.chunking), st.chunking.embed_model
        self.lists, self.rounds, self.hops, self.queries = [], [], [], []
        self.dropped, self.ctx, self.pool = [], [], []
        self.chunks = {}

    def _search(self, text, kind, weight, scope):
        entry = {"text": text, "kind": kind, "weight": weight, "results": {}}
        self.queries.append(entry)
        # the searches wait on the database, not on this process, so they run side by side
        jobs = [(m, _pool.submit(contextvars.copy_context().run, rt.search, m, text, self.cfg.depth, scope, self.model)) for m in self.cfg.methods]
        for m, job in jobs:
            hits = job.result()
            self.lists.append((m, weight, hits))
            entry["results"][m] = [{"id": h["id"], "rank": i, "score": round(h["score"], 4), **({"paths": h["paths"]} if h.get("paths") else {})} for i, h in enumerate(hits, 1)]
            for h in hits:
                self.chunks.setdefault(h["id"], h)

    def _rank(self, question, reason, pool=None):
        """Fuse all lists so far and rerank against `question`."""
        fused = rt.fuse(self.lists, self.cfg)
        t = current()
        if t is not None and t.emit and not self.rounds:  # first sight of the sources, before any model has read them
            t.emit("sources", [{"doc": h["doc"], "title": h["title"], "heading": h["heading"], "page": h["page"]} for h in fused[:3]])
        before = {h["id"]: i for i, h in enumerate(fused, 1)}
        ranked = rr.rerank(question, fused, self.cfg.model_copy(update={"rerank_pool": min(pool or 100, self.cfg.rerank_pool)}))
        self.rounds.append({"reason": reason, "question": question, "fused": [
            {"id": h["id"], "rank": before[h["id"]], "score": round(h["score"], 5), "ranks": h["ranks"]} for h in sorted(ranked, key=lambda h: before[h["id"]])],
            "reranked": [{"id": h["id"], "rank": i, "was": before[h["id"]], "score": round(h["rerank"], 3) if "rerank" in h else None} for i, h in enumerate(ranked, 1)]})
        return ranked

    def _hop(self, scope):
        """'Who leads the team that built X?' needs the passage about that team. A small reader names the team, and its name is
        searched next. It only steers the search; the answer comes from the passages."""
        q, links, seen = self.q, [], set()
        for _ in range(3):
            step = qy.nested(q)
            if not step or q in seen:
                break
            seen.add(q)
            inner, template = step
            with span("hop", "retrieval", number=len(self.hops) + 1) as s:
                self._search(inner, "sub-question", 0.8, scope)
                ranked = self._rank(inner, "first hop", 10)[:4]
                read = qa(inner, [f"{h['heading'].split(' > ')[-1] or h['title']}.\n{h['text']}" for h in ranked]) if ranked else []
                best = max(range(len(read)), key=lambda i: read[i]["margin"], default=None)
                found = read[best] if best is not None and read[best]["margin"] > 0 and read[best]["answer"] else None
                s.set(resolved=bool(found))
                self.hops.append({"question": inner, "answer": found["answer"] if found else None, "chunk": ranked[best]["id"] if found else None, "next": template.format(found["answer"]) if found else None})
                if not found:
                    break
                links.append(ranked[best])
                q = template.format(found["answer"])
                self._search(q, "second hop", 1.0, scope)
        return (q if links else None), links

    def execute(self):
        cfg, t = self.cfg, current()
        scope = rt.Scope(cfg.filters, self.pid)
        with span("understand_query", "query") as s:
            parts = qy.decompose(self.q) if cfg.decompose else []
            entities = [e["name"] for e in rt.query_entities(self.q)]
            s.set(parts=len(parts), entities=len(entities), rewritten=self.q != self.original)
        self._search(self.q, "rewritten" if self.q != self.original else "original", 1.0, scope)
        if self.other:
            self._search(self.other, "other reading", 1.0, scope)
        for p in parts:
            self._search(p, "sub-question", 0.7, scope)
        main, must = self._rank(self.q, "initial"), []
        final_q, links = self._hop(scope) if cfg.multi_hop else (None, [])
        if final_q:
            # the chain itself is the evidence, so its links come first
            second = self._rank(final_q, "after resolving hops", 14)
            must = second[:1] + links
            main = [h for pair in zip(second + [None] * len(main), main + [None] * len(second)) for h in pair if h]
        else:
            # each part of a compound question, and each reading of a follow-up, gets its own best passage
            for p in parts + ([self.other] if self.other else []):
                must += self._rank(p, "part")[:1]
            must = main[:1] + must if must else []
        self.parts = parts
        self._context(list({h["id"]: h for h in must + main}.values()), {h["id"] for h in must}, scope)
        if t is not None:
            t.detail |= {"original": self.original, "rewritten": self.q, "entities": entities, "parts": parts, "hops": self.hops, "queries": self.queries, "rounds": self.rounds,
                         "dropped": self.dropped, "profile": self.pid, "config": cfg.model_dump(mode="json"), "chunking": self.st.chunking.model_dump(mode="json"), "whole": self.whole,
                         "context": [_brief(h, text=h["text"], parts=h["parts"]) for h in self.ctx], "chunks": {i: _brief(h) for i, h in self.chunks.items()}}
        return self

    def _context(self, ranked, must, scope):
        """Few words, but enough to understand them: a short document goes in whole, and a passage from a longer one brings the
        text around it, so that 'it', tables and lists make sense."""
        cfg, st = self.cfg, self.st
        room = cfg.context_local if not st.provider or is_local(st.provider, st.base_url) else cfg.context_online
        with span("build_context", "context") as s:
            uniq, self.dropped = rr.deduplicate(ranked, cfg.dedup)
            self.pool = uniq = rr.diversify(uniq, cfg.mmr, cfg.top_k, self.model)
            # everything fits: always the same text in the same order, which a local model keeps ready from the last question
            small = library(scope, room) if uniq else None
            self.whole = bool(small)
            spans = small or self._spans(uniq, must, room, scope)
            self.ctx = spans
            s.set(passages=len(spans), tokens=sum(h["tokens"] for h in spans), whole_library=self.whole)

    def _spans(self, ranked, must, room, scope):
        out, used, docs = [], 0, {}
        top = max((h.get("rerank", 0) for h in ranked), default=0)
        for h in ranked:
            if len(out) >= self.cfg.top_k:
                break
            d = docs[h["doc"]] = docs.get(h["doc"]) or _Doc(h["doc"])
            a, b = h["start"], h["end"]
            if any(o["doc"] == h["doc"] and o["start"] <= a and b <= o["end"] for o in out):
                continue
            if out and h["id"] not in must and h.get("rerank", 0) < top - NEAR:
                self.dropped.append({"id": h["id"], "title": h["title"], "reason": "much less relevant than the best passage"})
                continue
            left = room - used
            if out and d.tokens(a, b) > left:
                self.dropped.append({"id": h["id"], "title": h["title"], "reason": "over the context token budget"})
                continue
            # the best passage may take most of the room, later ones only a little
            a, b = d.grow(a, b, int(left * 0.8) if not out else min(left, 120))
            near = next((o for o in out if o["doc"] == h["doc"] and a <= o["end"] + 4 and b >= o["start"] - 4), None)
            if near:  # touching passages become one
                a, b = min(a, near["start"]), max(b, near["end"])
                used -= near["tokens"]
                near |= {"start": a, "end": b, "text": d.text[a:b], "tokens": d.tokens(a, b), "parts": [*near["parts"], h["id"]]}
                used += near["tokens"]
                continue
            p = {**h, "start": a, "end": b, "text": d.text[a:b], "prefix_len": 0, "parts": [h["id"]], "matched_id": h["id"]}
            if h["prefix_len"] and a == h["start"]:  # rows from the middle of a long table keep their header
                p |= {"text": h["text"][:h["prefix_len"]] + p["text"], "prefix_len": h["prefix_len"]}
            p["tokens"] = count_tokens(p["text"])
            out.append(p)
            used += p["tokens"]
        return out


class _Doc:
    def __init__(self, doc_id):
        d = load_doc(doc_id)
        self.text, self.blocks = d.text, [(b.start, b.end) for b in d.blocks]

    def tokens(self, a, b):
        return count_tokens(self.text[a:b])

    def grow(self, a, b, limit):
        """Add whole blocks before and after, in turn, while they fit."""
        if len(self.text) < limit * 8 and self.tokens(0, len(self.text)) <= limit:
            return 0, len(self.text)
        before, after = [x for x in self.blocks if x[1] <= a], [x for x in self.blocks if x[0] >= b]
        back = True
        while before or after:
            if back and before or not after:
                na, nb = before.pop()[0], b
                if self.tokens(na, nb) > limit:
                    before = []
                    na = a
            else:
                na, nb = a, after.pop(0)[1]
                if self.tokens(na, nb) > limit:
                    after = []
                    nb = b
            a, b, back = na, nb, not back
        return a, b


def library(scope, room):
    """All documents in scope as one passage each, if together they fit; otherwise None."""
    rows = run("""MATCH (d:Document {status:'ready'}) WHERE $docs IS NULL OR d.id IN $docs RETURN d.id AS doc, d.title AS title, d.characters AS n ORDER BY d.created, d.id LIMIT 7""", docs=scope.docs)
    if not rows or len(rows) > 6 or any(scope.pages) or sum(r["n"] or 0 for r in rows) > room * 8:
        return None
    out = []
    for r in rows:
        d = load_doc(r["doc"])
        if d and d.text.strip():
            out.append({"id": f"{r['doc']}:all", "doc": r["doc"], "title": r["title"], "heading": "", "text": d.text, "page": None, "page_end": None, "kind": "text", "start": 0, "end": len(d.text),
                        "prefix_len": 0, "tokens": count_tokens(d.text), "parts": [], "ranks": {}})
    return out if sum(p["tokens"] for p in out) <= room else None


def source_view(h, i=0):
    return {k: h.get(k) for k in ("id", "doc", "title", "heading", "page", "page_end", "kind", "text", "tokens", "start", "end", "paths", "also_in")} | {
        "n": i, "ranks": h.get("ranks", {}), "rerank": round(h["rerank"], 2) if "rerank" in h else None}


def check_index(st):
    return len(missing_documents(ensure_profile(st.chunking)))


def best_passages(r, n=3):
    """Without a model the passages themselves are the result, in the size they were found."""
    return [h for h in r.pool if h.get("rerank", 0) > -9][:n]


def answer_question(r: Retrieval, role="", talk="", ask_as=None):
    """-> the answer payload. Without a model, or if it fails, only the passages."""
    st, error = r.st, None
    if st.provider and r.ctx:
        try:
            return answering.answer(st, ask_as or r.q, r.ctx, role, talk)
        except LLMError as e:
            error = str(e)
    if not r.ctx:
        return answering.result(False, answering.NOT_COVERED, reason="No passage matched the question.")
    found = best_passages(r)
    return answering.result(False, "", method="passages", error=error, passages=[source_view(h, i) for i, h in enumerate(found, 1)])


def ask(question, cfg=None, previous=None, save=True, st=None, only_search=False, emit=None, role="", talk="", other=None, ask_as=None):
    """Yields ('retrieval', ...), then ('answer', ...)."""
    st = st or get_settings()
    cfg = cfg or st.retrieval
    with trace("question" if save else "evaluation_question", question) as t:
        t.emit = emit
        r = Retrieval(question, st, cfg, previous, other).execute()
        yield "retrieval", _found(t, r)
        if only_search:
            return
        res = answer_question(r, role, talk, ask_as)
        finish(t, r, res)
        yield "answer", {**res, "trace_id": t.id, "hits": [source_view(h, i) for i, h in enumerate(r.ctx, 1)]}
        if save:  # bookkeeping happens after the answer is on screen
            with span("save_provenance", "graph"):
                _save(t.id, r, res)


def _found(t, r):
    return {"trace_id": t.id, "question": r.q, "rewritten": r.q != r.original, "entities": t.detail["entities"], "hops": r.hops, "hits": [source_view(h, i) for i, h in enumerate(r.ctx, 1)]}


def finish(t, r, res):
    """Name the section and page of each quote, and write the account of what was done."""
    from .account import account
    for q in res["quotes"]:
        if not q["found"]:
            continue
        h = r.ctx[q["source"] - 1]
        q |= {"doc": h["doc"], "title": h["title"], "heading": h["heading"], "page": h["page"], "chunk": h.get("matched_id")}
        if q["start"] >= h["prefix_len"]:
            q["doc_start"], q["doc_end"] = (h["start"] + x - h["prefix_len"] for x in (q["start"], q["end"]))
            inside = run("""MATCH (c:Chunk {profile:$p}) WHERE c.doc=$d AND c.indexed AND c.start <= $a AND c.end > $a RETURN c.id AS chunk, c.heading AS heading, c.page AS page
                            ORDER BY c.end - c.start DESC LIMIT 1""", p=r.pid, d=h["doc"], a=q["doc_start"])
            q |= inside[0] if inside else {}
    t.detail["answer"] = {k: res[k] for k in ("answerable", "answer", "reason", "quotes", "doubts", "method", "retried", "raw")}
    res["account"] = t.detail["account"] = account(t, r, res)


def _save(tid, r, res):
    """(Question)-[:HAS_RUN]->(RetrievalRun)-[:RETRIEVED]->(Chunk), (RetrievalRun)-[:QUOTES {span}]->(Chunk)"""
    run("""MERGE (q:Question {id:$qid}) ON CREATE SET q.text=$text, q.created=datetime()
           CREATE (x:RetrievalRun {id:$tid, trace:$tid, at:datetime(), profile:$pid, method:$m, answer:$ans, answerable:$ok, confirmed:$sure}) CREATE (q)-[:HAS_RUN]->(x)
           WITH x UNWIND $h AS h MATCH (c:Chunk {id:h.id}) CREATE (x)-[:RETRIEVED {rank:h.rank, rerank:h.rerank}]->(c)""",
        qid=uuid.uuid5(uuid.NAMESPACE_OID, r.original.lower().strip()).hex, text=r.original, tid=tid, pid=r.pid, m=res["method"], ans=res["answer"], ok=res["answerable"], sure=not res["doubts"],
        h=[{"id": h["id"], "rank": i, "rerank": h.get("rerank")} for i, h in enumerate(r.pool[:r.cfg.top_k], 1)])
    run("""MATCH (x:RetrievalRun {id:$tid}) UNWIND $q AS q MATCH (c:Chunk {id:q.chunk}) CREATE (x)-[:QUOTES {quote:q.quote, doc_start:q.doc_start, doc_end:q.doc_end}]->(c)""", tid=tid,
        q=[{k: q.get(k) for k in ("quote", "chunk", "doc_start", "doc_end")} for q in res["quotes"] if q["found"]])


def ask_all(*a, **k):
    out = {}
    for name, data in ask(*a, **k):
        out[name] = data
    log("question_done", "pipeline", answerable=out.get("answer", {}).get("answerable"), doubts=len(out.get("answer", {}).get("doubts", [])))
    return out
