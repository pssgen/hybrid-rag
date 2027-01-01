"""Candidate generation in Neo4j (vector, BM25, literal and graph search) and fusion."""
import re

from .db import run
from .entities import STOP
from .indexing import scope_token
from .models import embed_query
from .observability import span

FIELDS = """c.id AS id, c.doc AS doc, c.title AS title, c.heading AS heading, c.text AS text, c.page AS page, c.page_end AS page_end, c.kind AS kind,
            c.tokens AS tokens, c.start AS start, c.end AS end, c.prefix_len AS prefix_len, c.level AS level, score"""
EXACT_SCAN = 8000


class Scope:
    """Resolved metadata filters. Applied inside the search, not after it, so filtered searches keep full recall."""

    def __init__(self, f, pid, tables_only=False):
        self.pid, self.pages, self.tables_only = pid, (f.page_from, f.page_to), tables_only
        self.docs = self.lucene = None
        if f.documents or f.types or f.collection:
            self.docs = [r["id"] for r in run("""MATCH (d:Document {status:'ready'}) WHERE ($c IS NULL OR d.collection=$c) AND (size($d)=0 OR d.id IN $d) AND (size($t)=0 OR d.type IN $t)
                                                 RETURN d.id AS id""", c=f.collection, d=f.documents, t=f.types)]
            toks = [f.collection] if f.collection and not (f.documents or f.types) else self.docs
            self.lucene = " OR ".join("scope:" + scope_token(t) for t in toks[:900]) or "scope:none"

    def where(self, var="c"):
        w = [f"{var}.doc IN $docs"] if self.docs is not None else []
        if self.pages[0]:
            w.append(f"{var}.page_end >= $p0")
        if self.pages[1]:
            w.append(f"{var}.page <= $p1")
        if self.tables_only:
            w.append(f"{var}.kind STARTS WITH 'table'")
        return " AND ".join(w)

    @property
    def params(self):
        return {"docs": self.docs, "p0": self.pages[0], "p1": self.pages[1]}


def vector_search(q, k, scope, model):
    v = list(embed_query(q, model))
    w = scope.where()
    if w:
        n = run(f"MATCH (c:Chunk_{scope.pid}) WHERE {w} RETURN count(c) AS n", **scope.params)[0]["n"]
        if n <= EXACT_SCAN:
            return run(f"MATCH (c:Chunk_{scope.pid}) WHERE {w} WITH c, vector.similarity.cosine(c.embedding, $v) AS score ORDER BY score DESC, c.id LIMIT $k RETURN {FIELDS}", v=v, k=k, **scope.params)
    return run(f"CALL db.index.vector.queryNodes('vec_{scope.pid}', $n, $v) YIELD node AS c, score {'WHERE ' + w if w else ''} RETURN {FIELDS} ORDER BY score DESC, id LIMIT $k",
               v=v, n=k * 10 if w else k, k=k, **scope.params)


def _fulltext(index, lq, k, scope):
    if not lq:
        return []
    if scope.lucene:
        lq = f"+({scope.lucene}) +({lq})"
    w = scope.where()
    return run(f"CALL db.index.fulltext.queryNodes('{index}_{scope.pid}', $q, {{limit:$n}}) YIELD node AS c, score {'WHERE ' + w if w else ''} RETURN {FIELDS} ORDER BY score DESC, id LIMIT $k",
               q=lq, n=k * 5 if w else k, k=k, **scope.params)


def lucene_query(q):
    """Built only from word characters, so user input can never inject Lucene syntax."""
    terms = []
    for tok in re.findall(r"\w+(?:-\w+)*", q):
        if tok.lower() in STOP:
            continue
        terms.append(f'"{tok.replace("-", " ")}"^3' if "-" in tok else f'"{tok}"')
    return " OR ".join(terms[:60])


def literal_query(q):
    """Identifiers, quoted phrases and names exactly as written, plus one-typo tolerance for long names."""
    out = [f'"{" ".join(re.findall(r"\w+", p))}"^3' for p in re.findall(r'"([^"]{2,80})"', q) if re.findall(r"\w+", p)]
    for m in re.finditer(r"[\w]+(?:-[\w]+)*", q):
        t = m.group()
        if t.lower() in STOP:
            continue
        if any(c.isdigit() for c in t) or "-" in t or (t.isupper() and len(t) > 1):
            out.append(f'"{t.replace("-", " ")}"^3')
        elif t[0].isupper() and m.start():
            out.append(f'"{t}"^2')
            if len(t) > 5 and t.isalpha():
                out.append(f"{t.lower()}~1")
    return " OR ".join(dict.fromkeys(out))


def query_entities(q):
    toks = re.findall(r"[\w&'.-]+", q.lower())
    toks = [re.sub(r"'s$|[.]$", "", t) for t in toks]
    grams = {" ".join(toks[i:i + n]) for n in range(1, 6) for i in range(len(toks) - n + 1)}
    rows = run("MATCH (e:Entity) WHERE e.key IN $g RETURN e.key AS key, e.name AS name", g=[g for g in grams if g not in STOP and len(g) > 1])
    # keep the longest match: 'Team Falcon' makes 'Falcon' redundant
    return [r for r in rows if not any(r is not o and re.search(rf"\b{re.escape(r['key'])}\b", o["key"]) for o in rows)]


def graph_search(q, k, scope, ents=None):
    """Chunks that mention a question entity, plus chunks one RELATED hop away at a discount. Rare entities count for more."""
    ents = query_entities(q) if ents is None else ents
    if not ents:
        return []
    lab, w = f"Chunk_{scope.pid}", scope.where()
    w = f"WHERE {w}" if w else ""
    inscope = "AND any(d IN r.docs WHERE d IN $docs)" if scope.docs is not None else ""
    return run(f"""
        MATCH (x:{lab}) WITH toFloat(count(x)) AS n
        MATCH (q:Entity) WHERE q.key IN $keys
        WITH q, n, log(1 + n / (1 + COUNT {{(q)<-[:MENTIONS]-(:{lab})}})) / log(1 + n) AS qw
        CALL (q, n, qw) {{
            MATCH (q)<-[:MENTIONS]-(c:{lab}) {w} RETURN c, qw AS s, q.name AS path
          UNION ALL
            MATCH (q)-[r:RELATED]-(e:Entity) WHERE NOT e.key IN $keys {inscope}
            WITH q, n, qw, e, r.weight AS rw ORDER BY rw DESC, e.key LIMIT 30
            MATCH (e)<-[:MENTIONS]-(c:{lab}) {w}
            RETURN c, 0.5 * qw * log(1 + n / (1 + COUNT {{(e)<-[:MENTIONS]-(:{lab})}})) / log(1 + n) AS s, q.name + ' → ' + e.name AS path
        }}
        WITH c, path, max(s) AS s ORDER BY s DESC
        WITH c, sum(s) AS score, collect(path)[..3] AS paths ORDER BY score DESC, c.id LIMIT $k
        RETURN {FIELDS}, paths""", keys=[e["key"] for e in ents], k=k, **scope.params)


def mentioning(terms, scope, limit=300):
    """Every passage that contains one of the terms. Ranking could leave out the one value a comparison lacks."""
    w = scope.where()
    return run(f"""MATCH (c:Chunk_{scope.pid}) WHERE {w + " AND " if w else ""}any(t IN $terms WHERE toLower(c.text) CONTAINS t OR toLower(c.heading) CONTAINS t OR toLower(c.title) CONTAINS t)
                   WITH c, 0.0 AS score ORDER BY c.doc, c.pos LIMIT $k RETURN {FIELDS}""", terms=[t.lower() for t in terms], k=limit, **scope.params)


def neighbours(docs, scope, limit=200):
    """The passages of a few documents in reading order; empty for long documents, where that would mix up unrelated things."""
    rows = run(f"""MATCH (c:Chunk_{scope.pid}) WHERE c.doc IN $d WITH c, 0.0 AS score ORDER BY c.doc, c.pos LIMIT $k RETURN {FIELDS}""", d=list(docs), k=limit + 1)
    return rows if len(rows) <= limit else []


def search(method, q, k, scope, model):
    with span(f"search_{method}", "retrieval", depth=k) as s:
        hits = {"vector": lambda: vector_search(q, k, scope, model), "bm25": lambda: _fulltext("ft", lucene_query(q), k, scope),
                "exact": lambda: _fulltext("ex", literal_query(q), k, scope), "graph": lambda: graph_search(q, k, scope)}[method]()
        s.set(hits=len(hits))
        return hits


def fuse(lists, cfg):
    """lists: [(method, query_weight, hits)]. RRF needs no score calibration; weighted uses min-max normalised scores."""
    with span("fuse", "fusion", lists=len(lists), strategy=cfg.fusion) as sp:
        fused = {}
        for method, qw, hits in lists:
            w = cfg.weights.get(method, 1.0) * qw
            hi, lo = (hits[0]["score"], hits[-1]["score"]) if hits else (0, 0)
            for rank, h in enumerate(hits, 1):
                f = fused.setdefault(h["id"], {**h, "score": 0.0, "ranks": {}, "raw": {}, "contrib": {}})
                part = w / (cfg.rrf_k + rank) if cfg.fusion == "rrf" else w * ((h["score"] - lo) / (hi - lo) if hi > lo else 1.0)
                f["score"] += part
                f["contrib"][method] = f["contrib"].get(method, 0) + part
                if rank < f["ranks"].get(method, 10 ** 9):
                    f["ranks"][method], f["raw"][method] = rank, h["score"]
                if h.get("paths"):
                    f["paths"] = h["paths"]
        out = sorted(fused.values(), key=lambda h: (-h["score"], h["id"]))
        for i, h in enumerate(out, 1):
            h["fused_rank"] = i
        sp.set(candidates=len(out))
        return out


def expand_to_parents(hits):
    """Small-to-big: replace a child with its parent. In a hierarchy, only once two siblings agree."""
    ids = [h["id"] for h in hits]
    rows = run("""MATCH (c:Chunk)-[:CHILD_OF]->(p:Chunk) WHERE c.id IN $ids RETURN c.id AS child, p.indexed AS indexed, p.id AS id, p.text AS text, p.start AS start, p.end AS end,
                  p.prefix_len AS prefix_len, p.tokens AS tokens, p.page AS page, p.page_end AS page_end, p.kind AS kind""", ids=ids)
    par = {r["child"]: r for r in rows}
    votes = {}
    for h in hits:
        if h["id"] in par:
            votes[par[h["id"]]["id"]] = votes.get(par[h["id"]]["id"], 0) + 1
    out, used = [], set()
    for h in hits:
        p = par.get(h["id"])
        if p and (not p["indexed"] or votes[p["id"]] > 1):
            h = {**h, **{k: p[k] for k in ("text", "start", "end", "prefix_len", "tokens", "page", "page_end")}, "matched_id": h["id"], "matched_text": h["text"], "id": p["id"]}
        if h["id"] not in used:
            used.add(h["id"])
            out.append(h)
    return out
