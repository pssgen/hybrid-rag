import pytest

from app.chunking import chunk_document
from app.extraction import extract
from app.extraction.model import table_header_text
from app.settings import STRATEGIES, AppSettings, ChunkConfig

PROSE = " ".join(f"Sentence number {i} talks about subject {i % 7} in some detail." for i in range(60))
ROWS = "\n".join(f"| Region {i} | {i * 10} | {i * 20} |" for i in range(40))
MD = f"""# Guide
Intro paragraph here.

## Alpha
{PROSE}

Second alpha paragraph with more words.

## Numbers
Table 1: Revenue

| Region | 2023 (EUR) | 2024 (EUR) |
|---|---|---|
{ROWS}

## Code
```python
def one():
    return 1
```
"""
DOC = extract("guide.md", MD.encode(), AppSettings())


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_every_strategy_keeps_all_text_and_exact_positions(strategy):
    chunks = chunk_document(DOC, ChunkConfig(strategy=strategy, size=120, overlap=20))
    covered = bytearray(len(DOC.text))
    for c in chunks:
        assert c.text == c.prefix + DOC.text[c.start:c.end]
        covered[c.start:c.end] = b"\1" * (c.end - c.start)
        assert c.tokens > 0
        if c.parent is not None:
            p = chunks[c.parent]
            assert p.start <= c.start and p.end >= c.end
    # headings also live in the section path, table headers in the repeated prefix
    headings = {i for b in DOC.blocks if b.kind == "table" for i in range(b.start, b.start + len(table_header_text(b.table)))}
    headings |= {i for b in DOC.blocks if b.kind == "heading" for i in range(b.start, b.end)}
    lost = [i for i, ch in enumerate(DOC.text) if not ch.isspace() and not covered[i] and i not in headings]
    assert not lost, DOC.text[lost[0] - 20:lost[0] + 40]


@pytest.mark.parametrize("strategy", ["token", "sentence", "paragraph", "structure", "semantic", "table", "code", "markdown", "page"])
def test_token_limit_is_respected(strategy):
    chunks = chunk_document(DOC, ChunkConfig(strategy=strategy, size=100, overlap=10))
    assert max(c.tokens for c in chunks) <= 100


@pytest.mark.parametrize("strategy", ["structure", "table", "semantic"])
def test_tables_are_never_cut_mid_row_and_repeat_headers(strategy):
    tables = [c for c in chunk_document(DOC, ChunkConfig(strategy=strategy, size=100, overlap=10)) if c.kind.startswith("table")]
    assert len(tables) > 2
    for c in tables:
        assert "| Region | 2023 (EUR) | 2024 (EUR) |" in c.text
        assert all(ln.count("|") == 4 for ln in c.text.splitlines() if ln.startswith("|"))


def test_overlap_and_sections():
    a, b = chunk_document(DOC, ChunkConfig(strategy="token", size=100, overlap=20))[:2]
    assert b.start < a.end
    c = next(c for c in chunk_document(DOC, ChunkConfig()) if "subject" in c.text)
    assert c.section == ["Guide", "Alpha"]


def test_parents_are_context_only():
    chunks = chunk_document(DOC, ChunkConfig(strategy="parent_child", size=60, overlap=0, parent_size=300))
    parents = {c.parent for c in chunks if c.parent is not None}
    assert parents and all(not chunks[p].indexed for p in parents)


def test_invalid_config_is_rejected():
    for bad in (dict(size=50, overlap=50), dict(strategy="nope"), dict(strategy="parent_child", size=450), dict(strategy="sliding", window=2, stride=3)):
        with pytest.raises(ValueError):
            ChunkConfig(**bad)
