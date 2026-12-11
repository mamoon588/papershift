"""Server side of the visual PDF editor. All coordinates are PDF points with the
origin at the top left of the page, the same units the browser overlay uses."""
import base64
import html
import io

import pymupdf
from PIL import Image

from converters import UserError

FONTS = {  # family -> (regular, bold, italic, bold italic)
    "sans": ("helv", "hebo", "heit", "hebi"),
    "serif": ("tiro", "tibo", "tiit", "tibi"),
    "mono": ("cour", "cobo", "coit", "cobi"),
}
CSS_FAMILY = {"sans": "sans-serif", "serif": "serif", "mono": "monospace"}


def prepare(source, target):
    """Bake page rotation into the content so browser and PDF coordinates match."""
    from converters import open_pdf
    doc = open_pdf(source)
    for page in doc:
        if page.rotation:
            page.remove_rotation()
    doc.save(target, garbage=1, deflate=True)
    return describe(doc)


def describe(doc):
    pages = []
    for page in doc:
        lines = []
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                spans = [s for s in line["spans"] if s["text"].strip()]
                # only horizontal text can be rewritten faithfully
                if not spans or abs(line["dir"][0] - 1) > 0.01:
                    continue
                main = max(spans, key=lambda s: len(s["text"]))
                name = main["font"].lower()
                family = ("mono" if main["flags"] & 8 or "courier" in name else
                          "serif" if main["flags"] & 4 or "times" in name else "sans")
                lines.append({
                    "bbox": [round(v, 2) for v in line["bbox"]],
                    "origin": [round(v, 2) for v in spans[0]["origin"]],
                    "text": "".join(s["text"] for s in line["spans"]).rstrip(),
                    "size": round(main["size"], 2),
                    "color": f"#{main['color']:06x}",
                    "font": family,
                    "bold": bool(main["flags"] & 16) or "bold" in name,
                    "italic": bool(main["flags"] & 2) or "italic" in name,
                })
        pages.append({"width": page.rect.width, "height": page.rect.height, "lines": lines})
    return pages


def _rgb(value):
    try:
        value = value.lstrip("#")
        return tuple(int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except (ValueError, AttributeError):
        return (0, 0, 0)


def _num(value, low=-20000, high=20000):
    number = float(value)
    if not low <= number <= high:  # also rejects NaN
        raise UserError("An item on the page has an invalid position or size.")
    return number


def _rect(o):
    x, y = _num(o["x"]), _num(o["y"])
    return pymupdf.Rect(x, y, x + _num(o["w"], 0), y + _num(o["h"], 0))


def _write_text(page, x, baseline, o):
    text = str(o.get("text", ""))[:5000]
    if not text.strip():
        return
    size = _num(o.get("size", 14), 4, 300)
    family = o.get("font") if o.get("font") in FONTS else "sans"
    color = _rgb(o.get("color", "#000000"))
    try:
        text.encode("latin-1")
    except UnicodeEncodeError:
        # Urdu, Arabic, curly quotes and so on need font fallback and shaping
        body = "<br>".join(html.escape(t) for t in text.split("\n"))
        css = (f"* {{font-family:{CSS_FAMILY[family]};font-size:{size}px;line-height:1.2;margin:0;"
               f"color:{o.get('color') if color != (0, 0, 0) else '#000000'};"
               f"font-weight:{'bold' if o.get('bold') else 'normal'};"
               f"font-style:{'italic' if o.get('italic') else 'normal'};}}")
        lines = text.count("\n") + 1
        box = pymupdf.Rect(x, baseline - size, max(page.rect.width - 4, x + 40),
                           baseline + size * 1.6 * lines)
        page.insert_htmlbox(box, body, css=css)
        return
    font = FONTS[family][bool(o.get("bold")) + 2 * bool(o.get("italic"))]
    for i, line in enumerate(text.split("\n")):
        page.insert_text((x, baseline + i * size * 1.2), line, fontsize=size, fontname=font, color=color)


def _image_bytes(data_url):
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
        img = Image.open(io.BytesIO(raw))
        img.load()
    except Exception:
        raise UserError("One of the inserted images could not be read.")
    out = io.BytesIO()
    img.convert("RGBA").save(out, "PNG")
    return out.getvalue()


def _apply_to_page(page, objects):
    replaced = [o for o in objects if o.get("type") == "replace"]
    erased = [o for o in objects if o.get("type") == "erase"]
    # 1. rewritten lines: remove the old text only, keeping backgrounds and lines
    if replaced:
        for o in replaced:
            x0, y0, x1, y1 = (_num(v) for v in o["bbox"])
            trim = (y1 - y0) * 0.15  # avoid clipping the lines above and below
            page.add_redact_annot(pymupdf.Rect(x0, y0 + trim, x1, y1 - trim), fill=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    # 2. erase: permanently remove whatever is under the box
    if erased:
        for o in erased:
            page.add_redact_annot(_rect(o), fill=(1, 1, 1))
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS)
    # 3. new content, in the order it was added
    for o in objects:
        kind = o.get("type")
        if kind == "replace":
            _write_text(page, _num(o["origin"][0]), _num(o["origin"][1]), o)
        elif kind == "text":
            _write_text(page, _num(o["x"]), _num(o["y"]), o)
        elif kind == "highlight":
            page.draw_rect(_rect(o), color=None, fill=_rgb(o.get("color")), fill_opacity=0.35)
        elif kind == "box":
            page.draw_rect(_rect(o), color=_rgb(o.get("color")), width=_num(o.get("width", 2), 0.2, 40))
        elif kind == "image":
            page.insert_image(_rect(o), stream=_image_bytes(o.get("data", "")), keep_proportion=False)
        elif kind == "ink":
            points = [pymupdf.Point(_num(a), _num(b)) for a, b in o.get("points", [])[:5000]]
            if len(points) > 1:
                shape = page.new_shape()
                shape.draw_polyline(points)
                shape.finish(color=_rgb(o.get("color")), width=_num(o.get("width", 2), 0.2, 40),
                             closePath=False, lineCap=1, lineJoin=1)
                shape.commit()


def save(working_pdf, target, payload):
    doc = pymupdf.open(working_pdf)
    try:
        order = [int(i) for i in payload.get("order", range(doc.page_count))]
        if not order or len(set(order)) != len(order) or any(i < 0 or i >= doc.page_count for i in order):
            raise UserError("The page order is not valid.")
        by_page = {}
        for o in payload.get("objects", [])[:2000]:
            by_page.setdefault(int(o["page"]), []).append(o)
        for index, objects in by_page.items():
            if index in order:
                _apply_to_page(doc[index], objects)
        doc.select(order)
        doc.save(target, garbage=3, deflate=True)
    except (KeyError, TypeError, ValueError, IndexError):
        raise UserError("The edits could not be applied. Reload the file and try again.")
