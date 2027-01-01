"""One question from text to verified answer. Every decision is recorded in the trace for the Retrieval Debugger."""
import contextvars
import json
import math
import re
import uuid
from concurrent.futures import ThreadPoolExecutor

from . import facts, generation as gen, query as qy, reranking as rr, retrieval as rt, tableqa, verification as ver
from .db import run
from .entities import entities_in, sentences
from .indexing import ensure_profile, missing_documents, profile_id
from .observability import current, log, span, trace
from .settings import AppSettings, RetrievalConfig, get_settings

_pool = ThreadPoolExecutor(12, thread_name_prefix="search")
NO_EVIDENCE = "I could not find sufficient evidence for this in your documents."
# Logistic weights over [retrieval, reader, coverage, verified share, table]. Replaced by calibration on an evaluation set.
DEFAULT_CAL = {"bias": -3.2, "w": [1.2, 2.2, 1.6, 2.0, 1.6], "source": "default"}


def _sig(x):
    return 1 / (1 + math.exp(-max(min(x, 30), -30)))


def _brief(h, **kw):
    return {"id": h["id"], "title": h["title"], "heading": h["heading"], "page": h["page"], "kind": h["kind"], "tokens": h["tokens"], "snippet": h["text"][:280], **kw}


class Retrieval:
    def __init__(self, question, st: AppSettings, cfg: RetrievalConfig, previous=None):
        self.original, self.st, self.cfg = question, st, cfg
        self.q = qy.follow_up(qy.clean_query(question), previous)
        self.pid, self.model = profile_id(st.chunking), st.chunking.embed_model
        self.lists, self.rounds, self.hops, self.queries = [], [], [], []
        self.dropped, self.ctx, self.pool, self.spans = [], [], [], []
        self.chunks = {}

    # --- stages -------------------------------------------------------------------------------------------------
    def _search(self, text, kind, weight, depth, scope):
        entry = {"text": text, "kind": kind, "weight": weight, "results": {}}
        self.queries.append(entry)
        # the searches wait on the database, not on this process, so they run side by side
        jobs = [(m, _pool.submit(contextvars.copy_context().run, rt.search, m, text, depth, scope, self.model)) for m in self.cfg.methods]
        for m, job in jobs:
            hits = job.result()
            self.lists.append((m, weight, hits))
            entry["results"][m] = [{"id": h["id"], "rank": i, "score": round(h["score"], 4), **({"paths": h["paths"]} if h.get("paths") else {})} for i, h in enumerate(hits, 1)]
            for h in hits:
                self.chunks.setdefault(h["id"], h)

    def _rank(self, question, reason, pool=None):
        """Fuse all lists so far, rerank against `question`, and keep the best score a passage ever got."""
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
        """Answer the inner question first, then ask the outer one with that answer filled in."""
        q, firsts, seen = self.q, [], set()
        for _ in range(3):
            step = qy.nested(q)
            if not step or q in seen:
                break
            seen.add(q)
            inner, template = step
            with span("hop", "retrieval", number=len(self.hops) + 1) as s:
                self._search(inner, "sub-question", 0.8, self.cfg.depth, scope)
                ranked = self._rank(inner, "first hop", 10)
                found = gen.read_spans(inner, ranked[:4], 4)
                good = bool(found) and found[0]["margin"] > 0
                how = "stated"
                # a hesitant reading ('Warehouse Collision' as the customer) is tested against the names in the passage
                if (not good or found[0]["margin"] < 8) and (guess := self._infer_link(inner, template, ranked[:3], scope)):
                    found, good, how = [guess], True, "inferred"
                s.set(resolved=good, how=how if good else None)
                self.hops.append({"question": inner, "answer": found[0]["answer"] if good else None, "margin": round(found[0]["margin"], 2) if found else None,
                                  "chunk": ranked[found[0]["source"] - 1]["id"] if good else None, "how": how if good else None, "sentence": found[0]["sentence"] if good else None, "next": template.format(found[0]["answer"]) if good else None})
                if not good:
                    return None, firsts
                src = ranked[found[0]["source"] - 1]
                firsts.append({"hit": src, "span": found[0]})
                q = template.format(found[0]["answer"])
                self._search(q, "second hop", 1.0, self.cfg.depth, scope)
        return (q if firsts else None), firsts

    def _infer_link(self, inner, template, passages, scope):
        """The link may be there without being stated ('at the warehouse of Nordlys'). Try the names in the passage that holds
        the question's own names, and accept one only if the outer question then has a clear answer."""
        key = {k.lower() for k in qy.codes(inner)} or {n.lower() for n in qy._names(inner)}
        best = None
        for i, h in enumerate(passages, 1):
            text = f"{h['heading']}\n{h['text']}"
            if not key or not all(k in text.lower() for k in key):
                continue
            names = {k: v for x in sentences(h["text"]) for k, v in entities_in(x).items() if not any(k in y or y in k for y in key) and not v.isdigit()}
            for name in list(names.values())[:5]:
                q = template.format(name)
                hits = [x for x in rt.search("bm25", q, 4, scope, self.model) if name.lower() in f"{x['heading']} {x['text']}".lower()]
                spans = gen.read_spans(q, hits, 3) if hits else []
                if spans and spans[0]["margin"] > 5 and (best is None or spans[0]["margin"] > best["link_margin"]):
                    sent = next((x for x in sentences(h["text"]) if name in x), h["text"])
                    best = {"answer": name, "margin": 0.0, "link_margin": spans[0]["margin"], "source": i, "sentence": sent}
            if best:
                break
        return best

    def execute(self):
        cfg, t = self.cfg, current()
        scope = rt.Scope(cfg.filters, self.pid)
        with span("understand_query", "query") as s:
            parts = qy.decompose(self.q) if cfg.decompose else []
            entities = [e["name"] for e in rt.query_entities(self.q)]
            s.set(parts=len(parts), entities=len(entities), rewritten=self.q != self.original)
        self._search(self.q, "rewritten" if self.q != self.original else "original", 1.0, cfg.depth, scope)
        if cfg.tables_first:
            only = rt.Scope(cfg.filters, self.pid, tables_only=True)
            entry = {"text": self.q, "kind": "tables only", "weight": 1.0, "results": {}}
            self.queries.append(entry)
            for m in [m for m in cfg.methods if m in ("vector", "bm25")]:
                hits = rt.search(m, self.q, 8, only, self.model)
                self.lists.append((m, 1.0, hits))
                entry["results"][m] = [{"id": h["id"], "rank": i, "score": round(h["score"], 4)} for i, h in enumerate(hits, 1)]
                for h in hits:
                    self.chunks.setdefault(h["id"], h)
        for p in parts:
            self._search(p, "sub-question", 0.7, cfg.depth, scope)
        if cfg.llm_rewrite and self.st.provider:
            with span("rewrite_query", "query"):
                for p in gen.llm_rewrites(self.st, self.q):
                    self._search(p, "llm rewrite", 0.6, cfg.depth, scope)
        main = self._rank(self.q, "initial")
        final_q, firsts = self._hop(scope) if cfg.multi_hop else (None, [])
        if final_q:
            second = self._rank(final_q, "after resolving hops", 14)
            # the chain itself is the evidence, so its links come first, then both rankings in turn
            order = [second[0]] if second else []
            order += [f["hit"] for f in firsts]
            for pair in zip(second[1:] + [None] * len(main), main + [None] * len(second)):
                order += [h for h in pair if h]
            main = list({h["id"]: h for h in order}.values())
        elif parts:
            # each part of a compound question gets its own best passage
            tops = []
            for p in parts:
                r = self._rank(p, "part")
                tops += r[:2]
            main = list({h["id"]: h for h in main[:1] + tops + main}.values())
        self.answer_q = final_q or self.q
        self._context(main)
        self.parts = parts
        self._read()
        suff = ver.sufficiency(self.q, self.ctx, self.spans[0]["margin"] if self.spans else -99)
        if cfg.adaptive and not suff["sufficient"] and not final_q:
            with span("adaptive_round", "retrieval") as s:
                terms = qy.expansion_terms(self.q, [h["text"] for h in main[:5]])
                extra = f"{self.q} {' '.join(terms)}" if terms else self.q
                n = len(self.ctx)
                old = {h["id"] for h in self.ctx}
                self._search(extra, "expanded", 0.5, min(cfg.depth * 2, 200), scope)
                again = self._rank(self.q, "evidence was insufficient")
                before = (self.ctx, self.spans, self.dropped, self.pool)
                self._context(again)
                self._read()
                after = ver.sufficiency(self.q, self.ctx, self.spans[0]["margin"] if self.spans else -99)
                helped = (after["sufficient"], after["reader_margin"]) > (suff["sufficient"], suff["reader_margin"])
                if helped:
                    suff = after
                else:
                    self.ctx, self.spans, self.dropped, self.pool = before
                s.set(terms=len(terms), kept=helped, new_passages=len({h["id"] for h in self.ctx} - old) if n else 0)
        self.sufficiency = suff
        if t is not None:
            t.detail |= {"original": self.original, "rewritten": self.q, "entities": entities, "parts": parts, "hops": self.hops, "queries": self.queries, "rounds": self.rounds,
                         "dropped": self.dropped, "sufficiency": suff, "profile": self.pid, "config": cfg.model_dump(mode="json"), "chunking": self.st.chunking.model_dump(mode="json"),
                         "context": [_brief(h, text=h["text"], matched=h.get("matched_id")) for h in self.ctx],
                         "chunks": {i: _brief(h) for i, h in self.chunks.items()}}
        return self

    def _context(self, ranked):
        cfg = self.cfg
        with span("build_context", "context") as s:
            big = rt.expand_to_parents(ranked) if self.st.chunking.strategy in ("auto", "parent_child", "hierarchical") else ranked
            uniq, self.dropped = rr.deduplicate(big, cfg.dedup)
            uniq = rr.diversify(uniq, cfg.mmr, cfg.top_k, self.model)
            out, used = [], 0
            for h in uniq:
                if len(out) >= cfg.top_k:
                    break
                if out and used + h["tokens"] > cfg.context_tokens:
                    self.dropped.append({"id": h["id"], "title": h["title"], "reason": "over the context token budget"})
                    continue
                out.append(h)
                used += h["tokens"]
            self.ctx, self.pool = out, uniq
            s.set(passages=len(out), tokens=used, duplicates=sum("duplicate_of" in d for d in self.dropped))

    def _read(self):
        self.spans = gen.read_spans(self.answer_q, self.ctx, self.cfg.top_k)
        t, a = current(), self.spans[0] if self.spans else None
        if t is not None and t.emit and a and a["margin"] > 0 and not qy.is_open(self.q) and not qy.is_rule(self.q):
            h = self.ctx[a["source"] - 1]
            # with a model, the sentence itself: it stands on its own while the written answer is prepared
            t.emit("draft", {"text": gen.quote_in(a["sentence"], h["text"]) or a["answer"] if self.st.provider else a["answer"], "title": h["title"], "quote": bool(self.st.provider)})


def tables_for(hits):
    ids = [h["id"] for h in hits]
    rows = run("""MATCH (c:Chunk)-[:FROM_TABLE]->(t:Table)<-[:HAS_TABLE]-(d:Document) WHERE c.id IN $ids
                  RETURN DISTINCT c.id AS chunk, t.id AS id, t.title AS title, t.page AS page, t.data AS data, t.pos AS pos, d.id AS doc, d.title AS document""", ids=ids)
    best = {}
    for r in rows:
        o = ids.index(r["chunk"])
        if r["id"] not in best or o < best[r["id"]]["order"]:
            best[r["id"]] = {**r, "order": o}
    return sorted(best.values(), key=lambda r: r["order"])


def calibration():
    r = run("MATCH (c:Settings {id:'calibration'}) RETURN c.json AS j")
    return json.loads(r[0]["j"]) if r else DEFAULT_CAL


def confidence(features, cal=None):
    cal = cal or calibration()
    return round(_sig(cal["bias"] + sum(w * x for w, x in zip(cal["w"], features))), 3)


def _features(r, claims, table):
    top = max((h.get("rerank", -11) for h in r.ctx), default=-11)
    margin = r.spans[0]["margin"] if r.spans else -20
    share = sum(c["status"] == "verified" for c in claims) / len(claims) if claims else 0.0
    return [round(_sig(top / 3), 4), round(_sig(margin / 4), 4), r.sufficiency["coverage"], round(share, 4), float(bool(table))]


def _table_claims(r):
    """Try to compute the answer from cells. Each claim is checked by running the calculation again."""
    with span("table_reasoning", "generation") as s:
        tabs = tables_for(r.ctx + [h for h in r.pool[:12] if h["kind"].startswith("table")])
        res = tableqa.answer_from_tables(r.answer_q, tabs)
        s.set(tables=len(tabs), matched=bool(res), operation=res["op"] if res else None)
        if not res:
            return None, []
        t = next(x for x in tabs if x["id"] == res["table"])
        ok = tableqa.recompute(res, r.answer_q, json.loads(t["data"]))
        src = next((i for i, h in enumerate(r.ctx, 1) if h["id"] == t["chunk"]), None)
        if src is None:
            r.ctx.append(r.chunks.get(t["chunk"]) or next(h for h in r.pool if h["id"] == t["chunk"]))
            src = len(r.ctx)
        h = r.ctx[src - 1]
        claim = {"text": res["sentence"], "source": src, "quote": "", "chunk": h["id"], "doc": res["doc"], "status": "verified" if ok else "unsupported", "method": "calculation",
                 "checks": {"source_exists": True, "cells_match": ok, "recalculated": ok}, "cells": res["cells"][:50], "table": res["table"], "operation": res["op"],
                 "entailment": 1.0 if ok else 0.0, "contradiction": 0.0, "reason": "" if ok else "recalculating gave a different result"}
        return res, [claim]


def _quoted(r, rejected):
    """(short answer, claims) as source sentences, found by the reader without a language model."""
    cfg, q, claims, short = r.cfg, r.answer_q, [], ""
    pieces = []
    if (qy.is_open(q) or qy.is_rule(q)) and facts.understand(q)["form"] is None and r.sufficiency["coverage"] >= 0.3:
        claims = gen.explain(q, r.ctx)
    for part in [] if claims or qy.is_open(q) else r.parts or [q]:
        sp = gen.read_spans(part, r.ctx, cfg.top_k) if r.parts else r.spans
        a, cl = gen.extractive(part, r.ctx, sp)
        if a:
            pieces.append(a)
            claims += [c for c in cl if c["quote"] not in {x["quote"] for x in claims}]
    short = "; ".join(dict.fromkeys(pieces))
    if r.parts and len(pieces) < len(r.parts) and pieces:
        rejected.append({"text": "Part of the question could not be answered.", "status": "unsupported", "reason": "no evidence for that part", "checks": {}, "source": 0, "quote": "", "entailment": 0, "contradiction": 0})
    for hop in reversed(r.hops) if short else []:  # show the link of the chain as evidence too
        src = next((i for i, h in enumerate(r.ctx, 1) if h["id"] == hop["chunk"]), None)
        s = gen.quote_in(hop["sentence"] or "", r.ctx[src - 1]["text"]) if src else None
        if s and s not in {c["quote"] for c in claims}:
            claims.insert(0, {"text": s, "source": src, "quote": s, "span": hop["answer"]})
    return short, claims


def _from_facts(r, asked, provider):
    """(short answer, claims, comparison, question) from values stated in the text, without any language model."""
    with span("read_facts", "generation", form=asked["form"], property=asked["prop"]) as s:
        scope = rt.Scope(r.cfg.filters, r.pid)
        several = asked["form"] in ("compare", "total", "basket")
        words = asked["things"] or [w.rstrip("s") for w in (asked.get("nounword"), *(i.split()[-1] for _, i in asked.get("pairs", [])), (asked["prop"] or "").removeprefix("#").split(" ")[-1]) if w]
        ids = {h["id"] for h in r.ctx}
        found = r.ctx + [h for h in rt.mentioning(words, scope) if h["id"] not in ids] if words and (asked["things"] or several) else list(r.ctx)
        res, used, short = None, [], ""
        if several:
            # a passage that starts with 'It' needs the one before it, and an item without the value has to be seen too
            docs = {h["doc"] for h in found}
            if len(docs) <= 3:
                seen = {h["id"] for h in found}
                found += [h for h in rt.neighbours(docs, scope) if h["id"] not in seen]
            found.sort(key=lambda h: (h["doc"], h["start"]))
            res = facts.solve(asked, found)
            if asked["form"] == "compare" and "missing" in res and provider == "model" and (again := gen.parse_comparison(r.st, r.q)):
                asked = {**asked, **again}
                res = facts.solve(asked, found)
            used, short = res.get("facts", []), res.get("answer", "")
        elif asked["prop"] and asked["things"]:
            used = facts.lookup(asked, found)
            if used and asked["unit"]:
                used = [f for f in used if facts.convert(f, asked["unit"])]
            if used:
                f = used[0]
                short = f"{facts.convert(f, asked['unit'])} ({f['shown']})" if asked["unit"] and not re.search(rf"\b{re.escape(asked['unit'])}", f["shown"], re.I) else f["shown"]
                used = list({g["base"] if g["kind"] != "colour" else g["shown"].lower(): g for g in reversed(used)}.values())[::-1]
        claims, seen = [], set()
        for f in used[:8]:
            h = f["h"]
            n = next((i for i, x in enumerate(r.ctx, 1) if x["id"] == h["id"]), None)
            if n is None:
                r.ctx.append(h)
                r.chunks.setdefault(h["id"], h)
                n = len(r.ctx)
            if (n, f["sentence"]) not in seen:
                seen.add((n, f["sentence"]))
                claims.append({"text": f["sentence"], "source": n, "quote": f["sentence"], "span": f["shown"]})
        s.set(facts=len(used), passages=len(found))
    if asked["form"] == "value" and len(claims) > 1:  # other sources give another value: that is a conflict, not a second answer
        r.other_values, claims = claims[1:], claims[:1]
    return short, claims, res, asked


def answer_question(r: Retrieval, provider):
    """-> the answer payload. Only verified claims are ever shown as the answer."""
    st, q = r.st, r.answer_q
    table, claims, short, rejected, method, error = None, [], "", [], provider, None
    missing, versus, looked = r.sufficiency["missing_identifiers"], None, []
    if r.ctx and not missing:
        table, claims = _table_claims(r)
        asked = facts.understand(r.q)
        if asked["form"] not in ("compare", "total", "basket"):
            asked = facts.understand(q)
        if not table and asked["form"]:
            short, claims, versus, asked = _from_facts(r, asked, provider)
            looked = claims  # found without a model; stands in if the model's own statements fail
        if table:
            short, method = table["answer"], "table"
        elif versus:
            method = "comparison"
        elif claims and provider == "extractive":
            pass  # the value was read from a clause that states exactly this property
        elif provider == "extractive":
            short, claims = _quoted(r, rejected)
        else:
            claims = gen.llm_answer(st, r.q, r.ctx)
        if not table and claims:
            claims = ver.verify(claims, r.ctx, r.q, st.verify_entailment)
        if provider == "model" and method == "model":
            # a true statement that answers something else is not an answer
            for c in claims:
                if c["status"] == "verified" and not facts.backed(asked, c, r.ctx[c["source"] - 1]):
                    c["status"], c["reason"] = "unsupported", "it does not state what was asked"
            if looked and not any(c["status"] == "verified" for c in claims):
                claims += [{**c, "method": "quote"} for c in ver.verify(looked, r.ctx, r.q, st.verify_entailment)]
        sure = None if versus else r.spans[0] if r.spans and r.spans[0]["margin"] > 4 and not qy.is_open(q) and not qy.is_rule(q) else None
        told = " ".join(c["text"] for c in claims if c["status"] == "verified").lower()
        if provider == "model" and not table and sure and (not told or any(c["status"] != "verified" for c in claims)) and sure["answer"].lower() not in told:
            # the model's statement failed its check, but the sentence that answers the question is known: quote it instead
            extra = [c for c in ver.verify(_quoted(r, [])[1], r.ctx, r.q, st.verify_entailment) if c["status"] == "verified" and c["text"] not in told]
            claims += [{**c, "method": "quote"} for c in extra if sure["answer"].lower() in c["text"].lower()]
    rejected += [c for c in claims if c["status"] != "verified"]
    good = [c for c in claims if c["status"] == "verified"]
    conflicts = [{"claim": table["sentence"], "claim_source": table["document"], "other": table["rival"]["sentence"], "title": table["rival"]["document"], "heading": table["rival"]["title"], "page": None,
                  "chunk": None, "doc": None, "score": 1.0, "similarity": 1.0}] if table and table.get("rival") else []
    if good and not table:
        conflicts = ver.find_conflicts(good, r.pool, r.q, r.model)
        for c in getattr(r, "other_values", []):
            h = r.ctx[c["source"] - 1]
            if c["text"] not in {x["other"] for x in conflicts}:
                conflicts.append({"claim": good[0]["text"], "claim_source": r.ctx[good[0]["source"] - 1]["title"], "other": c["text"], "title": h["title"], "heading": h["heading"], "page": h["page"], "chunk": h["id"], "doc": h["doc"], "score": 1.0, "similarity": 1.0})
    feats = _features(r, claims, table)
    conf = confidence(feats)
    if conflicts:
        conf = round(min(conf, 0.5), 3)
    if missing:
        reason = f"Nothing in the documents mentions {', '.join(missing)}."
    elif not r.ctx:
        reason = "No passage matched the question."
    elif versus and "missing" in versus:
        reason = versus["missing"]
    elif not claims:
        reason = "No passage states an answer."
    elif not good:
        reason = f"The drafted answer was withheld because {rejected[0]['reason']}."
    elif not table and not versus and not looked and r.sufficiency["coverage"] < 0.5 and r.sufficiency["reader_margin"] <= ver.WEAK_COVER_MARGIN:
        reason = f"The passages do not mention most of the question ({', '.join(r.sufficiency['missing_terms'][:4])})."
    elif conf < st.min_confidence and not conflicts:
        reason = f"Confidence ({conf:.0%}) is below the minimum ({st.min_confidence:.0%})."
    else:
        reason = ""
    ok = not reason
    notes = []
    if table and "stated_total" in table:
        notes.append(f"The table states a total of {tableqa.fmt(table['stated_total'])}, which differs from the sum of its rows.")
    draft = short or " ".join(c["text"] for c in claims)
    return {"answerable": ok, "draft": draft, "answer": (short or " ".join(c["text"] for c in good)) if ok else NO_EVIDENCE, "reason": reason, "claims": good if ok else [], "rejected": rejected + ([] if ok else good),
            "conflicts": conflicts if ok else [], "confidence": conf, "features": feats, "provider": provider, "method": method, "notes": notes,
            "citation_precision": round(len(good) / len(claims), 3) if claims else None, "error": error}


def source_view(h, i=0):
    return {k: h.get(k) for k in ("id", "doc", "title", "heading", "page", "page_end", "kind", "text", "tokens", "start", "end", "paths", "also_in", "matched_text")} | {
        "n": i, "ranks": h.get("ranks", {}), "rerank": round(h["rerank"], 2) if "rerank" in h else None}


def check_index(st):
    pid = ensure_profile(st.chunking)
    return len(missing_documents(pid))


def ask(question, cfg=None, provider=None, previous=None, save=True, st=None, only_search=False, orchestrate=None, emit=None):
    """Yields ('retrieval', ...), then ('answer', ...). provider: 'extractive' forces quoting; otherwise the configured model is used."""
    from . import orchestrator as orc
    st = st or get_settings()
    cfg = cfg or st.retrieval
    provider = "extractive" if provider == "extractive" or not st.provider else "model"
    with trace("question" if save else "evaluation_question", question) as t:
        t.emit = emit
        if only_search or not (st.orchestrate if orchestrate is None else orchestrate):
            r = Retrieval(question, st, cfg, previous).execute()
            yield "retrieval", _found(t, r)
            if only_search:
                return
            res = answer_question(r, provider)
            t.detail["attempts"] = []
        else:
            run_ = orc.Orchestrator(question, st, cfg, provider, previous)
            for stage in run_.steps():
                yield "progress", stage
            r, res = run_.best
            yield "retrieval", _found(t, r)
        finish(t, r, res)
        yield "answer", {**res, "trace_id": t.id, "hits": [source_view(h, i) for i, h in enumerate(r.ctx, 1)]}
        if save:  # bookkeeping happens after the answer is on screen
            with span("save_provenance", "graph"):
                _save(t.id, r, res)


def _found(t, r):
    return {"trace_id": t.id, "question": r.q, "rewritten": r.q != r.original, "entities": t.detail["entities"], "hops": r.hops, "sufficiency": r.sufficiency,
            "hits": [source_view(h, i) for i, h in enumerate(r.ctx, 1)]}


def finish(t, r, res):
    """Put the chosen attempt into the trace and write the account of what was done."""
    from .account import account
    t.detail["answer"] = {k: res[k] for k in ("answerable", "answer", "reason", "claims", "rejected", "conflicts", "confidence", "features", "method", "provider", "notes")}
    # the table step may have pulled one more passage into the evidence
    t.detail["context"] = [_brief(h, text=h["text"], matched=h.get("matched_id")) for h in r.ctx]
    with span("write_account", "pipeline"):
        res["account"] = t.detail["account"] = account(t, r, res)


def _save(tid, r, res):
    """(Question)-[:HAS_RUN]->(RetrievalRun)-[:RETRIEVED]->(Chunk), (RetrievalRun)-[:PRODUCED]->(Claim)-[:CITES {span}]->(Chunk)"""
    run("""MERGE (q:Question {id:$qid}) ON CREATE SET q.text=$text, q.created=datetime()
           CREATE (x:RetrievalRun {id:$tid, trace:$tid, at:datetime(), profile:$pid, provider:$prov, answer:$ans, answerable:$ok, confidence:$conf}) CREATE (q)-[:HAS_RUN]->(x)
           WITH x UNWIND $h AS h MATCH (c:Chunk {id:h.id}) CREATE (x)-[:RETRIEVED {rank:h.rank, rerank:h.rerank}]->(c)""",
        qid=uuid.uuid5(uuid.NAMESPACE_OID, r.original.lower().strip()).hex, text=r.original, tid=tid, pid=r.pid, prov=res["provider"], ans=res["answer"], ok=res["answerable"], conf=res["confidence"],
        h=[{"id": h["id"], "rank": i, "rerank": h.get("rerank")} for i, h in enumerate(r.ctx, 1)])
    run("""MATCH (x:RetrievalRun {id:$tid}) UNWIND $c AS c CREATE (k:Claim {id:c.id, text:c.text, status:c.status, reason:c.reason, entailment:c.entailment}) CREATE (x)-[:PRODUCED]->(k)
           WITH k, c MATCH (ch:Chunk {id:c.chunk}) CREATE (k)-[:CITES {quote:c.quote, doc_start:c.doc_start, doc_end:c.doc_end}]->(ch)""", tid=tid,
        c=[{"id": uuid.uuid4().hex, **{k: c.get(k) for k in ("text", "status", "reason", "entailment", "chunk", "quote", "doc_start", "doc_end")}} for c in res["claims"] + res["rejected"]])


def ask_all(*a, **k):
    out = {}
    for name, data in ask(*a, **k):
        out[name] = data
    log("question_done", "pipeline", answerable=out.get("answer", {}).get("answerable"), confidence=out.get("answer", {}).get("confidence"))
    return out
