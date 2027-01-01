"""Chooses the extraction method from the file's content first and its name second."""
import io
import zipfile
from pathlib import PurePosixPath

from ..observability import span
from . import images, office, pdf, text
from .model import Block, Extracted, ExtractionError  # noqa: F401

IMAGES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"}
SUPPORTED = sorted({".pdf", ".docx", ".doc", ".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".pptx", ".ppt", ".txt", ".md", ".markdown", ".log", ".html",
                    ".htm", ".xml", ".json", ".jsonl", ".ndjson", ".zip"} | IMAGES | set(text.CODE))
ZIP_FILES, ZIP_BYTES = 2000, 200_000_000
SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "target", ".idea", ".vscode"}


def detect(name, data):
    """The real type. A wrong extension is corrected from the file signature."""
    ext = PurePosixPath(name.lower()).suffix
    if data[:5] == b"%PDF-" or b"%PDF-" in data[:1024]:
        return ".pdf"
    if data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff" or data[:4] in (b"II*\0", b"MM\0*") or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        return ext if ext in IMAGES else ".png"
    if data[:4] == b"PK\x03\x04":
        try:
            names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        except zipfile.BadZipFile as e:
            raise ExtractionError("This file is damaged.") from e
        return next((e for p, e in (("word/", ".docx"), ("xl/", ".xlsx"), ("ppt/", ".pptx")) if any(n.startswith(p) for n in names)), ".zip")
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        if ext in (".doc", ".xls", ".ppt"):
            return ext
        raise ExtractionError("This looks like an old or password protected Office file. Save it in a current format without a password.")
    if ext in (".pdf", ".docx", ".xlsx", ".xlsm", ".pptx", ".doc", ".xls", ".ppt", ".zip") or ext in IMAGES:
        raise ExtractionError(f"The content does not match the {ext} extension.")
    return ext


def extract(name, data, cfg):
    if not data:
        raise ExtractionError("The file is empty.")
    kind = detect(name, data)
    with span("extract", "extraction", type=kind, bytes=len(data)) as s:
        doc = _extract(kind, name, data, cfg).finalize()
        if not doc.text.strip():
            raise ExtractionError("No text could be extracted from this file.")
        doc.meta["type"] = kind.lstrip(".")
        s.set(blocks=len(doc.blocks), tables=sum(b.kind == "table" for b in doc.blocks), images=sum(b.kind == "image" for b in doc.blocks),
              pages=len(doc.pages), characters=len(doc.text), warnings=len(doc.warnings))
        return doc


def _extract(kind, name, data, cfg):
    if kind in (".doc", ".ppt"):
        data, kind = office.convert_legacy(data, kind), kind + "x"
    if kind == ".pdf":
        return pdf.extract_pdf(data, cfg)
    if kind in IMAGES:
        return _image(data, cfg)
    simple = {".docx": office.extract_docx, ".xlsx": office.extract_xlsx, ".xlsm": office.extract_xlsx, ".xls": office.extract_xls,
              ".pptx": office.extract_pptx, ".html": text.extract_html, ".htm": text.extract_html, ".xml": text.extract_xml}
    if kind in simple:
        return simple[kind](data, cfg)
    if kind in (".csv", ".tsv"):
        return text.extract_csv(data, cfg, name)
    if kind in (".json", ".jsonl", ".ndjson"):
        return text.extract_json(data, cfg, name, lines=kind != ".json")
    if b"\0" in data[:4096] and data[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        raise ExtractionError("This binary file type is not supported.")
    if kind in text.CODE:
        return text.extract_code(text.decode(data), name)
    if kind in (".txt", ".md", ".markdown", ".log", ""):
        return text.extract_markdown(text.decode(data), cfg)
    raise ExtractionError(f"{kind or 'This'} files are not supported.")


def _image(data, cfg):
    """A photo or scan of a document becomes text and tables; the picture itself is kept too."""
    im = images.open_image(data)
    doc, frames = Extracted([]), getattr(im, "n_frames", 1)
    for i in range(min(frames, 200)):
        im.seek(i)
        frame = im.convert("RGB")
        if cfg.ocr != "off":
            blocks, conf = images.ocr_page(frame, i + 1)
            doc.pages.append({"number": i + 1, "method": "ocr", "confidence": conf})
            doc.blocks += blocks
        pic = images.image_block(frame, i + 1, ocr=False)
        pic.text = "" if doc.blocks and not pic.image["description"] else pic.text
        doc.blocks.append(pic)
    return doc


def expand_zip(data):
    """Yield (path, bytes) for each supported file, guarding against zip bombs."""
    total = 0
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        files = [i for i in z.infolist() if not i.is_dir()]
        for info in files[:ZIP_FILES * 5]:
            p = PurePosixPath(info.filename.replace("\\", "/"))
            if set(p.parts) & SKIP or p.suffix.lower() not in SUPPORTED or p.suffix.lower() == ".zip" or info.flag_bits & 1:
                continue
            total += info.file_size
            if total > ZIP_BYTES:
                raise ExtractionError("The archive is larger than 200 MB when unpacked.")
            with z.open(info) as f:
                body = f.read(info.file_size + 1)
            if body:
                yield str(p), body
