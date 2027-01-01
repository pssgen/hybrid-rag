"""Checks every claim against its source, independently of whatever wrote it."""
import re
from difflib import SequenceMatcher

from .entities import entities_in, sentence_spans
from .models import cosine_matrix, embed, nli
from .observability import span
from .query import codes, content_terms

WORDS = dict(zip("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split(), map(str, range(1, 21))))
CONTRADICTS = 0.85
WEAK_COVER_MARGIN = 6.0


def numbers(s):
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", s.lower())
    out = {n.rstrip(".").removesuffix(".0") for n in re.findall(r"\d+(?:\.\d+)?", s)}
    return out | {WORDS[w] for w in re.findall(r"[a-z]+", s) if w in WORDS}


def _units(s):
    """Numbers that carry a unit that matters: 12% is not 12."""
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", s.lower())
    return {(n, "%" if u in ("%", "percent", "per cent") else u) for n, u in re.findall(r"(\d+(?:\.\d+)?)\s*(%|percent|per cent|million|billion|thousand)", s)}


def locate(quote, text):
    """Exact (start, end) of a quote in the text. Ignores spacing, case and punctuation; tolerates tiny copy slips
    but never a changed number."""
    words = re.findall(r"\w+", quote)
    if not words:
        return None
    if (i := text.find(quote)) >= 0:
        return i, i + len(quote)
    if m := re.search(r"\W+".join(map(re.escape, words)), text, re.I):
        return m.span()
    if not numbers(quote) <= numbers(text):
        return None
    m = SequenceMatcher(None, text.lower(), quote.lower(), autojunk=False)
    blocks = [b for b in m.get_matching_blocks() if b.size > 3]
    if not blocks or sum(b.size for b in blocks) / len(quote) < 0.92:
        return None
    a, b = blocks[0].a, blocks[-1].a + blocks[-1].size
    return (a, b) if b - a <= len(quote) * 1.15 else None


def windows(h, claim="", span_=None):
    """Short premises for the entailment model: a sentence, or two, introduced by the section they stand in.
    Table rows are written out as 'header: value' so that a number keeps its meaning."""
    subject = h["heading"].split(" > ")[-1] if h["heading"] else h["title"]
    if h["kind"].startswith("table"):
        lines = h["text"].split("\n")
        rows = [ln for ln in lines if ln.startswith("|") and not set(ln) <= set("|- ")]
        if len(rows) > 1:
            cells = lambda ln: [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", ln)[1:-1]]
            head = cells(rows[0])
            title = lines[0].removeprefix("Table: ") if not lines[0].startswith("|") else subject
            body = sorted(rows[1:], key=lambda r: -len(set(re.findall(r"\w+", r.lower())) & set(re.findall(r"\w+", claim.lower()))))
            return [f"{title}. " + "; ".join(f"{a}: {b}" for a, b in zip(head, cells(r)) if b) + "." for r in body[:3]]
    sents = sentence_spans(h["text"])
    if span_:
        hit = [i for i, (a, b) in enumerate(sents) if a < span_[1] and b > span_[0]] or [0]
        a, b = hit[0], hit[-1]
        ranges = [(a, b), (max(a - 1, 0), b), (a, min(b + 1, len(sents) - 1))]
    else:
        ranges = [(i, min(i + 1, len(sents) - 1)) for i in range(len(sents))]
    out = [f"{subject}: {h['text'][sents[a][0]:sents[b][1]]}" for a, b in dict.fromkeys(ranges)] if sents else []
    return [w[:1200] for w in out]


def verify(claims, ctx, question, threshold):
    """verified: quote, numbers and meaning all check out. contradicted: the source says otherwise. unsupported: anything else."""
    with span("verify_claims", "verification", claims=len(claims)) as s:
        out, pairs, owner = [], [], []
        for i, c in enumerate(claims):
            item = {**c, "checks": {}, "status": "unsupported", "entailment": 0.0, "contradiction": 0.0, "reason": ""}
            out.append(item)
            if not 1 <= c["source"] <= len(ctx):
                item["checks"]["source_exists"] = False
                item["reason"] = "cites a source that does not exist"
                continue
            h = ctx[c["source"] - 1]
            at = locate(c["quote"], h["text"])
            full = f"{h['title']} {h['heading']} {h['text']}"
            item["checks"] = {"source_exists": True, "quote_in_source": at is not None,
                              "numbers_match": numbers(c["text"]) <= numbers(full) | (numbers(question) if codes(question) else set()) and _units(c["text"]) <= _units(full)}
            item["chunk"], item["doc"] = h["id"], h["doc"]
            if at:
                item["quote_start"], item["quote_end"] = at
                if at[0] >= (h["prefix_len"] or 0):  # position in the whole document
                    item["doc_start"], item["doc_end"] = (h["start"] + x - (h["prefix_len"] or 0) for x in at)
                if _plain(c["text"]) == _plain(c["quote"]):  # copied from the source, so it supports itself
                    item["entailment"] = 1.0
                    continue
                for w in windows(h, c["text"], at):
                    pairs.append((w, c["text"]))
                    owner.append(i)
        for i, (p, r) in zip(owner, zip(pairs, nli(pairs))):
            it = out[i]
            if r["entailment"] >= it["entailment"]:
                it["entailment"], it["premise"] = round(r["entailment"], 3), p
            it["contradiction"] = max(it["contradiction"], round(r["contradiction"], 3))
        for it in out:
            if it["reason"]:
                continue
            ck = it["checks"]
            verbatim = ck["quote_in_source"] and _plain(it["text"]) == _plain(it["quote"])
            ck["entailed"] = it["entailment"] >= threshold or verbatim  # a sentence copied from the source supports itself
            if it["contradiction"] >= CONTRADICTS and not ck["entailed"]:
                it["status"], it["reason"] = "contradicted", "the source says something different"
            elif not ck["quote_in_source"]:
                it["reason"] = "the quote is not in the source"
            elif not ck["numbers_match"]:
                it["reason"] = "a number does not match the source"
            elif not ck["entailed"]:
                it["reason"] = "the quote does not prove the claim"
            else:
                it["status"] = "verified"
        s.set(verified=sum(c["status"] == "verified" for c in out), rejected=sum(c["status"] != "verified" for c in out))
        return out


def _plain(s):
    return " ".join(re.findall(r"\w+", s.lower()))


def find_conflicts(claims, pool, question, model):
    """Other passages that contradict a verified claim about the same subject. Cheap text rules come first, so the models
    only see sentences that could really be about the same thing."""
    good = [c for c in claims if c["status"] == "verified" and c.get("chunk")]
    with span("find_conflicts", "verification", claims=len(good)) as s:
        heads, suspects = {h["id"]: h for h in pool}, []
        label = lambda h: h["heading"].split(" > ")[-1] if h["heading"] else h["title"]
        asked = {x.lower() for x in codes(question)}
        for c in good:
            own = f"{label(heads[c['chunk']])}: {c['quote']}" if c["chunk"] in heads else c["text"]
            subj, names = _subjects(own) | asked, set(entities_in(c["quote"]))
            for h in pool[:12]:
                if h["kind"].startswith("table") or h["kind"] == "code":
                    continue
                for a, b in sentence_spans(h["text"]):
                    other = h["text"][a:b]
                    if b - a <= 15 or _plain(other) == _plain(c["quote"]) or (h["doc"] == c["doc"] and other in (c["quote"], c["text"])) or not _comparable(c["quote"], other):
                        continue
                    p = f"{label(h)}: {other}"
                    # the entailment model calls any two different facts contradictory, so both must be about the same named thing
                    if not subj & (_subjects(p) | _subjects(h["title"])):
                        continue
                    # a shared first word ('Hardware is covered...') is weaker than a shared name: then the sentences may
                    # differ only in the disputed value, and sections about different versions rule it out
                    named = names & set(entities_in(other)) or (_subjects(c["quote"]) & _subjects(other) if numbers(_label(own)) == numbers(_label(p)) and _same_words(c["quote"], other) else set())
                    if not named and not (_same_section(own, p) and _same_words(c["quote"], other)):
                        continue
                    # section names help only when the sentences do not share a named subject themselves
                    x, y = (c["quote"], other) if named else (own, p)
                    suspects.append((c, h, a, b, own, p, x, y))
        s.set(suspects=len(suspects))
        if not suspects:
            return []
        suspects = suspects[:20]
        sim = [float(cosine_matrix([u], [v])[0][0]) for u, v in zip(*(lambda e: (e[::2], e[1::2]))(embed([t for x in suspects for t in (x[4], x[5])], model)))]
        near = [(k, *x) for k, x in zip(sim, suspects) if k >= 0.72]
        first = nli([(y, x) for *_, x, y in near])
        hot = [(r["contradiction"], x) for r, x in zip(first, near) if r["contradiction"] >= 0.5]
        out = []
        for (one, (sm, c, h, a, b, *_)), back in zip(hot, nli([(x, y) for _, (*_, x, y) in hot])):
            lo, hi = sorted((one, back["contradiction"]))
            if hi >= CONTRADICTS and lo >= 0.5:
                out.append({"claim": c["text"], "claim_source": heads[c["chunk"]]["title"] if c["chunk"] in heads else "", "other": h["text"][a:b], "title": h["title"], "heading": h["heading"],
                            "page": h["page"], "chunk": h["id"], "doc": h["doc"], "score": round(hi, 3), "similarity": round(sm, 3)})
        s.set(conflicts=len(out))
        return list({o["other"]: o for o in out}.values())[:3]


def _subjects(t):
    return set(entities_in("x " + t)) | {x.lower() for x in codes(t)}


def _label(t):
    return t.split(": ", 1)[0].lower()


def _same_section(a, b):
    """'Version 7.2: Released on ...' and 'Version 7.1: Released on ...' are about different things."""
    x, y = _label(a), _label(b)
    return bool(content_terms(x) & content_terms(y)) and numbers(x) == numbers(y)


def _same_words(a, b):
    return len({t for t in content_terms(a) ^ content_terms(b) if not any(ch.isdigit() for ch in t) and t not in WORDS}) <= 2


def _comparable(a, b):
    """Same kind of statement: shared wording around the part that differs."""
    x, y = content_terms(a), content_terms(b)
    return len(x & y) / max(min(len(x), len(y)), 1) >= 0.4


def _words(question, stems):
    """The question's own words for a set of stems, in the order asked."""
    return list(dict.fromkeys(w for w in re.findall(r"\w+(?:[-.]\w+)*", question) if content_terms(w) & stems))


def sufficiency(question, ctx, best_margin, table_hit=False):
    """Is there enough evidence? Identifiers in the question must occur in it, and its words should be covered."""
    text = " ".join(f"{h['title']} {h['heading']} {h['text']}" for h in ctx)
    have, want = content_terms(text), content_terms(question)
    missing = sorted(c for c in codes(question) if c.lower() not in text.lower() and not c.isdigit())
    cover = len(want & have) / max(len(want), 1)
    top = max((h.get("rerank", -11.0) for h in ctx), default=-11.0)
    # an answer span is not enough when most of the question's words appear nowhere in the evidence
    reads = best_margin > (0 if cover >= 0.5 else WEAK_COVER_MARGIN)
    ok = bool(ctx) and not missing and (table_hit or reads or (top > 0 and cover >= 0.5))
    return {"sufficient": ok, "coverage": round(cover, 3), "missing_identifiers": missing, "missing_terms": _words(question, want - have)[:8], "top_rerank": round(top, 2), "reader_margin": round(best_margin, 2)}
