"""Label model and rendering. All coordinates are printer dots (8 per mm)."""
import base64
import functools
import subprocess
import tempfile
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QImage, QImageReader,
                           QPainter, QPainterPath, QPen, QPolygonF, QTransform)

from . import printer
from .data import fill, has_counter

# (width, height) in mm as the roll feeds: width across the head.
SIZES = [(50, 80), (50, 30), (40, 30), (30, 20)]
FONT = "DejaVu Sans"
SHAPES = {"rect": "Rectangle", "rounded": "Rounded rectangle",
          "double": "Double frame", "dashed": "Dashed frame",
          "notched": "Cut corners", "ellipse": "Ellipse", "line": "Line"}
OFFICE = {".odt", ".docx", ".doc", ".rtf", ".ods", ".xlsx", ".odg", ".txt"}
ALIGN = {"left": Qt.AlignLeft, "center": Qt.AlignHCenter, "right": Qt.AlignRight}


def canvas_size(label):
    """Size in dots of the label as the user sees it."""
    w, h = (mm * printer.DOTS_PER_MM for mm in label["size"])
    return (h, w) if label["landscape"] else (w, h)


def safe_area(label):
    """Printable rectangle, with equal margins on opposite sides."""
    across = label["size"][0] * printer.DOTS_PER_MM
    mx, my = max(8, across - printer.HEAD_DOTS), 8
    if label["landscape"]:
        mx, my = my, mx
    w, h = canvas_size(label)
    return QRect(mx, my, w - 2 * mx, h - 2 * my)


def refit(label, old_area):
    """Move and scale elements after the size or orientation changed."""
    new = safe_area(label)
    sx = new.width() / old_area.width()
    sy = new.height() / old_area.height()
    for el in label["elements"]:
        el["x"] = round(new.x() + (el["x"] - old_area.x()) * sx)
        el["y"] = round(new.y() + (el["y"] - old_area.y()) * sy)
        el["w"] = max(16, round(el["w"] * sx))
        el["h"] = max(16, round(el["h"] * sy))


def png_b64(image):
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QBuffer.WriteOnly)
    image.save(buf, "PNG")
    return base64.b64encode(bytes(data)).decode()


def _fit_text(painter, rect, el, text):
    flags = int(ALIGN[el.get("align", "center")] | Qt.AlignVCenter
                | Qt.TextWordWrap)
    font = QFont(el.get("font", FONT))
    font.setBold(el.get("bold", False))
    font.setItalic(el.get("italic", False))
    font.setUnderline(el.get("underline", False))
    if el.get("invert"):
        painter.fillRect(rect, Qt.black)
        painter.setPen(QColor(Qt.white))
        rect = rect.adjusted(6, 2, -6, -2)
    lo, hi = 6, max(6, rect.height())
    while lo < hi:  # largest pixel size that still fits the box
        mid = (lo + hi + 1) // 2
        font.setPixelSize(mid)
        used = QFontMetrics(font).boundingRect(rect, flags, text)
        if used.width() <= rect.width() and used.height() <= rect.height():
            lo = mid
        else:
            hi = mid - 1
    font.setPixelSize(lo)
    painter.setFont(font)
    painter.drawText(rect, flags, text)


def _error(painter, rect, message):
    painter.drawRect(rect)
    _fit_text(painter, rect.adjusted(4, 4, -4, -4), {}, message)


def _draw_qr(painter, rect, text):
    import segno

    try:
        matrix = segno.make(text, micro=False).matrix
    except ValueError:
        return _error(painter, rect, "too long for QR")
    n = len(matrix)
    scale = min(rect.width(), rect.height()) // n
    if scale < 1:
        return _error(painter, rect, "QR box too small")
    left = rect.x() + (rect.width() - n * scale) // 2
    top = rect.y() + (rect.height() - n * scale) // 2
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            if dark:
                painter.fillRect(left + x * scale, top + y * scale,
                                 scale, scale, Qt.black)


def _draw_barcode(painter, rect, text):
    import barcode

    try:
        bars = barcode.get("code128", text).build()[0]
    except Exception:  # the library raises several unrelated types
        return _error(painter, rect, "can't encode barcode")
    scale = rect.width() // len(bars)
    if scale < 1:
        return _error(painter, rect, "barcode box too narrow")
    left = rect.x() + (rect.width() - len(bars) * scale) // 2
    caption = min(32, rect.height() // 4)
    for i, bit in enumerate(bars):
        if bit == "1":
            painter.fillRect(left + i * scale, rect.y(), scale,
                             rect.height() - caption, Qt.black)
    _fit_text(painter, QRect(rect.x(), rect.bottom() - caption + 1,
                             rect.width(), caption), {}, text)


@functools.lru_cache(maxsize=16)
def _decode(png):
    return QImage.fromData(base64.b64decode(png))


def _draw_shape(painter, rect, el):
    shape, t = el.get("shape", "rect"), el.get("thickness", 4)
    if shape == "line":
        if rect.width() >= rect.height():
            painter.fillRect(rect.x(), rect.y() + (rect.height() - t) // 2,
                             rect.width(), t, Qt.black)
        else:
            painter.fillRect(rect.x() + (rect.width() - t) // 2, rect.y(),
                             t, rect.height(), Qt.black)
        return
    filled = el.get("filled", False)
    pen = QPen(Qt.black, t, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin)
    if shape == "dashed":
        pen.setDashPattern([3, 2])
    painter.setPen(Qt.NoPen if filled else pen)
    painter.setBrush(Qt.black if filled else Qt.NoBrush)

    def outline(inset):
        r = QRectF(rect).adjusted(inset, inset, -inset, -inset)
        cut = min(r.width(), r.height()) * 0.08
        path = QPainterPath()
        if shape == "ellipse":
            path.addEllipse(r)
        elif shape == "rounded":
            path.addRoundedRect(r, cut * 1.3, cut * 1.3)
        elif shape == "notched":
            x0, y0, x1, y1 = r.left(), r.top(), r.right(), r.bottom()
            path.addPolygon(QPolygonF([
                QPointF(*p) for p in (
                    (x0 + cut, y0), (x1 - cut, y0), (x1, y0 + cut),
                    (x1, y1 - cut), (x1 - cut, y1), (x0 + cut, y1),
                    (x0, y1 - cut), (x0, y0 + cut))]))
            path.closeSubpath()
        else:
            path.addRect(r)
        painter.drawPath(path)

    outline(0 if filled else t / 2)
    if shape == "double" and not filled:
        outline(t * 2.5)


def _draw_image(painter, rect, el):
    image = _decode(el["png"])
    image = image.scaled(rect.size(), Qt.KeepAspectRatio,
                         Qt.SmoothTransformation)
    # Dots simulate grays in photos; a hard cut keeps documents and logos sharp.
    dither = Qt.DiffuseDither if el.get("photo") else (Qt.ThresholdDither
                                                      | Qt.AvoidDither)
    mono = image.convertToFormat(QImage.Format_Mono, Qt.MonoOnly | dither)
    painter.drawImage(rect.x() + (rect.width() - image.width()) // 2,
                      rect.y() + (rect.height() - image.height()) // 2, mono)


def draw_element(painter, el, row, number):
    painter.save()
    painter.setPen(QColor(Qt.black))
    rect = QRect(el["x"], el["y"], el["w"], el["h"])
    turn = el.get("rotate", 0)
    if turn:  # draw in an upright box, then turn it into place
        w, h = (el["h"], el["w"]) if turn in (90, 270) else (el["w"], el["h"])
        painter.translate(el["x"] + el["w"] / 2, el["y"] + el["h"] / 2)
        painter.rotate(turn)
        rect = QRect(-(w // 2), -(h // 2), w, h)
    if el["type"] == "image":
        _draw_image(painter, rect, el)
    elif el["type"] == "shape":
        _draw_shape(painter, rect, el)
    else:
        text = fill(el["value"], row, number)
        if text and el["type"] == "qr":
            _draw_qr(painter, rect, text)
        elif text and el["type"] == "barcode":
            _draw_barcode(painter, rect, text)
        elif text:
            _fit_text(painter, rect, el, text)
    painter.restore()


def render(label, row=None, number=1):
    """Draw the label as the user sees it, in grayscale."""
    image = QImage(*canvas_size(label), QImage.Format_Grayscale8)
    image.fill(Qt.white)
    painter = QPainter(image)
    for el in label["elements"]:
        draw_element(painter, el, row or {}, number)
    painter.end()
    return image


def print_job(label, row=None, copies=1, number=1, density=8):
    image = render(label, row, number)
    if label["landscape"]:
        image = image.transformed(QTransform().rotate(90))
    return printer.job(bytes(image.constBits()), image.bytesPerLine(),
                       image.width(), image.height(), copies, density)


def jobs(label, rows, copies=1, number=1):
    """One (row, number, copies) per thing to send."""
    if any(has_counter(e["value"]) for e in label["elements"]):
        # every printed label gets its own number
        return [(row, number + i, 1) for i, row in enumerate(
            row for row in rows for _ in range(copies))]
    return [(row, number, copies) for row in rows]


def print_seconds(label, copies):
    """Rough time the printer needs, so Bluetooth is not closed too early."""
    return copies * (label["size"][1] / 50 + 0.7)


def ink_bounds(label, el, row=None):
    """The rectangle actually covered in black: what alignment works with."""
    image = render({**label, "elements": [el]}, row)
    return dark_bounds(image) or QRect(el["x"], el["y"], el["w"], el["h"])


def dark_bounds(image):
    """Smallest rectangle holding every non-white pixel, or None."""
    gray = image.convertToFormat(QImage.Format_Grayscale8)
    stride, w = gray.bytesPerLine(), gray.width()
    data = bytes(gray.constBits())
    left, right, top, bottom = w, -1, None, -1
    for y in range(gray.height()):
        row = data[y * stride:y * stride + w]
        if min(row) >= 250:
            continue
        top = y if top is None else top
        bottom = y
        left = min(left, next(i for i, v in enumerate(row) if v < 250))
        right = max(right, w - 1 - next(
            i for i, v in enumerate(reversed(row)) if v < 250))
    if top is None:
        return None
    return QRect(left, top, right - left + 1, bottom - top + 1)


def crop_white(image):
    """Trim the blank margins of a document page."""
    bounds = dark_bounds(image)
    return image.copy(bounds) if bounds else image


def page_count(path):
    from PySide6.QtPdf import QPdfDocument

    doc = QPdfDocument()
    doc.load(str(path))
    return doc.pageCount()


def office_to_pdf(path, outdir):
    """Convert with LibreOffice; a private profile avoids clashing with an open one."""
    subprocess.run(
        ["soffice", f"-env:UserInstallation=file://{outdir}/profile",
         "--headless", "--convert-to", "pdf", "--outdir", outdir, str(path)],
        check=True, capture_output=True, timeout=120)
    return Path(outdir) / (Path(path).stem + ".pdf")


def load_picture(path, page=0):
    """Image or PDF page -> QImage on white, margins trimmed."""
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        from PySide6.QtPdf import QPdfDocument

        doc = QPdfDocument()
        doc.load(str(path))
        points = doc.pagePointSize(page)
        if points.isEmpty():
            raise ValueError("could not read that PDF")
        scale = 2000 / max(points.width(), points.height())
        source = doc.render(page, QSize(round(points.width() * scale),
                                        round(points.height() * scale)))
    else:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        source = reader.read()
    if source.isNull():
        raise ValueError("could not read that file")
    flat = QImage(source.size(), QImage.Format_RGB32)
    flat.fill(Qt.white)
    painter = QPainter(flat)
    painter.drawImage(0, 0, source)
    painter.end()
    flat = crop_white(flat)
    if max(flat.width(), flat.height()) > 1280:
        flat = flat.scaled(1280, 1280, Qt.KeepAspectRatio,
                           Qt.SmoothTransformation)
    return flat


def load_document(path, page=0):
    path = Path(path)
    if path.suffix.lower() not in OFFICE:
        return load_picture(path, page)
    with tempfile.TemporaryDirectory() as tmp:
        return load_picture(office_to_pdf(path, tmp), page)
