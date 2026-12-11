import base64
import io
import sys
import zipfile
from pathlib import Path

import openpyxl
import pymupdf
import pytest
from docx import Document
from PIL import Image
from pptx import Presentation

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as webapp  # noqa: E402
import converters  # noqa: E402

client = webapp.app.test_client()
needs_office = pytest.mark.skipif(not converters.find_soffice(), reason="LibreOffice not installed")


def saved(obj, method="save"):
    buf = io.BytesIO()
    getattr(obj, method)(buf)
    return buf.getvalue()


def make_pdf(pages=3):
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page()
        page.insert_text((72, 80), f"Report page {i + 1}", fontsize=18)
        for r, row in enumerate([["Item", "Qty", "Code"], ["Pen", "12", "007"], ["Book", "1,500", "=1+1"]]):
            for col, value in enumerate(row):
                box = pymupdf.Rect(72 + col * 120, 120 + r * 24, 192 + col * 120, 144 + r * 24)
                page.draw_rect(box)
                page.insert_text((box.x0 + 4, box.y1 - 7), value, fontsize=11)
    return doc.tobytes()


def make_image(fmt, mode="RGB"):
    buf = io.BytesIO()
    Image.new(mode, (120, 80), (200, 30, 30, 0) if mode == "RGBA" else (200, 30, 30)).save(buf, fmt)
    return buf.getvalue()


def run(tool, files, **options):
    data = {"files": [(io.BytesIO(body), name) for name, body in files], **options}
    return client.post(f"/api/convert/{tool}", data=data, content_type="multipart/form-data")


def ok(response):
    assert response.status_code == 200, response.get_json()
    return response.data


def pdf_text(data):
    return "".join(p.get_text() for p in pymupdf.open(stream=data))


@needs_office
def test_word_to_pdf():
    doc = Document()
    doc.add_paragraph("Hello from Word")
    assert "Hello from Word" in pdf_text(ok(run("word-to-pdf", [("a.docx", saved(doc))])))


@needs_office
def test_excel_to_pdf_fits_wide_sheet():
    wb = openpyxl.Workbook()
    wb.active.append([f"Column heading {i}" for i in range(14)])
    out = ok(run("excel-to-pdf", [("a.xlsx", saved(wb))], fit_width="1"))
    assert pymupdf.open(stream=out).page_count == 1
    assert "Column heading 13" in pdf_text(out)


@needs_office
def test_powerpoint_to_pdf():
    deck = Presentation()
    deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text = "Quarterly review"
    assert "Quarterly review" in pdf_text(ok(run("ppt-to-pdf", [("a.pptx", saved(deck))])))


def test_pdf_to_word():
    out = ok(run("pdf-to-word", [("r.pdf", make_pdf(1))]))
    doc = Document(io.BytesIO(out))
    text = " ".join(p.text for p in doc.paragraphs)
    assert "Report page 1" in text


def test_pdf_to_excel_keeps_types_safe():
    wb = openpyxl.load_workbook(io.BytesIO(ok(run("pdf-to-excel", [("r.pdf", make_pdf(2))]))))
    assert wb.sheetnames == ["Page 1", "Page 2"]
    ws = wb.active
    assert ws["B2"].value == 12 and ws["B3"].value == 1500
    assert ws["C2"].value == "007"
    assert ws["C3"].data_type == "s"  # not a live formula


def test_pdf_to_powerpoint():
    deck = Presentation(io.BytesIO(ok(run("pdf-to-ppt", [("r.pdf", make_pdf(3))]))))
    assert len(deck.slides) == 3


def test_image_conversions():
    assert Image.open(io.BytesIO(ok(run("jpg-to-png", [("a.jpg", make_image("JPEG"))])))).format == "PNG"
    jpg = Image.open(io.BytesIO(ok(run("png-to-jpg", [("a.png", make_image("PNG", "RGBA"))], quality="80"))))
    assert jpg.format == "JPEG" and min(jpg.getpixel((5, 5))) > 245  # transparency became white
    two = ok(run("jpg-to-png", [("a.jpg", make_image("JPEG")), ("a.jpg", make_image("JPEG"))]))
    assert len(zipfile.ZipFile(io.BytesIO(two)).namelist()) == 2
    pdf = ok(run("images-to-pdf", [("a.jpg", make_image("JPEG")), ("b.png", make_image("PNG"))], page_size="a4"))
    assert pymupdf.open(stream=pdf).page_count == 2
    pics = ok(run("pdf-to-jpg", [("r.pdf", make_pdf(2))], format="jpg", dpi="96"))
    assert len(zipfile.ZipFile(io.BytesIO(pics)).namelist()) == 2


def test_pdf_tools():
    pdf = make_pdf(3)
    assert pymupdf.open(stream=ok(run("merge-pdf", [("a.pdf", pdf), ("b.pdf", pdf)]))).page_count == 6
    assert pymupdf.open(stream=ok(run("split-pdf", [("a.pdf", pdf)], pages="2-3"))).page_count == 2
    each = ok(run("split-pdf", [("a.pdf", pdf)], mode="each"))
    assert len(zipfile.ZipFile(io.BytesIO(each)).namelist()) == 3
    assert pymupdf.open(stream=ok(run("rotate-pdf", [("a.pdf", pdf)], angle="90")))[0].rotation == 90
    assert len(ok(run("compress-pdf", [("a.pdf", pdf)]))) <= len(pdf)
    assert "DRAFT" in pdf_text(ok(run("watermark-pdf", [("a.pdf", pdf)], text="DRAFT")))
    assert "41" in pdf_text(ok(run("page-numbers", [("a.pdf", pdf)], start="41")))


def test_editor_edits_erases_and_reorders():
    opened = client.post("/api/editor", data={"files": (io.BytesIO(make_pdf(3)), "doc.pdf")}).get_json()
    sid = opened["id"]
    line = next(ln for ln in opened["pages"][0]["lines"] if ln["text"] == "Report page 1")
    assert client.get(f"/api/editor/{sid}/page/0.png").mimetype == "image/png"
    pixel = "data:image/png;base64," + base64.b64encode(make_image("PNG")).decode()
    objects = [
        {**line, "type": "replace", "page": 0, "text": "Final report"},
        {"type": "erase", "page": 0, "x": 70, "y": 140, "w": 120, "h": 30},
        {"type": "text", "page": 0, "x": 72, "y": 300, "text": "Approved – سلام", "size": 16},
        {"type": "image", "page": 0, "x": 72, "y": 400, "w": 60, "h": 40, "data": pixel},
        {"type": "ink", "page": 0, "points": [[10, 10], [60, 60]], "color": "#112233", "width": 2},
        {"type": "highlight", "page": 0, "x": 72, "y": 60, "w": 100, "h": 20, "color": "#ffd400"},
        {"type": "box", "page": 0, "x": 72, "y": 460, "w": 100, "h": 20, "color": "#000000"},
    ]
    res = client.post(f"/api/editor/{sid}/save", json={"name": "doc", "order": [2, 0], "objects": objects})
    out = pymupdf.open(stream=ok(res))
    assert out.page_count == 2
    text = out[1].get_text()
    assert "Final report" in text and "Report page 1" not in text
    assert "Pen" not in text and "Book" in text
    assert "Approved" in text and len(out[1].get_images()) == 1


@pytest.mark.parametrize("tool,name,body,message", [
    ("pdf-to-word", "a.txt", b"x", "not supported"),
    ("pdf-to-word", "a.pdf", b"not a pdf", "not a readable PDF"),
    ("jpg-to-png", "a.jpg", b"junk", "not a readable image"),
    ("split-pdf", "a.pdf", None, "between 1 and 3"),
])
def test_friendly_errors(tool, name, body, message):
    response = run(tool, [(name, body or make_pdf())], pages="9")
    assert response.status_code == 400 and message in response.get_json()["error"]


def test_bad_session_is_rejected():
    assert client.post("/api/editor/..%2F..%2Fetc/save", json={}).status_code in (400, 404, 405)
    assert client.get("/api/editor/abc/page/0.png").status_code == 400
