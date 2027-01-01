"""Chunking strategies. Every strategy returns spans of the document's canonical text, so any chunk can be traced
to exact characters, pages, sections and tables no matter how it was made."""
import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field

import numpy as np

from .entities import sentence_spans
from .extraction.model import table_header_text, table_row_text
from .settings import ChunkConfig


@dataclass
class Chunk:
    start: int
    end: int
    text: str = ""
    prefix: str = ""                  # repeated table header, not part of the span
    level: int = 0
    parent: int | None = None         # index into the returned list
    indexed: bool = True              # False for parents that only provide context
    kind: str = "text"
    section: list = field(default_factory=list)
    page: int | None = None
    page_end: int | None = None
    blocks: tuple = (0, 0)
    table: int | None = None          # block index
    tokens: int = 0


class _Doc:
    """Token positions are computed once; counting a span is then two binary searches."""

    def __init__(self, doc):
        from .models import token_offsets
        self.doc, self.text, self.blocks = doc, doc.text, doc.blocks
        off = token_offsets(self.text)
        self.ts, self.te = [a for a, _ in off], [b for _, b in off]
        self.bs, self.be = [b.start for b in self.blocks], [b.end for b in self.blocks]

    def count(self, a, b):
        return bisect_left(self.ts, b) - bisect_right(self.te, a)

    def sents(self, a, b):
        return [(a + s, a + e) for s, e in sentence_spans(self.text[a:b])]


def _pack(d, units, size, overlap=0):
    """Join neighbouring units up to `size` tokens; repeat whole trailing units up to `overlap` tokens."""
    out, i = [], 0
    while i < len(units):
        j = i + 1
        while j < len(units) and d.count(units[i][0], units[j][1]) <= size:
            j += 1
        out.append((units[i][0], units[j - 1][1]))
        if j >= len(units):
            break
        k = j
        while overlap and k - 1 > i and d.count(units[k - 1][0], units[j - 1][1]) <= overlap:
            k -= 1
        i = k
    return out


def _tokens(d, a, b, size, overlap=0):
    i, last, out = bisect_left(d.ts, a), bisect_left(d.ts, b), []
    while i < last:
        j = min(i + size, last)
        out.append((d.ts[i], d.te[j - 1]))
        if j == last:
            break
        i = j - overlap
    return out


def _fit(d, a, b, size, overlap=0):
    """Split a span that is too long at sentences, then at tokens as a last resort."""
    if d.count(a, b) <= size:
        return [(a, b)]
    units = []
    for s in d.sents(a, b):
        units += [s] if d.count(*s) <= size else _tokens(d, *s, size)
    return _pack(d, units, size, overlap)


def _recursive(text, a, b, size, seps):
    if b - a <= size:
        return [(a, b)]
    for k, sep in enumerate(seps):
        if sep in text[a:b]:
            cuts, pos = [], a
            while (i := text.find(sep, pos, b)) != -1:
                cuts.append((pos, i + len(sep)))
                pos = i + len(sep)
            cuts.append((pos, b))
            out = []
            for s, e in cuts:
                if e <= s:
                    continue
                for p in [(s, e)] if e - s <= size else _recursive(text, s, e, size, seps[k + 1:]):
                    if out and p[1] - out[-1][0] <= size:
                        out[-1] = (out[-1][0], p[1])
                    else:
                        out.append(p)
            return out
    return [(i, min(i + size, b)) for i in range(a, b, size)]


def _with_overlap(text, spans, overlap):
    """Extend each span backwards to a word boundary."""
    out = []
    for i, (a, b) in enumerate(spans):
        if i and overlap:
            s = max(a - overlap, spans[i - 1][0])
            m = re.search(r"\s", text[s:a])
            a = s + m.end() if m and s > spans[i - 1][0] else s
        out.append((a, b))
    return out


def _table_chunks(d, i, size, rows_too=False):
    """Row groups that never cut through a row. The header is repeated so each piece stands on its own."""
    b = d.blocks[i]
    head = table_header_text(b.table)
    body = b.start + len(head) + 1
    rows, pos = [], body
    for r in b.table["rows"]:
        n = len(table_row_text(r))
        rows.append((pos, pos + n))
        pos += n + 1
    if not rows or (d.count(b.start, b.end) <= size and not rows_too):
        return [Chunk(b.start, b.end, kind="table", table=i)]
    room = max(size - d.count(b.start, b.start + len(head)), 40)
    groups = [(b.start, b.end)] if d.count(b.start, b.end) <= size else _pack(d, rows, room)
    out = [Chunk(s, e, kind="table", table=i, prefix="" if s == b.start else head + "\n") for s, e in groups]
    if rows_too and len(rows) > 1:
        for s, e in rows[:2000]:
            parent = next(k for k, g in enumerate(groups) if g[0] <= s < g[1])
            out.append(Chunk(s, e, kind="table_row", table=i, prefix=head + "\n", level=1, parent=parent))
    return out


def _sections(d):
    """Runs of block indices that share a heading."""
    runs, cur = [], []
    for i, b in enumerate(d.blocks):
        if b.kind == "heading" and cur and any(d.blocks[j].kind != "heading" for j in cur):
            runs.append(cur)
            cur = []
        cur.append(i)
    return runs + [cur] if cur else runs


def _structure(d, cfg, size=None, rows_too=False, code_units=False):
    """Pack blocks within a section. Headings stay with their text, tables and code stay whole when they fit."""
    size, out = size or cfg.size, []
    for run in _sections(d):
        buf = []

        def flush():
            if not buf:
                return
            # a heading without text adds nothing that the section path does not already hold
            if all(d.blocks[i].kind == "heading" for i in buf) and len(run) > len(buf):
                buf.clear()
                return
            units = []
            for i in buf:
                b = d.blocks[i]
                units += [(b.start, b.end)] if d.count(b.start, b.end) <= size else _fit(d, b.start, b.end, size)
            out.extend(Chunk(a, b) for a, b in _pack(d, units, size, cfg.overlap))
            buf.clear()
        for i in run:
            b = d.blocks[i]
            if b.kind == "table":
                flush()
                base = len(out)
                for c in _table_chunks(d, i, size, rows_too):
                    c.parent = None if c.parent is None else c.parent + base
                    out.append(c)
            elif b.kind == "code" and code_units:
                flush()
                lines, pos = [], b.start
                for ln in d.text[b.start:b.end].split("\n"):
                    if ln.strip():
                        lines.append((pos, pos + len(ln)))
                    pos += len(ln) + 1
                units = [x for s in lines for x in ([s] if d.count(*s) <= size else _tokens(d, *s, size))]
                out.extend(Chunk(s, e, kind="code") for s, e in _pack(d, units, size))
            elif b.kind == "image":
                flush()
                out.extend(Chunk(s, e, kind="image") for s, e in _fit(d, b.start, b.end, size))
            else:
                buf.append(i)
        flush()
    return out


def _semantic(d, cfg):
    from .models import embed
    out = []
    for c in _structure(d, cfg, size=100_000):
        if c.kind != "text":
            out += _table_chunks(d, c.table, cfg.size) if c.kind == "table" else [c]
            continue
        sents = [x for s in d.sents(c.start, c.end) for x in ([s] if d.count(*s) <= cfg.size else _tokens(d, *s, cfg.size))]
        if len(sents) < 3:
            out += [Chunk(*s) for s in _fit(d, c.start, c.end, cfg.size)]
            continue
        v = np.array(embed([d.text[a:b] for a, b in sents], cfg.embed_model))
        v /= np.linalg.norm(v, axis=1, keepdims=True)
        dist = 1 - (v[1:] * v[:-1]).sum(1)
        cut, group = np.percentile(dist, cfg.semantic_percentile), [sents[0]]
        for s, x in zip(sents[1:], dist):
            if (x >= cut and x > 0.15) or d.count(group[0][0], s[1]) > cfg.size:
                out.append(Chunk(group[0][0], group[-1][1]))
                group = []
            group.append(s)
        out.append(Chunk(group[0][0], group[-1][1]))
    return out


def _hierarchical(d, cfg):
    """Level 0 sections (context), level 1 paragraphs, level 2 sentences."""
    out = []
    for c in _structure(d, cfg, size=cfg.parent_size):
        top = len(out)
        if c.kind != "text":
            out.append(c)
            continue
        out.append(c)
        mids = _pack(d, [x for i in range(*_range(d, c.start, c.end)) for x in _fit(d, max(d.blocks[i].start, c.start), min(d.blocks[i].end, c.end), cfg.size)], cfg.size)
        if len(mids) < 2 and d.count(c.start, c.end) <= cfg.size:
            mids = []
        for a, b in mids:
            mid = len(out)
            out.append(Chunk(a, b, level=1, parent=top))
            ss = d.sents(a, b)
            if len(ss) > 1:
                out += [Chunk(s, e, level=2, parent=mid) for s, e in _pack(d, ss, max(cfg.size // 3, 25))]
    return out


def _range(d, a, b):
    """Indices of the blocks that overlap the span."""
    return bisect_right(d.be, a), max(bisect_left(d.bs, b), bisect_right(d.be, a))


def choose_strategy(doc, d=None):
    """(strategy, overrides, reason) for one document, from what it is made of."""
    d = d or _Doc(doc)
    size = {}
    for b in doc.blocks:
        size[b.kind] = size.get(b.kind, 0) + len(b.text)
    total = sum(size.values()) or 1
    heads = [b for b in doc.blocks if b.kind == "heading"]
    tokens, pages = len(d.ts), {b.page for b in doc.blocks if b.page}
    if size.get("code", 0) / total > 0.5:
        return "code", {}, "it is mostly source code, so functions and classes stay whole"
    if size.get("table", 0) / total > 0.5:
        return "table", {}, "it is mostly tables, so rows stay whole and keep their headers"
    if doc.meta.get("type") in ("pptx", "ppt") and pages and tokens / len(pages) < 250:
        return "page", {}, "it is a slide deck with little text per slide, so each slide stays together"
    if heads and tokens / len(heads) <= 500:
        return "structure", {}, f"it has clear sections ({len(heads)} headings)"
    if tokens > 1200:
        return "parent_child", {"size": 110, "overlap": 0, "parent_size": 420}, "it is long text with few headings, so small passages are searched and read with their surroundings"
    return "structure", {}, "it is short"


def chunk_document(doc, cfg: ChunkConfig):
    d, n = _Doc(doc), len(doc.text)
    if cfg.strategy == "auto":
        name, over, _ = choose_strategy(doc, d)
        cfg = cfg.model_copy(update={"strategy": name, **over})
    st = cfg.strategy
    spans = lambda xs: [Chunk(a, b) for a, b in xs]
    if st == "fixed":
        step = cfg.size - cfg.overlap
        out = spans((i, min(i + cfg.size, n)) for i in range(0, max(n - cfg.overlap, 1), step))
    elif st == "recursive":
        out = spans(_with_overlap(d.text, _recursive(d.text, 0, n, cfg.size, cfg.separators), cfg.overlap))
    elif st == "token":
        out = spans(_tokens(d, 0, n, cfg.size, cfg.overlap))
    elif st == "sentence":
        out = spans(_pack(d, [x for s in d.sents(0, n) for x in ([s] if d.count(*s) <= cfg.size else _tokens(d, *s, cfg.size))], cfg.size, cfg.overlap))
    elif st == "paragraph":
        out = spans(_pack(d, [x for b in d.blocks for x in _fit(d, b.start, b.end, cfg.size)], cfg.size, cfg.overlap))
    elif st == "sliding":
        s = d.sents(0, n)
        out = spans(x for i in range(0, max(len(s) - cfg.window + cfg.stride, 1), cfg.stride) if i < len(s)
                    for x in _fit(d, s[i][0], s[min(i + cfg.window, len(s)) - 1][1], 480))
    elif st == "markdown":
        out = spans(x for run in _sections(d) for x in _fit(d, d.blocks[run[0]].start, d.blocks[run[-1]].end, cfg.size, cfg.overlap))
    elif st == "page":
        runs = {}
        for b in d.blocks:
            runs.setdefault(b.page, []).append(b)
        out = spans(x for bs in runs.values() for x in _fit(d, bs[0].start, bs[-1].end, cfg.size, cfg.overlap))
    elif st == "semantic":
        out = _semantic(d, cfg)
    elif st == "parent_child":
        out = []
        for p in _structure(d, cfg, size=cfg.parent_size):
            top = len(out)
            out.append(p)
            kids = []
            if p.kind == "table":
                kids = [c for c in _table_chunks(d, p.table, cfg.size) if c.start >= p.start and c.end <= p.end and (c.start, c.end) != (p.start, p.end)]
            elif d.count(p.start, p.end) > cfg.size:
                kids = spans(_pack(d, [x for s in d.sents(p.start, p.end) for x in ([s] if d.count(*s) <= cfg.size else _tokens(d, *s, cfg.size))], cfg.size))
            for k in kids:
                k.parent, k.level, k.kind, k.table = top, 1, p.kind, p.table
            p.indexed = not kids
            out += kids
    elif st == "hierarchical":
        out = _hierarchical(d, cfg)
    else:  # structure, table, code
        out = _structure(d, cfg, rows_too=st == "table", code_units=st == "code")
    return _annotate(d, out)


def _annotate(d, chunks):
    from .models import count_tokens
    keep, remap = [], {}
    for i, c in enumerate(chunks):
        raw = d.text[c.start:c.end]
        c.start += len(raw) - len(raw.lstrip())
        c.end = c.start + len(raw.strip())
        if c.end <= c.start:
            continue
        remap[i] = len(keep)
        c.text = c.prefix + d.text[c.start:c.end]
        a, b = _range(d, c.start, c.end)
        c.blocks = (a, b)
        bl = d.blocks[a:b]
        if bl:
            body = next((x for x in bl if x.kind != "heading"), bl[0])
            c.section = body.section
            pages = [p for x in bl for p in (x.page, x.page_end) if p]
            if c.table is not None and c.kind in ("table", "table_row"):
                pages = _row_pages(d, c) or pages
            c.page, c.page_end = (min(pages), max(pages)) if pages else (None, None)
            if len(bl) == 1 and bl[0].kind in ("table", "code", "image") and c.kind == "text":
                c.kind = bl[0].kind
                c.table = a if bl[0].kind == "table" else None
        c.tokens = d.count(c.start, c.end) + (count_tokens(c.prefix) if c.prefix else 0)
        keep.append(c)
    for c in keep:
        c.parent = remap.get(c.parent) if c.parent is not None else None
    return keep


def _row_pages(d, c):
    b = d.blocks[c.table]
    pos, out = b.start + len(table_header_text(b.table)) + 1, []
    for r, p in zip(b.table["rows"], b.table["row_pages"]):
        n = len(table_row_text(r))
        if p and pos < c.end and pos + n > c.start:
            out.append(p)
        pos += n + 1
    return out
