"""Writes documents and chunk indexes to Neo4j.

A Profile is one chunking configuration plus embedding model. Its chunks carry a label of their own with their own vector
and full-text index, so strategies can be compared side by side without touching each other."""
import gzip
import hashlib
import json
import threading
import uuid

from neo4j.exceptions import ClientError

from .chunking import choose_strategy, chunk_document
from .db import run, write_tx
from .entities import document_entities, kind_of
from .extraction.model import Block, Extracted
from .models import embed
from .observability import log, span
from .settings import EMBED_MODELS, ChunkConfig, stable_json

BATCH = 200
_schema = threading.Lock()


def _create_index(stmt):
    """IF NOT EXISTS still fails when two connections create the same index at the same moment."""
    try:
        run(stmt)
    except ClientError as e:
        if "AlreadyExists" not in (e.code or ""):
            raise


def pack_doc(doc):
    blocks = [{k: v for k, v in b.__dict__.items() if k != "image"} | {"image": {k: v for k, v in b.image.items() if k != "png"} if b.image else None} for b in doc.blocks]
    return gzip.compress(json.dumps({"blocks": blocks, "pages": doc.pages, "meta": doc.meta, "warnings": doc.warnings, "text": doc.text}, ensure_ascii=False).encode())


def load_doc(doc_id):
    row = run("MATCH (d:Document {id:$id}) RETURN d.content AS c", id=doc_id)
    if not row or row[0]["c"] is None:
        return None
    j = json.loads(gzip.decompress(row[0]["c"]))
    return Extracted([Block(**b) for b in j["blocks"]], j["pages"], j["meta"], j["warnings"], j["text"])


def store_document(doc_id, title, filename, collection, sha, doc):
    """The document's own structure. Independent of any chunking profile."""
    pages = doc.pages or [{"number": 1, "method": "text"}]
    chars = {}
    for b in doc.blocks:
        chars[b.page or 1] = chars.get(b.page or 1, 0) + len(b.text)
    sections, tables, images, stack = [], [], [], {}
    for i, b in enumerate(doc.blocks):
        if b.kind == "heading":
            parent = next((stack[l] for l in range(b.level - 1, 0, -1) if l in stack), None)
            stack = {l: s for l, s in stack.items() if l < b.level} | {b.level: f"{doc_id}:s{i}"}
            sections.append({"id": f"{doc_id}:s{i}", "title": b.text[:300], "level": b.level, "pos": i, "page": b.page, "parent": parent, "path": " > ".join(b.section)[:600]})
        elif b.kind == "table":
            t = b.table
            tables.append({"id": f"{doc_id}:t{i}", "pos": i, "title": t["title"][:300], "page": b.page, "page_end": b.page_end, "rows": len(t["rows"]), "columns": len(t["headers"]),
                           "headers": t["headers"], "data": json.dumps(t, ensure_ascii=False), "section": " > ".join(b.section)[:600], "start": b.start, "end": b.end})
        elif b.kind == "image":
            im = b.image
            images.append({"id": f"{doc_id}:i{i}", "pos": i, "page": b.page, "caption": im.get("caption") or "", "ocr": im.get("ocr") or "", "description": im.get("description"),
                           "width": im.get("width"), "height": im.get("height"), "png": im.get("png"), "section": " > ".join(b.section)[:600]})
    units = [(b.text, b.section[-1] if b.section else "") for b in doc.blocks if b.kind not in ("heading", "code")]
    ents, known = document_entities(units)
    rel = {}
    for e in ents:
        # very dense units (tables of names, indexes) would connect everything to everything
        ks = sorted(e, key=lambda k: -known[k])[:8]
        for a in ks:
            for b in ks:
                if a < b:
                    rel[a, b] = rel.get((a, b), 0) + 1

    def tx(t):
        t.run("""MERGE (d:Document {id:$id}) SET d.title=$title, d.filename=$fn, d.collection=$col, d.type=$type, d.pages=$np, d.characters=$ch,
                 d.warnings=$warn, d.content=$content, d.status='ready', d.created=coalesce(d.created, datetime()), d.origin=$origin
                 WITH d OPTIONAL MATCH (f:File {sha:$sha}) FOREACH (_ IN CASE WHEN f IS NULL THEN [] ELSE [1] END | MERGE (d)-[:HAS_FILE]->(f))""",
              id=doc_id, title=title, fn=filename, col=collection, type=doc.meta.get("type", ""), np=len(pages), ch=len(doc.text), warn=doc.warnings,
              content=pack_doc(doc), sha=sha, origin=doc.meta.get("origin", "file")).consume()
        t.run("""MATCH (d:Document {id:$id}) UNWIND $r AS r MERGE (p:Page {id:$id+':p'+r.number}) SET p += r MERGE (d)-[:HAS_PAGE]->(p)""",
              id=doc_id, r=[{**p, "characters": chars.get(p["number"], 0)} for p in pages]).consume()
        t.run("""MATCH (d:Document {id:$id}) UNWIND $r AS r MERGE (s:Section {id:r.id}) SET s.title=r.title, s.level=r.level, s.pos=r.pos, s.page=r.page, s.path=r.path
                 MERGE (d)-[:HAS_SECTION]->(s) WITH s, r WHERE r.parent IS NOT NULL MATCH (p:Section {id:r.parent}) MERGE (p)-[:HAS_SUBSECTION]->(s)""", id=doc_id, r=sections).consume()
        for label, kind, rows in (("Table", "HAS_TABLE", tables), ("Image", "HAS_IMAGE", images)):
            t.run(f"""MATCH (d:Document {{id:$id}}) UNWIND $r AS r MERGE (n:{label} {{id:r.id}}) SET n += r MERGE (d)-[:{kind}]->(n)
                      WITH n, r MATCH (p:Page {{id:$id+':p'+coalesce(r.page, 1)}}) MERGE (n)-[:ON_PAGE]->(p)""", id=doc_id, r=rows).consume()
        names = {k: n for e in ents for k, n in e.items()}
        t.run("UNWIND $r AS r MERGE (e:Entity {key:r.key}) ON CREATE SET e.name=r.name, e.kind=r.kind", r=[{"key": k, "name": n, "kind": kind_of(n)} for k, n in names.items()]).consume()
        t.run("""UNWIND $r AS r MATCH (a:Entity {key:r.a}), (b:Entity {key:r.b}) MERGE (a)-[x:RELATED]->(b)
                 SET x.docs = [i IN coalesce(x.docs, []) WHERE i <> $id] + $id, x.weight = coalesce(x.weight, 0) + r.w""",
              id=doc_id, r=[{"a": a, "b": b, "w": w} for (a, b), w in rel.items()]).consume()
    with span("store_document", "graph", pages=len(pages), sections=len(sections), tables=len(tables), images=len(images), entities=len({k for e in ents for k in e}), relations=len(rel)):
        write_tx(tx)


def profile_id(cfg: ChunkConfig):
    return hashlib.sha256(stable_json(cfg).encode()).hexdigest()[:12]


def ensure_profile(cfg: ChunkConfig, name=None):
    pid = profile_id(cfg)
    with _schema:
        run("""MERGE (p:Profile {id:$id}) ON CREATE SET p.created=datetime(), p.name=$name SET p.config=$cfg, p.strategy=$st, p.embed_model=$em""",
            id=pid, name=name or cfg.strategy, cfg=stable_json(cfg), st=cfg.strategy, em=cfg.embed_model)
        _create_index(f"CREATE VECTOR INDEX vec_{pid} IF NOT EXISTS FOR (c:Chunk_{pid}) ON c.embedding OPTIONS "
                      f"{{indexConfig: {{`vector.dimensions`: {EMBED_MODELS[cfg.embed_model]}, `vector.similarity_function`: 'cosine'}}}}")
        # ft: stemmed BM25, ex: literal terms. Neo4j refuses two full-text indexes on identical properties, hence c.doc
        for kind, analyzer, extra in (("ft", "english", ""), ("ex", "standard-no-stop-words", ", c.doc")):
            _create_index(f"CREATE FULLTEXT INDEX {kind}_{pid} IF NOT EXISTS FOR (c:Chunk_{pid}) ON EACH [c.text, c.heading, c.title, c.scope{extra}] "
                          f"OPTIONS {{indexConfig: {{`fulltext.analyzer`: '{analyzer}'}}}}")
        names = [f"{k}_{pid}" for k in ("vec", "ft", "ex")]
        have = {r["name"] for r in run("SHOW INDEXES YIELD name WHERE name IN $n RETURN name", n=names)}
        if have != set(names):
            raise RuntimeError(f"Neo4j did not create the indexes {sorted(set(names) - have)}")
    return pid


def scope_token(s):
    """Collections and document ids as single tokens that no analyzer changes."""
    return "zq" + hashlib.sha256(s.encode()).hexdigest()[:14].translate(str.maketrans("0123456789abcdef", "ghijklmnopqrstuv")) + "q"


def index_document(doc_id, cfg: ChunkConfig):
    """Chunk, embed and store one document in one profile. Replaces an earlier partial attempt."""
    pid = ensure_profile(cfg)
    row = run("MATCH (d:Document {id:$id}) RETURN d.title AS title, d.collection AS col", id=doc_id)[0]
    doc = load_doc(doc_id)
    with span("chunk", "chunking", strategy=cfg.strategy, profile=pid) as s:
        name, _, why = choose_strategy(doc) if cfg.strategy == "auto" else (cfg.strategy, {}, "it was set by hand")
        chunks = chunk_document(doc, cfg)
        s.set(chosen=name)
        s.set(chunks=len(chunks), mean_tokens=round(sum(c.tokens for c in chunks) / max(len(chunks), 1)))
    live = [i for i, c in enumerate(chunks) if c.indexed]
    with span("embed", "embedding", model=cfg.embed_model, count=len(live)):
        prefix = lambda c: f"{row['title']} > {' > '.join(c.section)}\n" if cfg.contextual else ""
        vecs = dict(zip(live, embed((prefix(chunks[i]) + chunks[i].text for i in live), cfg.embed_model)))
    ents, _ = document_entities([(c.text, c.section[-1] if c.section else "") for c in chunks])
    cid = lambda i: f"{pid}:{doc_id}:{i}"
    sec = {i: f"{doc_id}:s{i}" for i, b in enumerate(doc.blocks) if b.kind == "heading"}
    rows = []
    for i, c in enumerate(chunks):
        nearest = max((j for j in sec if j < max(c.blocks[1], 1)), default=None)
        # a chunk that starts with its own heading belongs to that heading, one without to the last heading before it
        nearest = max((j for j in sec if j <= c.blocks[0]), default=nearest)
        rows.append({"id": cid(i), "props": {"doc": doc_id, "profile": pid, "pos": i, "title": row["title"], "heading": " > ".join(c.section)[:600], "text": c.text, "start": c.start, "end": c.end,
                     "prefix_len": len(c.prefix), "page": c.page, "page_end": c.page_end, "kind": c.kind, "level": c.level, "tokens": c.tokens, "indexed": c.indexed,
                     "scope": f"{scope_token(row['col'])} {scope_token(doc_id)}"},
                     "embedding": vecs.get(i), "parent": cid(c.parent) if c.parent is not None else None, "section": sec.get(nearest),
                     "table": f"{doc_id}:t{c.table}" if c.table is not None else None, "ents": list(ents[i])})
    with span("index", "indexing", profile=pid, chunks=len(rows)):
        run("MATCH (c:Chunk {profile:$p}) WHERE c.doc=$d DETACH DELETE c", p=pid, d=doc_id)
        for k in range(0, len(rows), BATCH):
            part = rows[k:k + BATCH]

            def tx(t):
                t.run(f"""MATCH (d:Document {{id:$d}}) UNWIND $r AS r MERGE (c:Chunk {{id:r.id}}) SET c += r.props
                          FOREACH (_ IN CASE WHEN r.embedding IS NULL THEN [] ELSE [1] END | SET c:Chunk_{pid}, c.embedding=r.embedding) MERGE (d)-[:HAS_CHUNK]->(c)""", d=doc_id, r=part).consume()
                t.run("UNWIND $r AS r MATCH (c:Chunk {id:r.id}) UNWIND r.ents AS k MERGE (e:Entity {key:k}) ON CREATE SET e.name=k, e.kind='name' MERGE (c)-[:MENTIONS]->(e)", r=part).consume()
                t.run("UNWIND $r AS r MATCH (c:Chunk {id:r.id}), (p:Chunk {id:r.parent}) MERGE (c)-[:CHILD_OF]->(p)", r=[x for x in part if x["parent"]]).consume()
                t.run("UNWIND $r AS r MATCH (c:Chunk {id:r.id}), (s:Section {id:r.section}) MERGE (c)-[:IN_SECTION]->(s)", r=[x for x in part if x["section"]]).consume()
                t.run("UNWIND $r AS r MATCH (c:Chunk {id:r.id}), (b:Table {id:r.table}) MERGE (c)-[:FROM_TABLE]->(b)", r=[x for x in part if x["table"]]).consume()
            write_tx(tx)
        # written last: its absence marks an interrupted run, which is then redone
        run("MATCH (d:Document {id:$d}), (p:Profile {id:$p}) MERGE (d)-[x:INDEXED_IN]->(p) SET x.chunks=$n, x.at=datetime(), x.strategy=$s, x.reason=$w", d=doc_id, p=pid, n=len(rows), s=name, w=why)
    return {"profile": pid, "chunks": len(rows)}


def missing_documents(pid, collection=None):
    return [r["id"] for r in run("""MATCH (d:Document {status:'ready'}) WHERE ($c IS NULL OR d.collection=$c) AND NOT (d)-[:INDEXED_IN]->(:Profile {id:$p}) RETURN d.id AS id""", p=pid, c=collection)]


def sync_profile(cfg: ChunkConfig, collection=None, progress=None):
    """Index whatever a profile does not have yet."""
    pid = ensure_profile(cfg)
    todo = missing_documents(pid, collection)
    for i, d in enumerate(todo):
        index_document(d, cfg)
        if progress:
            progress(i + 1, len(todo))
    run("CALL db.awaitIndexes(120)")
    return pid


def delete_profile(pid):
    if not run("MATCH (p:Profile {id:$p}) RETURN 1 AS x", p=pid):
        return False
    for n in ("vec", "ft", "ex"):
        run(f"DROP INDEX {n}_{pid} IF EXISTS")
    while run("MATCH (c:Chunk {profile:$p}) WITH c LIMIT 2000 DETACH DELETE c RETURN count(*) AS n", p=pid)[0]["n"]:
        pass
    run("MATCH (p:Profile {id:$p}) DETACH DELETE p", p=pid)
    return True


def delete_document(doc_id):
    """Remove a document and everything derived only from it."""
    if not run("MATCH (d:Document {id:$id}) RETURN 1 AS x", id=doc_id):
        return False

    def tx(t):
        t.run("""MATCH (:Document {id:$id})-[:HAS_CHUNK]->(:Chunk)-[:MENTIONS]->(:Entity)-[x:RELATED]-() WITH DISTINCT x WHERE $id IN x.docs
                 SET x.docs=[i IN x.docs WHERE i <> $id] WITH x WHERE size(x.docs)=0 DELETE x""", id=doc_id).consume()
        # its text also lives in quotes, stored traces, evaluation traces and job history
        t.run("MATCH (:Document {id:$id})-[:HAS_CHUNK]->(:Chunk)<-[:CITES]-(k:Claim) DETACH DELETE k", id=doc_id).consume()  # written by earlier versions
        t.run("MATCH (:Document {id:$id})-[:HAS_CHUNK]->(:Chunk)<-[:RETRIEVED]-(r:RetrievalRun) SET r.answer='[document deleted]'", id=doc_id).consume()
        t.run("MATCH (t:Trace) WHERE t.detail CONTAINS $id DETACH DELETE t", id=doc_id).consume()
        t.run("MATCH (j:Job {doc:$id}) WHERE j.status IN ['done','failed'] OPTIONAL MATCH (t:Trace {id:j.trace_id}) DETACH DELETE j, t", id=doc_id).consume()
        t.run("MATCH (d:Document {id:$id})-[:HAS_CHUNK|HAS_PAGE|HAS_SECTION|HAS_TABLE|HAS_IMAGE]->(n) DETACH DELETE n", id=doc_id).consume()
        t.run("MATCH (d:Document {id:$id}) OPTIONAL MATCH (d)-[:HAS_FILE]->(f) DETACH DELETE d WITH f WHERE f IS NOT NULL AND NOT (f)<-[:HAS_FILE]-() DETACH DELETE f", id=doc_id).consume()
        t.run("MATCH (e:Entity) WHERE NOT (e)<-[:MENTIONS]-() DETACH DELETE e").consume()
        for c in t.run("MATCH (c:Chat) WHERE c.turns CONTAINS $id RETURN c.id AS id, c.turns AS t", id=doc_id).data():
            t.run("MATCH (c:Chat {id:$c}) SET c.turns=$t", c=c["id"], t=json.dumps([x for x in json.loads(c["t"]) if doc_id not in json.dumps(x)])).consume()
    with span("delete_document", "graph"):
        write_tx(tx)
    return True


def new_id():
    return uuid.uuid4().hex[:16]


def migrate_phase1():
    """Phase 1 kept only chunk text, not files. Rebuild each old document from its chunks, then index it the new way.
    The old nodes are removed only after the rebuilt document is stored."""
    old = run("""MATCH (d:Document)-[:HAS_CHUNK]->(c:Chunk) WHERE d.status IS NULL WITH d, c ORDER BY c.pos
                 RETURN d.id AS id, d.title AS title, collect({heading:c.heading, text:c.text}) AS chunks""")
    from .settings import ROOT
    samples = {p.read_text(encoding="utf-8").strip().split("\n")[0]: p for p in (ROOT / "sample").glob("*.md")} if (ROOT / "sample").exists() else {}
    names = {p.stem.title() for p in samples.values()}
    moved = []
    for d in old:
        blocks, heading, prev = [], None, []
        for c in d["chunks"]:
            words = c["text"].split()
            n = 25 if prev and len(prev) > 25 and prev[-25:] == words[:25] else 0  # phase 1 repeated 25 words between chunks
            if c["heading"] and c["heading"] != heading:
                blocks.append(Block("heading", c["heading"], level=1))
                n = 0
            heading, text = c["heading"], " ".join(words[n:])
            if n and blocks and blocks[-1].kind == "paragraph":
                blocks[-1].text += " " + text
            elif text:
                blocks.append(Block("paragraph", text))
            prev = words
        doc = Extracted(blocks, meta={"type": "txt", "origin": "phase1"},
                        warnings=[] if d["title"] in names else ["Rebuilt from the first version, which did not keep the file. Upload the original again to recover page numbers, tables and images."]).finalize()
        run("MATCH (d:Document {id:$id})-[:HAS_CHUNK]->(c) DETACH DELETE c", id=d["id"]) if d["title"] in names else None
        if d["title"] in names:  # bundled samples are re-read from disk instead
            run("MATCH (d:Document {id:$id}) DETACH DELETE d", id=d["id"])
            continue
        store_document(d["id"], d["title"], d["title"], "default", "", doc)
        run("MATCH (d:Document {id:$id})-[:HAS_CHUNK]->(c:Chunk) WHERE c.profile IS NULL DETACH DELETE c", id=d["id"])
        moved.append(d["id"])
    if old:
        run("MATCH (a:Entity)-[x:RELATED]->() WHERE x.docs IS NULL DELETE x")
        run("MATCH (q:Query) DETACH DELETE q")
        run("MATCH (e:EvalRun) WHERE e.id IS NULL SET e:LegacyEvalRun REMOVE e:EvalRun")
        for i in ("chunk_vec", "chunk_text"):
            run(f"DROP INDEX {i} IF EXISTS")
        log("phase1_migrated", "graph", documents=len(moved))
    return moved
