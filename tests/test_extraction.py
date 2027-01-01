"""Runs on the generated benchmark files: real PDF, scan, Office and data formats."""
import io
import zipfile
from functools import lru_cache
from pathlib import Path

import pytest

from app.extraction import ExtractionError, detect, expand_zip, extract
from app.settings import AppSettings

B = Path(__file__).resolve().parent.parent / "sample" / "benchmark"


@lru_cache
def doc(name):
    return extract(name, (B / name).read_bytes(), AppSettings())


def tables(name):
    return [b.table for b in doc(name).blocks if b.kind == "table"]


def test_pdf_merged_header_table():
    t = next(t for t in tables("annual_report_2024.pdf") if "Revenue" in t["title"])
    assert t["headers"] == ["Segment", "Revenue (EUR m) 2023", "Revenue (EUR m) 2024", "Operating margin 2023", "Operating margin 2024"]
    assert ["Heavy haulers", "22.8", "31.0", "6.1%", "7.4%"] in t["rows"]
    assert t["title"].startswith("Table 1") and t["merged"]


def test_pdf_table_across_pages_is_one_table():
    big = [t for t in tables("annual_report_2024.pdf") if "Uptime (%)" in t["headers"]]
    assert len(big) == 1 and len(big[0]["rows"]) == 100
    i = next(k for k, r in enumerate(big[0]["rows"]) if r[0] == "Malmo Central")
    assert big[0]["rows"][i] == ["Malmo Central", "SE", "41", "91.7"]
    assert big[0]["row_pages"][i] > big[0]["row_pages"][0] and len(set(big[0]["row_pages"])) >= 2


def test_pdf_layout():
    d = doc("annual_report_2024.pdf")
    heads = [b.text for b in d.blocks if b.kind == "heading"]
    assert {"Annual Report 2024", "Segment results", "Workforce", "Supply chain", "Research"} <= set(heads)
    assert "Annual Report 2024 - page" not in d.text  # running footer removed
    # two columns are read one after the other, so sentences stay whole
    assert "The sole supplier of laser scanners is Optivance, a company based in Graz." in d.text
    img = next(b for b in d.blocks if b.kind == "image")
    assert img.image["caption"].startswith("Figure 1") and img.image["png"][:4] == b"\x89PNG" and "16" in img.image["ocr"]


def test_scanned_pdf_text_and_table():
    d = doc("inspection_scan.pdf")
    assert d.pages[0]["method"] == "ocr" and "Beatriz Nogueira" in d.text and "1 December 2024" in d.text
    t = tables("inspection_scan.pdf")
    assert len(t) == 1 and len(t[0]["rows"]) == 4 and t[0]["headers"][1:] == ["Measured", "Limit", "Result"]
    assert t[0]["rows"][1][1:] == ["212", "260", "Fail"]


def test_image():
    d = doc("charging_room_notice.png")
    assert "5512" in d.text and "28 degrees" in d.text and any(b.kind == "image" for b in d.blocks)


def test_word():
    t = tables("supplier_agreement.docx")[0]
    assert ["50 to 199 units", "795", "1,210"] in t["rows"] and t["rows"][3] == ["Express surcharge", "65", "65"]
    assert next(b for b in doc("supplier_agreement.docx").blocks if "90 days" in b.text).section[-1] == "Termination"


def test_excel_keeps_cell_references_and_percent():
    inv, tr = tables("operations_workbook.xlsx")
    assert inv["title"].startswith("Spare parts inventory") and inv["headers"][0] == "Part number"
    assert inv["row_refs"][3] == "Inventory!A7:E7" and inv["rows"][3][2] == "8"
    assert tr["rows"][3] == ["Advanced diagnostics", "September", "9", "78%"]


def test_slides_with_chart_and_notes():
    d = doc("juniper_status.pptx")
    assert "Speaker notes: The pump delay is expected to last six weeks." in d.text
    assert ["Software", "650", "710"] in tables("juniper_status.pptx")[0]["rows"]


def test_data_and_markup():
    assert ["EV-902", "R-350", "wheel slip", "21"] in tables("sensor_events.jsonl")[0]["rows"]
    assert ["Aisha Diallo", "Payroll officer", "2244"] in tables("contacts.xml")[0]["rows"]
    assert tables("release_notes.html")[0]["title"] == "Supported browsers" and "Home" not in doc("release_notes.html").text
    assert tables("energy_use.csv")[0]["units"]["Brno (kWh)"] == "kWh"
    assert any(b.meta.get("name") == "backoff_delay" for b in doc("fleet_client.py").blocks)


def test_old_excel():
    import xlwt
    wb = xlwt.Workbook()
    s = wb.add_sheet("S")
    for r, row in enumerate([["Item", "Cost"], ["Bolt", 3], ["Nut", 2.5]]):
        for c, v in enumerate(row):
            s.write(r, c, v)
    buf = io.BytesIO()
    wb.save(buf)
    t = [b.table for b in extract("a.xls", buf.getvalue(), AppSettings()).blocks if b.kind == "table"][0]
    assert t["rows"] == [["Bolt", "3"], ["Nut", "2.5"]]


@pytest.mark.parametrize("name,data", [("a.pdf", b"not a pdf"), ("a.pdf", b"%PDF-1.4 broken"), ("a.docx", b"PK\x03\x04junk"), ("a.txt", b""), ("a.json", b"{bad"), ("a.bin", b"\0\1\2"), ("a.png", b"xx"),
                                       ("a.xml", b'<!DOCTYPE a [<!ENTITY b "x"><!ENTITY c "&b;&b;">]><a>&c;</a>')])
def test_bad_files_give_a_clear_error(name, data):
    with pytest.raises(ExtractionError):
        extract(name, data, AppSettings())


def test_old_word_needs_libreoffice(monkeypatch):
    monkeypatch.setattr("app.extraction.office.shutil.which", lambda _: None)
    monkeypatch.setattr("app.extraction.office.os.path.exists", lambda _: False)
    with pytest.raises(ExtractionError, match="LibreOffice"):
        extract("a.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, AppSettings())


def test_type_comes_from_content_and_zip_is_filtered():
    assert detect("wrong.txt", (B / "annual_report_2024.pdf").read_bytes()) == ".pdf"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("repo/src/a.py", "x = 1")
        z.writestr("repo/node_modules/b.js", "no")
        z.writestr("repo/logo.exe", "no")
    assert [n for n, _ in expand_zip(buf.getvalue())] == ["repo/src/a.py"]


def test_image_description_uses_the_configured_model(monkeypatch):
    from PIL import Image

    from app.extraction import images
    sent = {}

    class R:
        raise_for_status = staticmethod(lambda: None)
        json = staticmethod(lambda: {"response": "A red square."})
    monkeypatch.setattr("httpx.post", lambda url, **k: sent.update(k["json"]) or R)
    monkeypatch.setattr("app.settings.get_settings", lambda: AppSettings(vision_model="some-vision"))
    assert images.describe(Image.new("RGB", (100, 100), "red")) == "A red square." and sent["model"] == "some-vision"
