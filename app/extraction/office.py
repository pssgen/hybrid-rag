"""Word, Excel and PowerPoint."""
import io
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .images import image_block, open_image
from .model import Block, Extracted, ExtractionError, attach_captions, clean, make_table, table_block


def _img(data, page, cfg, caption=""):
    try:
        im = open_image(data)
    except ExtractionError:  # vector formats such as EMF
        return None
    return image_block(im, page, caption=caption, ocr=cfg.ocr != "off") if im.width >= 60 and im.height >= 60 else None


def extract_docx(data, cfg):
    import docx
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    try:
        d = docx.Document(io.BytesIO(data))
    except Exception as e:
        raise ExtractionError("This Word file is damaged or not a real .docx.") from e
    doc, page = Extracted([]), 1
    for el in d.element.body.iterchildren():
        if el.tag == qn("w:p"):
            p = Paragraph(el, d)
            page += len(el.findall(".//" + qn("w:lastRenderedPageBreak")))
            text, style = clean(p.text), (p.style.name or "").lower() if p.style else ""
            if text:
                m = re.match(r"heading (\d)", style)
                if m or style == "title":
                    doc.blocks.append(Block("heading", text, page=page, level=int(m.group(1)) if m else 1))
                else:
                    doc.blocks.append(Block("list" if "list" in style else "paragraph", text, page=page))
            for blip in el.iter(qn("a:blip")):
                rid = blip.get(qn("r:embed"))
                if rid in d.part.rels and (b := _img(d.part.rels[rid].target_part.blob, page, cfg)):
                    doc.blocks.append(b)
        elif el.tag == qn("w:tbl"):
            t = Table(el, d)
            grid, merged = [], []
            for r, row in enumerate(t.rows):  # python-docx returns a merged cell once per position it covers
                cells = [None] * row.grid_cols_before + list(row.cells)
                for c in range(1, len(cells)):
                    if cells[c] is not None and cells[c - 1] is not None and cells[c]._tc is cells[c - 1]._tc:
                        merged.append([r, c - 1, r, c])
                grid.append([x.text if x is not None else "" for x in cells])
            if tbl := make_table(grid, page=page, merged=merged, source="docx"):
                doc.blocks.append(table_block(tbl, page))
    for name, part in (("Footnote", "footnotes"), ("Endnote", "endnotes")):
        rel = next((r for r in d.part.rels.values() if r.reltype.endswith("/" + part)), None)
        if rel:
            from defusedxml import ElementTree as ET
            for fn in ET.fromstring(rel.target_part.blob):
                text = clean("".join(x.text or "" for x in fn.iter(qn("w:t"))))
                if text:
                    doc.blocks.append(Block("paragraph", f"{name}: {text}", page=page))
    doc.pages = [{"number": i, "method": "text"} for i in range(1, page + 1)]
    attach_captions(doc.blocks)
    return doc


def _sheet_tables(rows, sheet, page, merged):
    """One sheet can hold several tables separated by empty rows; a lone text line above one is its title."""
    from openpyxl.utils import get_column_letter as L
    blocks, run, lone = [], [], ""

    def flush():
        nonlocal run, lone
        title = lone
        while run and sum(bool(c) for c in run[0][1]) == 1 and len(run) > 1:
            line = next(c for c in run.pop(0)[1] if c)
            title = f"{title} {line}".strip()
        if not run:
            return
        if len(run) == 1 and sum(bool(c) for c in run[0][1]) <= 1:
            if lone:
                blocks.append(Block("paragraph", lone, page=page))
            lone = clean(" ".join(run[0][1]))  # a title if a table follows, otherwise a paragraph
        else:
            lone = ""
            used = [c for c in range(len(run[0][1])) if any(r[1][c] for r in run)]
            span_ = f"{L(used[0] + 1)}%d:{L(used[-1] + 1)}%d"
            t = make_table([r[1] for r in run], title=title or sheet, page=page,
                           refs=[f"{sheet}!{span_ % (r[0], r[0])}" for r in run], merged=merged, source="sheet")
            if t:
                blocks.append(table_block(t, page))
        run = []
    for num, row in rows:
        if any(row):
            run.append((num, row))
        elif run:
            flush()
    flush()
    if lone:
        blocks.append(Block("paragraph", lone, page=page))
    return blocks


def _fmt(v, number_format=""):
    import datetime as dt
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if v.time() == dt.time() else v.isoformat(" ", "minutes")
    if isinstance(v, (int, float)):
        if "%" in number_format:
            return f"{round(v * 100, 2):g}%"
        return str(int(v)) if float(v).is_integer() else f"{round(v, 6):.15g}"
    return clean(v)


def extract_xlsx(data, cfg):
    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        formulas = openpyxl.load_workbook(io.BytesIO(data))
    except Exception as e:
        raise ExtractionError("This Excel file is damaged or password protected.") from e
    doc = Extracted([])
    for i, ws in enumerate(wb.worksheets, 1):
        doc.pages.append({"number": i, "method": "sheet", "label": ws.title})
        doc.blocks.append(Block("heading", ws.title, page=i, level=1))
        fill, merged = {}, []
        for r in ws.merged_cells.ranges:
            merged.append(str(r))
            for row in range(r.min_row, r.max_row + 1):
                for col in range(r.min_col, r.max_col + 1):
                    fill[row, col] = ws.cell(r.min_row, r.min_col)
        rows, uncached = [], 0
        for row in ws.iter_rows():
            vals = []
            for c in row:
                src = fill.get((c.row, c.column), c)
                # a title merged across the whole sheet should stay a single cell
                if (c.row, c.column) in fill and src.coordinate != c.coordinate and _wide(ws, src):
                    vals.append("")
                    continue
                if src.value is None and isinstance(formulas[ws.title][src.coordinate].value, str) and formulas[ws.title][src.coordinate].value.startswith("="):
                    uncached += 1
                vals.append(_fmt(src.value, src.number_format or ""))
            rows.append((row[0].row if row else 0, vals))
        if uncached:
            doc.warnings.append(f"Sheet {ws.title}: {uncached} formulas have no saved result. Open and save the file in Excel to include them.")
        doc.blocks += _sheet_tables(rows, ws.title, i, merged)
        for im in getattr(ws, "_images", []):
            if b := _img(im._data(), i, cfg):
                doc.blocks.append(b)
    return doc


def _wide(ws, cell):
    return any(r.min_row == cell.row and r.min_col == cell.column and r.max_row == r.min_row and r.size["columns"] >= max(ws.max_column - 1, 2)
               for r in ws.merged_cells.ranges)


def extract_xls(data, cfg):
    import xlrd
    try:
        wb = xlrd.open_workbook(file_contents=data)
    except Exception as e:
        raise ExtractionError("This .xls file is damaged or password protected.") from e
    doc = Extracted([])
    for i, ws in enumerate(wb.sheets(), 1):
        doc.pages.append({"number": i, "method": "sheet", "label": ws.name})
        doc.blocks.append(Block("heading", ws.name, page=i, level=1))
        rows = []
        for r in range(ws.nrows):
            vals = []
            for c in range(ws.ncols):
                cell = ws.cell(r, c)
                vals.append(xlrd.xldate_as_datetime(cell.value, wb.datemode).date().isoformat() if cell.ctype == xlrd.XL_CELL_DATE
                            else _fmt(cell.value) if cell.value != "" else "")
            rows.append((r + 1, vals))
        doc.blocks += _sheet_tables(rows, ws.name, i, [])
    return doc


def extract_pptx(data, cfg):
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE as T
    try:
        prs = Presentation(io.BytesIO(data))
    except Exception as e:
        raise ExtractionError("This PowerPoint file is damaged or not a real .pptx.") from e
    doc = Extracted([])

    def walk(shapes):
        for s in sorted(shapes, key=lambda s: (s.top or 0, s.left or 0)):
            if s.shape_type == T.GROUP:
                yield from walk(s.shapes)
            else:
                yield s
    for i, slide in enumerate(prs.slides, 1):
        doc.pages.append({"number": i, "method": "slide"})
        title = slide.shapes.title
        doc.blocks.append(Block("heading", clean(title.text) if title is not None and clean(title.text) else f"Slide {i}", page=i, level=1))
        for s in walk(slide.shapes):
            if title is not None and s.shape_id == title.shape_id:
                continue
            if getattr(s, "has_table", False) and s.has_table:
                grid, merged, last = [], [], {}
                for r, row in enumerate(s.table.rows):
                    vals = []
                    for c, cell in enumerate(row.cells):
                        if cell.is_spanned:
                            up = last.get((r - 1, c)) if r else None
                            v = vals[c - 1] if c and (r, c - 1) in last and not up else up or ""
                            merged.append([r, c, r, c])
                        else:
                            v = clean(cell.text)
                        last[r, c] = v
                        vals.append(v)
                    grid.append(vals)
                if t := make_table(grid, page=i, refs=[f"slide {i} row {k + 1}" for k in range(len(grid))], merged=merged, source="pptx"):
                    doc.blocks.append(table_block(t, i))
            elif getattr(s, "has_chart", False) and s.has_chart:
                ch = s.chart
                series = [x for p in ch.plots for x in p.series]
                cats = [str(c) for c in ch.plots[0].categories]
                grid = [["Category", *[x.name or "Series" for x in series]]] + [[c, *[_fmt(x.values[k]) for x in series]] for k, c in enumerate(cats)]
                name = clean(ch.chart_title.text_frame.text) if ch.has_title and ch.chart_title.has_text_frame else "Chart"
                if t := make_table(grid, title=name, page=i, source="chart"):
                    doc.blocks.append(table_block(t, i))
            elif s.shape_type == T.PICTURE:
                if b := _img(s.image.blob, i, cfg):
                    doc.blocks.append(b)
            elif s.has_text_frame:
                for p in s.text_frame.paragraphs:
                    if text := clean("".join(r.text for r in p.runs)):
                        doc.blocks.append(Block("list" if p.level else "paragraph", text, page=i))
        if slide.has_notes_slide and (notes := clean(slide.notes_slide.notes_text_frame.text)):
            doc.blocks.append(Block("paragraph", f"Speaker notes: {notes}", page=i))
    attach_captions(doc.blocks)
    return doc


def convert_legacy(data, suffix):
    """.doc and .ppt need LibreOffice, which reads the old binary formats."""
    exe = shutil.which("soffice") or next((p for p in (r"C:\Program Files\LibreOffice\program\soffice.exe", "/usr/bin/soffice") if os.path.exists(p)), None)
    if not exe:
        raise ExtractionError(f"{suffix} files need LibreOffice, which is not installed. Install it, or save the file as {suffix}x.")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"in{suffix}"
        src.write_bytes(data)
        try:
            subprocess.run([exe, "--headless", "--norestore", f"-env:UserInstallation={Path(tmp, 'profile').as_uri()}", "--convert-to", suffix[1:] + "x", "--outdir", tmp, str(src)],
                           check=True, capture_output=True, timeout=180)
            return (Path(tmp) / f"in{suffix}x").read_bytes()
        except (subprocess.SubprocessError, FileNotFoundError) as e:
            raise ExtractionError(f"LibreOffice could not convert this {suffix} file.") from e
