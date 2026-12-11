"""Every conversion and PDF tool. Each takes input paths, an output folder and
an options dict, and returns the path of the single file to download."""
import io
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import openpyxl
import pdfplumber
import pymupdf
from PIL import Image, ImageOps
from pptx import Presentation
from pptx.util import Emu

MAX_PAGES = 500


class UserError(Exception):
    """A problem the person can fix; the message is shown in the browser."""


# ---------- helpers ----------

def open_pdf(path):
    try:
        doc = pymupdf.open(path, filetype="pdf")
    except Exception:
        raise UserError(f"{Path(path).name} is not a readable PDF.")
    if doc.needs_pass:
        raise UserError(f"{Path(path).name} is password protected. Remove the password first.")
    if doc.page_count == 0:
        raise UserError(f"{Path(path).name} has no pages.")
    if doc.page_count > MAX_PAGES:
        raise UserError(f"PDFs are limited to {MAX_PAGES} pages.")
    return doc


def parse_pages(spec, total):
    """'1-3, 5' -> [0, 1, 2, 4]. Empty means every page."""
    spec = (spec or "").strip()
    if not spec:
        return list(range(total))
    pages = []
    for part in spec.split(","):
        m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", part)
        if not m:
            raise UserError(f"Could not read the page list '{spec}'. Use something like 1-3, 5.")
        a, b = int(m[1]), int(m[2] or m[1])
        if not (1 <= a <= total and 1 <= b <= total):
            raise UserError(f"Pages must be between 1 and {total}.")
        step = 1 if b >= a else -1
        pages += range(a - 1, b - 1 + step, step)
        if len(pages) > MAX_PAGES:
            raise UserError("That page list is too long.")
    return pages


def unique(folder, name):
    path = Path(folder) / name
    n = 2
    while path.exists():
        path = Path(folder) / f"{Path(name).stem}-{n}{Path(name).suffix}"
        n += 1
    return path


def bundle(paths, out_dir, zip_name):
    """One file is returned as it is; several are zipped."""
    if len(paths) == 1:
        return paths[0]
    target = unique(out_dir, zip_name)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for p in paths:
            z.write(p, p.name)
    return target


# ---------- Office -> PDF (LibreOffice) ----------

def find_soffice():
    candidates = [
        os.environ.get("SOFFICE_PATH"),
        shutil.which("soffice"),
        shutil.which("libreoffice"),
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ]
    return next((c for c in candidates if c and os.path.isfile(c)), None)


def _fit_sheets_to_width(path, work_dir):
    """Stop wide spreadsheets from being sliced across several PDF pages."""
    if path.suffix.lower() != ".xlsx":
        return path
    try:
        with zipfile.ZipFile(path) as z:
            # openpyxl can drop drawings when saving, so leave such files alone
            if any(n.startswith(("xl/media", "xl/charts", "xl/drawings")) for n in z.namelist()):
                return path
        wb = openpyxl.load_workbook(path)
        for ws in wb.worksheets:
            ws.sheet_properties.pageSetUpPr.fitToPage = True
            ws.page_setup.fitToWidth = 1
            ws.page_setup.fitToHeight = 0
        folder = Path(tempfile.mkdtemp(dir=work_dir))
        wb.save(folder / path.name)
        return folder / path.name
    except Exception:
        return path


def office_to_pdf(inputs, out_dir, opts):
    soffice = find_soffice()
    if not soffice:
        raise UserError("LibreOffice is not installed on the server. Install it to convert Office files.")
    results = []
    for src in inputs:
        with tempfile.TemporaryDirectory() as work:
            if opts.get("fit_width"):
                prepared = _fit_sheets_to_width(src, work)
            else:
                prepared = src
            # a private profile lets several conversions run at the same time
            profile = (Path(work) / "profile").as_uri()
            made = Path(work) / "out"
            try:
                subprocess.run(
                    [soffice, f"-env:UserInstallation={profile}", "--headless", "--norestore",
                     "--convert-to", "pdf", "--outdir", str(made), str(prepared)],
                    check=True, capture_output=True, timeout=180)
            except subprocess.TimeoutExpired:
                raise UserError(f"{src.name} took too long to convert.")
            except subprocess.CalledProcessError:
                raise UserError(f"{src.name} could not be converted. Is the file damaged?")
            pdf = made / f"{prepared.stem}.pdf"
            if not pdf.exists():
                raise UserError(f"{src.name} could not be converted. Is the file damaged?")
            target = unique(out_dir, f"{src.stem}.pdf")
            shutil.move(pdf, target)
            results.append(target)
    return bundle(results, out_dir, "converted-pdfs.zip")


# ---------- PDF -> Office ----------

def pdf_to_word(inputs, out_dir, opts):
    from pdf2docx import Converter
    src = inputs[0]
    doc = open_pdf(src)
    if not any(page.get_text().strip() for page in doc):
        raise UserError("This PDF has no selectable text (it looks scanned). OCR is not supported yet.")
    doc.close()
    target = unique(out_dir, f"{src.stem}.docx")
    conv = Converter(str(src))
    try:
        conv.convert(str(target))
    finally:
        conv.close()
    return target


_NUMBER = re.compile(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")


def _cell_value(text):
    text = (text or "").strip()
    if _NUMBER.fullmatch(text):
        digits = text.replace(",", "").lstrip("-")
        # keep IDs and phone numbers (leading zero, very long) as text
        if not (len(digits) > 1 and digits[0] == "0" and digits[1] != ".") and len(digits) <= 15:
            number = float(text.replace(",", ""))
            return int(number) if "." not in text else number
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)


def _fill_sheet(ws, rows):
    widths = {}
    for r, row in enumerate(rows, 1):
        for c, raw in enumerate(row, 1):
            value = _cell_value(raw)
            cell = ws.cell(r, c, value)
            if isinstance(value, str):
                cell.data_type = "s"  # never treat PDF text as a formula
            widths[c] = max(widths.get(c, 8), min(len(str(value)) + 2, 50))
    for c, width in widths.items():
        ws.column_dimensions[openpyxl.utils.get_column_letter(c)].width = width


def pdf_to_excel(inputs, out_dir, opts):
    src = inputs[0]
    open_pdf(src).close()
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    with pdfplumber.open(src) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            tables = page.extract_tables()
            if tables:
                for i, table in enumerate(tables, 1):
                    name = f"Page {number}" + (f" ({i})" if len(tables) > 1 else "")
                    _fill_sheet(wb.create_sheet(name), table)
            else:
                text = page.extract_text(layout=True) or ""
                rows = [re.split(r"\s{2,}", ln.strip()) for ln in text.splitlines() if ln.strip()]
                if rows:
                    _fill_sheet(wb.create_sheet(f"Page {number}"), rows)
    if not wb.sheetnames:
        raise UserError("No text or tables were found. Scanned PDFs are not supported yet.")
    target = unique(out_dir, f"{src.stem}.xlsx")
    wb.save(target)
    return target


def pdf_to_powerpoint(inputs, out_dir, opts):
    """One slide per page. Each page is placed as a sharp picture so the layout
    is exact, and its text is copied into the speaker notes."""
    src = inputs[0]
    doc = open_pdf(src)
    deck = Presentation()
    first = doc[0].rect
    # slide sides must stay within PowerPoint's 1in..56in limits
    scale = min(1.0, 4000 / max(first.width, first.height))
    deck.slide_width = Emu(max(914400, int(first.width * scale * 12700)))
    deck.slide_height = Emu(max(914400, int(first.height * scale * 12700)))
    for page in doc:
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        zoom = min(2.0, 2400 / max(page.rect.width, page.rect.height))
        png = io.BytesIO(page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png"))
        ratio = min(deck.slide_width / page.rect.width, deck.slide_height / page.rect.height)
        w, h = int(page.rect.width * ratio), int(page.rect.height * ratio)
        slide.shapes.add_picture(png, (deck.slide_width - w) // 2, (deck.slide_height - h) // 2, w, h)
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", page.get_text()).strip()
        if text:
            slide.notes_slide.notes_text_frame.text = text
    target = unique(out_dir, f"{src.stem}.pptx")
    deck.save(target)
    return target


# ---------- images ----------

def _load_image(path):
    try:
        img = Image.open(path)
        img.load()
    except Exception:
        raise UserError(f"{path.name} is not a readable image.")
    return ImageOps.exif_transpose(img)


def _flatten(img):
    """JPG has no transparency, so put transparent areas on white."""
    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
        rgba = img.convert("RGBA")
        base = Image.new("RGB", rgba.size, "white")
        base.paste(rgba, mask=rgba.getchannel("A"))
        return base
    return img.convert("RGB")


def jpg_to_png(inputs, out_dir, opts):
    results = []
    for src in inputs:
        img = _load_image(src)
        if img.mode == "CMYK":
            img = img.convert("RGB")
        target = unique(out_dir, f"{src.stem}.png")
        img.save(target, "PNG", optimize=True)
        results.append(target)
    return bundle(results, out_dir, "png-images.zip")


def png_to_jpg(inputs, out_dir, opts):
    quality = min(100, max(10, int(opts.get("quality") or 90)))
    results = []
    for src in inputs:
        target = unique(out_dir, f"{src.stem}.jpg")
        _flatten(_load_image(src)).save(target, "JPEG", quality=quality)
        results.append(target)
    return bundle(results, out_dir, "jpg-images.zip")


def images_to_pdf(inputs, out_dir, opts):
    doc = pymupdf.open()
    for src in inputs:
        img = _flatten(_load_image(src))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=92)
        if opts.get("page_size") == "a4":
            wide = img.width > img.height
            w, h = (842, 595) if wide else (595, 842)
            page = doc.new_page(width=w, height=h)
            box = pymupdf.Rect(24, 24, w - 24, h - 24)
        else:
            w, h = img.width * 0.75, img.height * 0.75
            page = doc.new_page(width=w, height=h)
            box = page.rect
        page.insert_image(box, stream=buf.getvalue())
    target = unique(out_dir, f"{inputs[0].stem}.pdf" if len(inputs) == 1 else "images.pdf")
    doc.save(target, garbage=3, deflate=True)
    return target


def pdf_to_images(inputs, out_dir, opts):
    src = inputs[0]
    doc = open_pdf(src)
    fmt = "png" if opts.get("format") == "png" else "jpg"
    dpi = int(opts.get("dpi") or 150)
    dpi = dpi if dpi in (96, 150, 300) else 150
    results = []
    for i, page in enumerate(doc, 1):
        zoom = min(dpi / 72, 6000 / max(page.rect.width, page.rect.height))
        target = unique(out_dir, f"{src.stem}-page-{i}.{fmt}")
        page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).save(str(target))
        results.append(target)
    return bundle(results, out_dir, f"{src.stem}-images.zip")


# ---------- PDF tools ----------

def merge_pdf(inputs, out_dir, opts):
    merged = pymupdf.open()
    for src in inputs:
        merged.insert_pdf(open_pdf(src))
        if merged.page_count > MAX_PAGES:
            raise UserError(f"The merged PDF would pass {MAX_PAGES} pages.")
    target = unique(out_dir, "merged.pdf")
    merged.save(target, garbage=3, deflate=True)
    return target


def split_pdf(inputs, out_dir, opts):
    src = inputs[0]
    doc = open_pdf(src)
    pages = parse_pages(opts.get("pages"), doc.page_count)
    if opts.get("mode") == "each":
        results = []
        for i in pages:
            one = pymupdf.open()
            one.insert_pdf(doc, from_page=i, to_page=i)
            target = unique(out_dir, f"{src.stem}-page-{i + 1}.pdf")
            one.save(target, garbage=3, deflate=True)
            results.append(target)
        return bundle(results, out_dir, f"{src.stem}-split.zip")
    doc.select(pages)
    target = unique(out_dir, f"{src.stem}-extract.pdf")
    doc.save(target, garbage=3, deflate=True)
    return target


def rotate_pdf(inputs, out_dir, opts):
    src = inputs[0]
    doc = open_pdf(src)
    angle = int(opts.get("angle") or 90)
    if angle not in (90, 180, 270):
        raise UserError("Rotation must be 90, 180 or 270 degrees.")
    for i in set(parse_pages(opts.get("pages"), doc.page_count)):
        doc[i].set_rotation((doc[i].rotation + angle) % 360)
    target = unique(out_dir, f"{src.stem}-rotated.pdf")
    doc.save(target, garbage=3, deflate=True)
    return target


def compress_pdf(inputs, out_dir, opts):
    src = inputs[0]
    doc = open_pdf(src)
    dpi, quality = {"light": (200, 85), "strong": (96, 55)}.get(opts.get("level"), (144, 72))
    doc.rewrite_images(dpi_threshold=dpi + 10, dpi_target=dpi, quality=quality)
    doc.subset_fonts()
    target = unique(out_dir, f"{src.stem}-compressed.pdf")
    doc.save(target, garbage=4, deflate=True, clean=True, use_objstms=1)
    if target.stat().st_size >= src.stat().st_size:
        shutil.copyfile(src, target)  # never hand back a bigger file
    return target


def watermark_pdf(inputs, out_dir, opts):
    src = inputs[0]
    doc = open_pdf(src)
    text = (opts.get("text") or "").strip()[:80]
    if not text:
        raise UserError("Type the watermark text first.")
    try:
        text.encode("latin-1")
    except UnicodeEncodeError:
        raise UserError("The watermark supports English and other Latin letters only.")
    opacity = min(100, max(5, int(opts.get("opacity") or 25))) / 100
    for page in doc:
        page.remove_rotation()
        r = page.rect
        font = pymupdf.Font("helv")
        size = min(96, r.width * 0.9 / max(font.text_length(text, 1), 0.1))
        centre = pymupdf.Point(r.width / 2, r.height / 2)
        start = pymupdf.Point(centre.x - font.text_length(text, size) / 2, centre.y + size / 3)
        writer = pymupdf.TextWriter(r, opacity=opacity, color=(0.35, 0.35, 0.4))
        writer.append(start, text, font=font, fontsize=size)
        writer.write_text(page, morph=(centre, pymupdf.Matrix(35)))
    target = unique(out_dir, f"{src.stem}-watermarked.pdf")
    doc.save(target, garbage=3, deflate=True)
    return target


def number_pages(inputs, out_dir, opts):
    src = inputs[0]
    doc = open_pdf(src)
    start = int(opts.get("start") or 1)
    for i, page in enumerate(doc):
        page.remove_rotation()
        label = str(start + i)
        width = pymupdf.get_text_length(label, "helv", 11)
        x = {"left": 36, "right": page.rect.width - 36 - width}.get(
            opts.get("position"), (page.rect.width - width) / 2)
        page.insert_text((x, page.rect.height - 24), label, fontsize=11, fontname="helv")
    target = unique(out_dir, f"{src.stem}-numbered.pdf")
    doc.save(target, garbage=3, deflate=True)
    return target
