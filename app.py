"""PaperShift: file conversion and PDF editing in the browser."""
import io
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path

import pymupdf
from flask import Flask, abort, jsonify, request, send_file
from werkzeug.exceptions import RequestEntityTooLarge

import converters as c
import editor

MAX_MB = int(os.environ.get("PAPERSHIFT_MAX_MB", "50"))
SESSIONS = Path(tempfile.gettempdir()) / "papershift-sessions"
SESSION_SECONDS = 60 * 60

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = MAX_MB * 1024 * 1024
app.config["MAX_FORM_MEMORY_SIZE"] = MAX_MB * 1024 * 1024


def tool(tid, name, summary, group, source, target, accept, fn, multiple=False, minimum=1, options=()):
    return {"id": tid, "name": name, "summary": summary, "group": group, "from": source,
            "to": target, "accept": accept.split(), "fn": fn, "multiple": multiple,
            "min": minimum, "options": list(options)}


def choice(name, label, *values):
    return {"name": name, "label": label, "type": "select", "values": values}


PAGES = {"name": "pages", "label": "Pages (leave empty for all)", "type": "text", "placeholder": "1-3, 5"}
IMG = ".jpg .jpeg .png"

TOOLS = [
    tool("word-to-pdf", "Word to PDF", "Turn documents into PDFs that look the same everywhere.",
         "To PDF", "DOCX", "PDF", ".doc .docx .odt .rtf", c.office_to_pdf, multiple=True),
    tool("excel-to-pdf", "Excel to PDF", "Make spreadsheets easy to share and print.",
         "To PDF", "XLSX", "PDF", ".xls .xlsx .ods .csv", c.office_to_pdf, multiple=True,
         options=[{"name": "fit_width", "label": "Fit each sheet to one page wide", "type": "checkbox",
                   "default": True}]),
    tool("ppt-to-pdf", "PowerPoint to PDF", "Save slide decks as PDF handouts.",
         "To PDF", "PPTX", "PDF", ".ppt .pptx .odp", c.office_to_pdf, multiple=True),
    tool("images-to-pdf", "Images to PDF", "Combine photos or scans into one PDF.",
         "To PDF", "JPG", "PDF", IMG, c.images_to_pdf, multiple=True,
         options=[choice("page_size", "Page size", ["fit", "Same as image"], ["a4", "A4 with margins"])]),
    tool("pdf-to-word", "PDF to Word", "Get an editable DOCX back from a PDF.",
         "From PDF", "PDF", "DOCX", ".pdf", c.pdf_to_word),
    tool("pdf-to-excel", "PDF to Excel", "Pull tables into spreadsheet cells.",
         "From PDF", "PDF", "XLSX", ".pdf", c.pdf_to_excel),
    tool("pdf-to-ppt", "PDF to PowerPoint", "One slide per page, with page text in the notes.",
         "From PDF", "PDF", "PPTX", ".pdf", c.pdf_to_powerpoint),
    tool("pdf-to-jpg", "PDF to images", "Export every page as a picture.",
         "From PDF", "PDF", "JPG", ".pdf", c.pdf_to_images,
         options=[choice("format", "Format", ["jpg", "JPG"], ["png", "PNG"]),
                  choice("dpi", "Quality", ["150", "Standard (150 dpi)"], ["96", "Small (96 dpi)"],
                         ["300", "Print (300 dpi)"])]),
    tool("jpg-to-png", "JPG to PNG", "Convert photos to lossless PNG.",
         "Images", "JPG", "PNG", ".jpg .jpeg", c.jpg_to_png, multiple=True),
    tool("png-to-jpg", "PNG to JPG", "Shrink PNGs into small JPGs.",
         "Images", "PNG", "JPG", ".png", c.png_to_jpg, multiple=True,
         options=[{"name": "quality", "label": "JPG quality", "type": "range", "min": 10, "max": 100,
                   "default": 90}]),
    tool("edit-pdf", "Edit PDF", "Change text, add notes, images and signatures, reorder pages.",
         "Edit PDF", "PDF", "PDF", ".pdf", None),
    tool("merge-pdf", "Merge PDF", "Join several PDFs in the order you choose.",
         "Edit PDF", "PDFs", "PDF", ".pdf", c.merge_pdf, multiple=True, minimum=2),
    tool("split-pdf", "Split PDF", "Extract a page range or save pages separately.",
         "Edit PDF", "PDF", "PDF", ".pdf", c.split_pdf,
         options=[PAGES, choice("mode", "Output", ["range", "One PDF with those pages"],
                                ["each", "A separate PDF per page"])]),
    tool("rotate-pdf", "Rotate PDF", "Fix sideways or upside-down pages.",
         "Edit PDF", "PDF", "PDF", ".pdf", c.rotate_pdf,
         options=[choice("angle", "Turn", ["90", "90° clockwise"], ["270", "90° anticlockwise"],
                         ["180", "180°"]), PAGES]),
    tool("compress-pdf", "Compress PDF", "Make a PDF smaller for email and uploads.",
         "Edit PDF", "PDF", "PDF", ".pdf", c.compress_pdf,
         options=[choice("level", "Compression", ["medium", "Balanced"], ["light", "Light, best quality"],
                         ["strong", "Strong, smallest file"])]),
    tool("watermark-pdf", "Watermark PDF", "Stamp text diagonally across every page.",
         "Edit PDF", "PDF", "PDF", ".pdf", c.watermark_pdf,
         options=[{"name": "text", "label": "Watermark text", "type": "text", "placeholder": "CONFIDENTIAL"},
                  {"name": "opacity", "label": "Opacity %", "type": "range", "min": 5, "max": 100,
                   "default": 25}]),
    tool("page-numbers", "Page numbers", "Number the bottom of every page.",
         "Edit PDF", "PDF", "PDF", ".pdf", c.number_pages,
         options=[choice("position", "Position", ["center", "Bottom centre"], ["right", "Bottom right"],
                         ["left", "Bottom left"]),
                  {"name": "start", "label": "Start at", "type": "number", "default": 1}]),
]
BY_ID = {t["id"]: t for t in TOOLS}


def safe_stem(name):
    """Keep the person's file name (any language) without path or control characters."""
    stem = Path(name.replace("\\", "/").split("/")[-1]).stem
    stem = re.sub(r'[^\w \-.()]+', "_", stem).strip(" .")[:80]
    return stem or "file"


def store(upload, folder, accept):
    ext = Path(upload.filename or "").suffix.lower()
    if ext not in accept:
        raise c.UserError(f"'{upload.filename}' is not supported here. Allowed: {', '.join(accept)}.")
    path = c.unique(folder, safe_stem(upload.filename) + ext)
    upload.save(path)
    if path.stat().st_size == 0:
        raise c.UserError(f"'{upload.filename}' is empty.")
    return path


def download(path):
    """Read into memory so the temporary folder can be removed straight away."""
    return send_file(io.BytesIO(path.read_bytes()), as_attachment=True, download_name=path.name)


@app.get("/")
def home():
    return app.send_static_file("index.html")


@app.get("/api/tools")
def tools():
    return jsonify(tools=[{k: v for k, v in t.items() if k != "fn"} for t in TOOLS], max_mb=MAX_MB)


@app.post("/api/convert/<tool_id>")
def convert(tool_id):
    spec = BY_ID.get(tool_id)
    if not spec or not spec["fn"]:
        abort(404)
    uploads = [f for f in request.files.getlist("files") if f.filename]
    if len(uploads) < spec["min"]:
        raise c.UserError(f"Add at least {spec['min']} file(s).")
    if len(uploads) > (30 if spec["multiple"] else 1):
        raise c.UserError("Too many files for this tool.")
    with tempfile.TemporaryDirectory() as work:
        in_dir, out_dir = Path(work, "in"), Path(work, "out")
        in_dir.mkdir()
        out_dir.mkdir()
        inputs = [store(f, in_dir, spec["accept"]) for f in uploads]
        return download(spec["fn"](inputs, out_dir, request.form.to_dict()))


# ---------- editor ----------

def sweep_sessions():
    SESSIONS.mkdir(exist_ok=True)
    for folder in SESSIONS.iterdir():
        if time.time() - folder.stat().st_mtime > SESSION_SECONDS:
            shutil.rmtree(folder, ignore_errors=True)


def session_dir(sid):
    folder = SESSIONS / sid
    if not re.fullmatch(r"[0-9a-f]{32}", sid) or not (folder / "doc.pdf").is_file():
        raise c.UserError("This editing session has expired. Open the file again.")
    os.utime(folder)
    return folder


@app.post("/api/editor")
def editor_open():
    upload = request.files.get("files")
    if not upload:
        raise c.UserError("Choose a PDF to edit.")
    sweep_sessions()
    sid = uuid.uuid4().hex
    folder = SESSIONS / sid
    folder.mkdir()
    try:
        source = store(upload, folder, [".pdf"])
        name = source.stem
        source = source.rename(folder / "source.pdf")
        pages = editor.prepare(source, folder / "doc.pdf")
        source.unlink()
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return jsonify(id=sid, name=name, pages=pages)


@app.get("/api/editor/<sid>/page/<int:number>.png")
def editor_page(sid, number):
    with pymupdf.open(session_dir(sid) / "doc.pdf") as doc:
        if number >= doc.page_count:
            abort(404)
        page = doc[number]
        width = min(1800, max(100, request.args.get("w", 1200, type=int)))
        zoom = min(width / page.rect.width, 3000 / page.rect.height)
        png = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")
    return send_file(io.BytesIO(png), mimetype="image/png", max_age=600)


@app.post("/api/editor/<sid>/save")
def editor_save(sid):
    folder = session_dir(sid)
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise c.UserError("No edits were received.")
    with tempfile.TemporaryDirectory() as work:
        name = safe_stem(str(payload.get("name") or "document")) + "-edited.pdf"
        target = Path(work, name)
        editor.save(folder / "doc.pdf", target, payload)
        return download(target)


# ---------- errors and headers ----------

@app.errorhandler(c.UserError)
def user_error(err):
    return jsonify(error=str(err)), 400


@app.errorhandler(RequestEntityTooLarge)
def too_large(_):
    return jsonify(error=f"That upload is over the {MAX_MB} MB limit."), 413


@app.errorhandler(500)
def server_error(_):
    return jsonify(error="Something went wrong while processing the file. It may be damaged."), 500


@app.after_request
def headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
    return resp


if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "5000")))
