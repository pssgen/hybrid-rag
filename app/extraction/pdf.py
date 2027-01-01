"""Layout-aware PDF extraction. Each page is read as text or sent to OCR, whichever suits it."""
import re
from collections import Counter
from statistics import median

import pdfplumber
import pypdfium2 as pdfium

from ..observability import span
from .images import image_block, ocr_page
from .model import Block, Extracted, ExtractionError, attach_captions, clean, make_table, table_block

MAX_PAGES = 2000
BULLET = re.compile(r"^\s*(?:[•◦▪‣·*-]|\(?\d{1,2}[.)]|\(?[a-z][.)])\s+")


def extract_pdf(data, cfg):
    import io
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
        render = pdfium.PdfDocument(data)
        n = len(pdf.pages)
    except Exception as e:
        raise ExtractionError("This PDF is encrypted or damaged and cannot be opened.") from e
    if n > MAX_PAGES:
        raise ExtractionError(f"This PDF has {n} pages; the limit is {MAX_PAGES}.")
    doc, per_page = Extracted([]), []
    try:
        all_words = [[] if cfg.ocr == "always" else p.extract_words(extra_attrs=["size", "fontname"]) for p in pdf.pages]
        _drop_running_lines(all_words, [p.height for p in pdf.pages])
        for i, (page, words) in enumerate(zip(pdf.pages, all_words), 1):
            image_area = sum((im["x1"] - im["x0"]) * (im["bottom"] - im["top"]) for im in page.images) / max(page.width * page.height, 1)
            garbled = sum(w["text"].startswith("(cid:") for w in words) > len(words) * 0.2
            needs_ocr = cfg.ocr == "always" or (cfg.ocr == "auto" and (garbled or (len(words) < 15 and image_area > 0.3)))
            if needs_ocr:
                im = render[i - 1].render(scale=cfg.ocr_dpi / 72).to_pil()
                blocks, conf = ocr_page(im, i)
                doc.pages.append({"number": i, "method": "ocr", "confidence": conf})
                if conf and conf < 0.75:
                    doc.warnings.append(f"Page {i}: low OCR confidence ({conf:.0%}); check its text.")
                if not blocks:
                    doc.warnings.append(f"Page {i}: no text found.")
            else:
                with span("extract_page", "extraction", page=i) as s:
                    blocks = _text_page(page, words, render, i, cfg)
                    s.set(blocks=len(blocks))
                doc.pages.append({"number": i, "method": "text"})
            per_page.append(blocks)
            page.close()
    finally:
        pdf.close()
        render.close()
    doc.blocks = _merge_page_tables([b for p in per_page for b in p], n)
    attach_captions(doc.blocks)
    doc.meta = {"pages": n, "ocr_pages": sum(p["method"] == "ocr" for p in doc.pages)}
    return doc


def _text_page(page, words, render, num, cfg):
    blocks, boxes = [], []
    for t in page.find_tables():
        grid = t.extract()
        if len(grid) < 2 or max(map(len, grid)) < 2:
            continue
        merged, filled = [], []
        for r, (row, cells) in enumerate(zip(grid, t.rows)):
            out = list(row)
            for c, v in enumerate(row):  # pdfplumber reports cells covered by a merge as None
                if v is None and c:
                    if out[c - 1] not in (None, "") and cells.cells[c] is None and (r == 0 or len(set(filter(None, row))) == 1):
                        out[c] = out[c - 1]
                        merged.append([r, c - 1, r, c])
                if v is None and out[c] is None and r and c == 0 and filled:
                    out[c] = filled[-1][c]  # row label spanning several rows
                    merged.append([r - 1, c, r, c])
            filled.append(out)
        tbl = make_table(filled, page=num, refs=[f"p{num} row {k + 1}" for k in range(len(filled))], merged=merged, source="pdf")
        if tbl:
            boxes.append(t.bbox)
            blocks.append((t.bbox[1], t.bbox[0], table_block(tbl, num, [round(v, 1) for v in t.bbox])))
    inside = lambda w: any(b[0] - 1 <= (w["x0"] + w["x1"]) / 2 <= b[2] + 1 and b[1] - 1 <= (w["top"] + w["bottom"]) / 2 <= b[3] + 1 for b in boxes)
    words = [w for w in words if not inside(w)]
    for im in page.images:
        w, h = im["x1"] - im["x0"], im["bottom"] - im["top"]
        if w < 60 or h < 60 or w * h > page.width * page.height * 0.9:
            continue
        k = cfg.ocr_dpi / 72
        pil = render[num - 1].render(scale=k).to_pil().crop([max(v, 0) * k for v in (im["x0"], im["top"], im["x1"], im["bottom"])])
        blocks.append((im["top"], im["x0"], image_block(pil, num, [round(v, 1) for v in (im["x0"], im["top"], im["x1"], im["bottom"])], ocr=cfg.ocr != "off")))
    for col, (left, text_blocks) in enumerate(_text_blocks(words, page.width, num)):
        blocks += [(y, left, b) for y, b in text_blocks]
    gutter = {x for _, x, b in blocks if b.kind in ("paragraph", "heading", "list")}
    if len(gutter) > 1:  # two columns: read the left one completely before the right one
        mid = page.width / 2
        blocks.sort(key=lambda t: (t[1] >= mid * 0.9, t[0]))
    else:
        blocks.sort(key=lambda t: t[0])
    return [b for _, _, b in blocks]


def _text_blocks(words, width, num):
    if not words:
        return []
    mids = [m for m in (width * f for f in (.47, .48, .49, .5, .51, .52, .53)) if not any(w["x0"] < m < w["x1"] for w in words)]
    cols = [words]
    for mid in mids:
        left, right = [w for w in words if w["x1"] <= mid], [w for w in words if w["x0"] >= mid]
        # a real gutter: both sides well filled and wide empty gap around it
        if min(len(left), len(right)) > 40 and min(w["x0"] for w in right) - max(w["x1"] for w in left) > 8:
            cols = [left, right]
            break
    body = median(w["size"] for w in words)
    return [(min(w["x0"] for w in c), _column_blocks(c, body, num)) for c in cols]


def _column_blocks(words, body, num):
    lines = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if lines and abs(w["bottom"] - lines[-1][0]["bottom"]) < max(2.5, body * 0.35):
            lines[-1].append(w)
        else:
            lines.append([w])
    out, buf, prev = [], [], None

    def flush():
        if buf:
            text = clean(re.sub(r"(\w)-\n(?=[a-z])", r"\1", "\n".join(t for _, t in buf)))  # rejoin hyphenated words
            out.append((buf[0][0], Block("list" if BULLET.match(text) else "paragraph", text, page=num)))
            buf.clear()
    for ln in lines:
        ln.sort(key=lambda w: w["x0"])
        text = " ".join(w["text"] for w in ln)
        size, top = max(w["size"] for w in ln), min(w["top"] for w in ln)
        bold = all(re.search(r"bold|black|heavy|semib", w["fontname"], re.I) for w in ln)
        short = len(text) < 110 and not text.rstrip().endswith((".", ",", ";"))
        if short and re.search(r"[A-Za-z]", text) and (size > body * 1.15 or (bold and size >= body * 0.95)):
            flush()
            out.append((top, Block("heading", text, page=num, level=1 if size > body * 1.6 else 2 if size > body * 1.25 else 3)))
        else:
            gap = top - prev if prev is not None else 0
            if gap > body * 0.75 or BULLET.match(text):
                flush()
            buf.append((top, text))
        prev = max(w["bottom"] for w in ln)
    flush()
    return out


def _margin_lines(words, height):
    """Lines in the top and bottom 8% of a page, with digits masked: {key: words}"""
    lines = {}
    for w in words:
        if w["bottom"] < height * 0.08 or w["top"] > height * 0.92:
            lines.setdefault(round(w["bottom"] / 3), []).append(w)
    return {re.sub(r"\d+", "#", " ".join(w["text"] for w in sorted(ws, key=lambda w: w["x0"])).lower()): ws for ws in lines.values()}


def _drop_running_lines(pages, heights):
    """Remove headers, footers and page numbers before layout analysis: a footer crossing the gutter hides columns."""
    if len(pages) < 3:
        return
    margins = [_margin_lines(w, h) for w, h in zip(pages, heights)]
    seen = Counter(k for m in margins for k in m)
    common = {k for k, n in seen.items() if n >= max(3, sum(bool(p) for p in pages) * 0.5)}
    for words, m in zip(pages, margins):
        gone = {id(w) for k, ws in m.items() if k in common for w in ws}
        words[:] = [w for w in words if id(w) not in gone]


def _merge_page_tables(blocks, pages):
    """Join a table that continues on the next page, dropping the repeated header."""
    out = []
    for b in blocks:
        prev = out[-1] if out else None
        if b.kind == "table" and prev and prev.kind == "table" and b.page == (prev.page_end or prev.page) + 1:
            a, t = prev.table, b.table
            same = [h.lower() for h in a["headers"]] == [h.lower() for h in t["headers"]]
            if len(a["headers"]) == len(t["headers"]) and (same or not t["has_header"] or _looks_like_row(t["headers"], a)):
                extra = [] if same or not t["has_header"] else [t["headers"]]
                a["rows"] += extra + t["rows"]
                a["row_refs"] += ([f"p{b.page} row 1"] if extra else []) + t["row_refs"]
                a["row_pages"] += [b.page] * (len(extra) + len(t["rows"]))
                prev.page_end = b.page
                continue
        out.append(b)
    return out


def _looks_like_row(cells, table):
    """Without a repeated header, a continuation's first data row may have been taken for a header."""
    from .model import is_number
    if not table["rows"]:
        return False
    sample = table["rows"][-1]
    return [is_number(c) for c in cells] == [is_number(c) for c in sample] and any(map(is_number, cells))
