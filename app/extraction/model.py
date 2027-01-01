"""The common document model every extractor produces: an ordered list of blocks with provenance."""
import re
from dataclasses import dataclass, field

NUM = re.compile(r"^[\s(]*[-+−–]?\s*[$€£¥]?\s*\d[\d,.\s]*\s*(%|[a-zA-Z€$£]{0,4})?\)?\s*$")
UNIT = re.compile(r"[(\[]\s*([^()\[\]]{1,20})\s*[)\]]\s*$")


class ExtractionError(ValueError):
    """The file cannot be processed; the message is safe to show to the user."""


@dataclass
class Block:
    kind: str                    # heading | paragraph | list | table | code | image
    text: str
    page: int | None = None
    page_end: int | None = None
    level: int = 0               # headings only
    section: list = field(default_factory=list)
    bbox: list | None = None
    table: dict | None = None
    image: dict | None = None
    meta: dict = field(default_factory=dict)
    start: int = 0
    end: int = 0


@dataclass
class Extracted:
    blocks: list
    pages: list = field(default_factory=list)      # [{number, method, label}]
    meta: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    text: str = ""

    def finalize(self):
        """Assign section paths and character positions in the canonical text."""
        self.blocks = [b for b in self.blocks if b.text.strip() or b.image]
        stack, pos, parts = [], 0, []
        for b in self.blocks:
            b.text = b.text.strip().replace("\0", "")
            if b.kind == "heading":
                stack = [s for s in stack if s[0] < b.level] + [(b.level, b.text)]
            b.section = [s[1] for s in stack]
            b.start, b.end = pos, pos + len(b.text)
            b.page_end = b.page_end or b.page
            parts.append(b.text)
            pos = b.end + 2
        self.text = "\n\n".join(parts)
        return self


def is_number(s):
    return bool(NUM.match(s or ""))


def clean(s):
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip()


def make_table(grid, title="", page=None, refs=None, merged=None, source=""):
    """Normalise a raw grid: drop empty rows and columns, combine multi-row headers, find units."""
    grid = [[clean(c) for c in row] for row in grid]
    width = max((len(r) for r in grid), default=0)
    grid = [r + [""] * (width - len(r)) for r in grid]
    refs = refs or [f"row {i + 1}" for i in range(len(grid))]
    keep = [i for i, r in enumerate(grid) if any(r)]
    grid, refs = [grid[i] for i in keep], [refs[i] for i in keep]
    cols = [c for c in range(width) if any(r[c] for r in grid)]
    grid = [[r[c] for c in cols] for r in grid]
    if not grid or not cols:
        return None
    # a first row that is one merged cell is the table's title, not a header
    while len(grid) > 2 and len(cols) > 1 and len({c for c in grid[0] if c}) == 1:
        title = title or next(c for c in grid[0] if c)
        grid, refs = grid[1:], refs[1:]
    header_rows = 0
    if len(grid) > 1 and not any(is_number(c) for c in grid[0][1:]) or _years(grid[0]):
        header_rows = 1
        top = grid[0]
        spans = any(a and a == b for a, b in zip(top, top[1:])) or any(not c for c in top[1:])
        if len(grid) > 2 and spans and (not any(is_number(c) for c in grid[1][1:]) or _years(grid[1])):
            header_rows = 2
    if header_rows == 2:
        last, a = "", []
        for c in grid[0]:
            last = c or last
            a.append(last)
        headers = [clean(x if x == y or not y else f"{x} {y}") for x, y in zip(a, grid[1])]
        headers[0] = grid[1][0] or grid[0][0]
    elif header_rows == 1:
        headers = list(grid[0])
    else:
        headers = []
    headers = [h or f"Column {i + 1}" for i, h in enumerate(headers or [""] * len(cols))]
    units = {h: m.group(1) for h in headers if (m := UNIT.search(h))}
    return {"title": clean(title), "headers": headers, "rows": grid[header_rows:], "row_refs": refs[header_rows:],
            "row_pages": [page] * (len(grid) - header_rows), "units": units, "merged": merged or [],
            "has_header": bool(header_rows), "source": source}


def _years(row):
    cells = [c for c in row[1:] if c]
    return bool(cells) and all(re.fullmatch(r"(FY\s?)?(19|20)\d\d", c) for c in cells)


def esc(c):
    return c.replace("|", "\\|")


def table_header_text(t):
    named = t["title"].lower().startswith("table")
    head = (t["title"] if named else f"Table: {t['title']}") + "\n" if t["title"] else ""
    return head + "| " + " | ".join(map(esc, t["headers"])) + " |\n|" + "---|" * len(t["headers"])


def table_row_text(row):
    return "| " + " | ".join(map(esc, row)) + " |"


def table_text(t):
    return "\n".join([table_header_text(t), *map(table_row_text, t["rows"])])


def table_block(t, page=None, bbox=None):
    return Block("table", table_text(t), page=page, table=t, bbox=bbox)


CAPTION = re.compile(r"^(table|figure|fig\.?|chart|exhibit)\s*\d+", re.I)


def attach_captions(blocks):
    """Link 'Table 3: ...' / 'Figure 2: ...' lines to the table or image next to them."""
    for i, b in enumerate(blocks):
        if b.kind not in ("table", "image"):
            continue
        near = [blocks[j] for j in (i - 1, i + 1) if 0 <= j < len(blocks)]
        want = "table" if b.kind == "table" else ("fig", "chart", "exhibit")
        cap = next((n for n in near if n.kind in ("paragraph", "heading") and len(n.text) < 250 and CAPTION.match(n.text)
                    and n.text.lower().startswith(want)), None)
        if b.kind == "table":
            if cap:
                b.table["title"] = cap.text
            elif not b.table["title"] and i and blocks[i - 1].kind in ("heading", "paragraph") and len(blocks[i - 1].text) < 120:
                b.table["title"] = blocks[i - 1].text
            b.text = table_text(b.table)
        elif cap:
            b.image["caption"] = cap.text
            b.text = image_text(b.image)
        if cap:
            cap.meta["caption_for"] = b.kind
    blocks[:] = [b for b in blocks if "caption_for" not in b.meta]  # the caption now lives in its table or image
    return blocks


def image_text(im):
    parts = [f"Image: {im['caption']}" if im.get("caption") else "Image"]
    if im.get("description"):
        parts.append(f"Description (generated): {im['description']}")
    if im.get("ocr"):
        parts.append(f"Text in image: {im['ocr']}")
    return "\n".join(parts)
