"""OCR with layout: reading order, headings, and ruled tables rebuilt as real grids. Plus image descriptions."""
import base64
import io
import threading
from functools import lru_cache

import numpy as np
from PIL import Image

from ..observability import log, span
from .model import Block, ExtractionError, clean, image_text, make_table, table_block

Image.MAX_IMAGE_PIXELS = 80_000_000
_lock = threading.Lock()


@lru_cache
def _engine():
    """The bundled recogniser is made for Chinese and drops spaces between English words, so an English one is used.
    OCR_REC_MODEL can point to another PP-OCR recognition model for other languages."""
    import os

    from rapidocr_onnxruntime import RapidOCR

    from ..models import _hub
    return RapidOCR(rec_model_path=os.getenv("OCR_REC_MODEL") or _hub("SWHL/RapidOCR", "PP-OCRv3/en_PP-OCRv3_rec_infer.onnx"))


def open_image(data):
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
        return im
    except Exception as e:
        raise ExtractionError(f"Could not read the image: {type(e).__name__}") from e


def ocr_lines(im):
    """[{text, conf, x0, y0, x1, y1}] in reading order."""
    with _lock:  # the engine is not thread-safe
        res, _ = _engine()(np.array(im.convert("RGB"))[:, :, ::-1].copy())
    out = []
    for box, text, conf in res or []:
        xs, ys = [p[0] for p in box], [p[1] for p in box]
        if text.strip() and float(conf) >= 0.5:
            out.append({"text": text.strip(), "conf": float(conf), "x0": min(xs), "x1": max(xs), "y0": min(ys), "y1": max(ys)})
    return out


def _deskew(im):
    """Straighten a slightly rotated scan (up to 5 degrees) so ruled lines can be found."""
    import cv2
    g = np.array(im.convert("L"))
    edges = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    lines = cv2.HoughLinesP(edges, 1, np.pi / 1800, 300, minLineLength=im.width // 4, maxLineGap=10)
    if lines is None:
        return im
    ang = [np.degrees(np.arctan2(y2 - y1, x2 - x1)) for x1, y1, x2, y2 in np.reshape(lines, (-1, 4))]
    ang = [a for a in ang if abs(a) < 5]
    a = float(np.median(ang)) if ang else 0.0
    return im.rotate(a, expand=False, fillcolor="white", resample=Image.BICUBIC) if abs(a) > 0.1 else im


def _cluster(vals, gap):
    out = []
    for v in sorted(vals):
        if out and v - out[-1][-1] <= gap:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(c) / len(c) for c in out]


def find_grids(im):
    """Ruled tables as (x_lines, y_lines, separators) using morphology."""
    import cv2
    g = np.array(im.convert("L"))
    bw = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    h = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(im.width // 25, 30), 1)))
    v = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(im.height // 70, 20))))
    mask = cv2.dilate(cv2.bitwise_or(h, v), np.ones((5, 5), np.uint8))
    grids = []
    for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, hh = cv2.boundingRect(c)
        if w < im.width * 0.15 or hh < 40:
            continue
        sub_h, sub_v = h[y:y + hh, x:x + w], v[y:y + hh, x:x + w]
        ys = _cluster(np.where((sub_h > 0).sum(1) > w * 0.25)[0].tolist(), 8)
        xs = _cluster(np.where((sub_v > 0).sum(0) > hh * 0.25)[0].tolist(), 8)
        if len(xs) >= 3 and len(ys) >= 3:
            grids.append(([x + a for a in xs], [y + b for b in ys], v))
    return grids


def _grid_table(grid, lines, page):
    xs, ys, v = grid
    cells = [[[] for _ in xs[1:]] for _ in ys[1:]]
    used = set()
    for i, l in enumerate(lines):
        cx, cy = (l["x0"] + l["x1"]) / 2, (l["y0"] + l["y1"]) / 2
        if not (xs[0] - 5 <= cx <= xs[-1] + 5 and ys[0] - 5 <= cy <= ys[-1] + 5):
            continue
        r = min(max(int(np.searchsorted(ys, cy)) - 1, 0), len(ys) - 2)
        c = min(max(int(np.searchsorted(xs, cx)) - 1, 0), len(xs) - 2)
        cells[r][c].append(l)
        used.add(i)
    raw, merged = [], []
    for r, row in enumerate(cells):
        out = [clean(" ".join(x["text"] for x in sorted(c, key=lambda q: (round(q["y0"] / 12), q["x0"])))) for c in row]
        # no ruled line between two cells means they are merged: repeat the value
        y0, y1 = int(ys[r]) + 6, int(ys[r + 1]) - 6
        groups, cur = [], [0]
        for c in range(1, len(row)):
            x = int(xs[c])
            strip = v[y0:y1, max(x - 5, 0):x + 6]
            if strip.size and (strip.max(1) > 0).mean() < 0.3:
                cur.append(c)
            else:
                groups.append(cur)
                cur = [c]
        groups.append(cur)
        for g in groups:
            if len(g) > 1:
                val = clean(" ".join(out[c] for c in g if out[c]))
                merged.append([r, g[0], r, g[-1]])
                for c in g:
                    out[c] = val
        raw.append(out)
    t = make_table(raw, page=page, refs=[f"p{page or 1} row {i + 1}" for i in range(len(raw))], merged=merged, source="ocr")
    return t, used


def _columns(lines, width):
    """Split into left and right columns when a clear gutter exists."""
    if len(lines) < 12:
        return [lines]
    for mid in np.linspace(width * 0.42, width * 0.58, 9):
        if any(l["x0"] < mid < l["x1"] for l in lines if l["x1"] - l["x0"] < width * 0.6):
            continue
        wide = [l for l in lines if l["x0"] < mid < l["x1"]]
        left, right = [l for l in lines if l["x1"] <= mid], [l for l in lines if l["x0"] >= mid]
        if min(len(left), len(right)) < 5:
            continue
        top = min(l["y0"] for l in left + right)
        return [c for c in ([l for l in wide if l["y1"] <= top + 5], left, right, [l for l in wide if l["y1"] > top + 5]) if c]
    return [lines]


def _paragraphs(lines, page):
    """Group lines by gaps. Noticeably taller, short lines become headings."""
    if not lines:
        return []
    rows = []
    for l in sorted(lines, key=lambda x: (x["y0"] + x["y1"]) / 2):
        cy = (l["y0"] + l["y1"]) / 2
        if rows and cy < rows[-1][0]["y1"] - 0.3 * (rows[-1][0]["y1"] - rows[-1][0]["y0"]):
            rows[-1].append(l)
        else:
            rows.append([l])
    body = float(np.median([l["y1"] - l["y0"] for l in lines]))
    out, buf, last = [], [], None

    def flush():
        if buf:
            out.append(Block("paragraph", clean(" ".join(buf)), page=page))
            buf.clear()
    for r in rows:
        r.sort(key=lambda x: x["x0"])
        text = " ".join(x["text"] for x in r)
        h, y0 = max(x["y1"] - x["y0"] for x in r), min(x["y0"] for x in r)
        if h > body * 1.3 and len(text) < 120:
            flush()
            out.append(Block("heading", text, page=page, level=1 if h > body * 1.8 else 2))
        else:
            if last is not None and y0 - last > body * 0.9:
                flush()
            buf.append(text)
        last = max(x["y1"] for x in r)
    flush()
    return out


def ocr_page(im, page=None):
    """A whole scanned page as ordered blocks."""
    with span("ocr", "ocr", page=page or 1) as s:
        im = _deskew(im)
        lines = ocr_lines(im)
        placed, used = [], set()
        for g in find_grids(im):
            t, u = _grid_table(g, lines, page)
            if t and len(t["rows"]) >= 1 and len(t["headers"]) >= 2 and len(u) >= 3:
                placed.append((g[1][0], g[1][-1], table_block(t, page, [g[0][0], g[1][0], g[0][-1], g[1][-1]])))
                used |= u
        rest = [l for i, l in enumerate(lines) if i not in used]
        blocks, cursor = [], -1e9
        for y0, y1, b in sorted(placed, key=lambda x: x[0]):
            above = [l for l in rest if cursor <= (l["y0"] + l["y1"]) / 2 < y0]
            for col in _columns(above, im.width):
                blocks += _paragraphs(col, page)
            blocks.append(b)
            cursor = y1
        for col in _columns([l for l in rest if (l["y0"] + l["y1"]) / 2 >= cursor], im.width):
            blocks += _paragraphs(col, page)
        conf = round(float(np.mean([l["conf"] for l in lines])), 3) if lines else 0.0
        s.set(lines=len(lines), tables=len(placed), mean_confidence=conf)
        return blocks, conf


def describe(im):
    """Short description from a local Ollama vision model. Off unless one is configured; never fails ingestion."""
    from ..settings import get_settings
    st = get_settings()
    if not st.vision_model:
        return None
    import httpx
    small = im.convert("RGB")
    small.thumbnail((768, 768))
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=85)
    with span("image_description", "vision", model=st.vision_model) as s:
        try:
            r = httpx.post(f"{st.ollama_url}/api/generate", timeout=180, json={
                "model": st.vision_model, "stream": False, "images": [base64.b64encode(buf.getvalue()).decode()],
                "options": {"temperature": 0, "num_predict": 150},
                "prompt": "Describe this image factually in two sentences. For a chart, state what it shows and its axes."})
            r.raise_for_status()
            return clean(r.json()["response"])[:1000] or None
        except Exception as e:
            s.set(failed=type(e).__name__)
            log("image_description_failed", "vision", "WARNING", error_type=type(e).__name__)
            return None


def image_block(im, page=None, bbox=None, caption="", ocr=True):
    """An embedded picture: thumbnail, text in it, and a description when a vision model is configured."""
    text = ""
    if ocr:
        text = clean(" ".join(l["text"] for l in sorted(ocr_lines(im), key=lambda x: (round(x["y0"] / 15), x["x0"]))))
    thumb = im.convert("RGB")
    thumb.thumbnail((1200, 1200))
    buf = io.BytesIO()
    thumb.save(buf, "PNG", optimize=True)
    info = {"caption": caption, "ocr": text, "description": describe(im), "width": im.width, "height": im.height, "png": buf.getvalue()}
    return Block("image", image_text(info), page=page, image=info, bbox=bbox)
