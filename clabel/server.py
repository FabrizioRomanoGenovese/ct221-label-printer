"""MCP server: lets AI agents preview and print labels. Speaks over stdio."""
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Literal

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field
from PySide6.QtCore import QBuffer, QByteArray, QRect, QSettings, Qt
from PySide6.QtGui import QGuiApplication, QPainter

from . import __version__, history, printer, render
from .data import has_counter, load_table, placeholders

MANY = 10
DOTS = printer.DOTS_PER_MM
printing = threading.Lock()

server = MCPServer(
    "clabel", version=__version__,
    instructions="Make and print labels on a CLabel CT221B thermal printer "
    "(black and white only). Call preview_label and look at the picture before "
    "calling print_label: printing uses up real labels. To print something "
    "again, or a variation of it, call recent_labels first.")


class Element(BaseModel):
    """One item on the label. Positions and sizes are in millimetres."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["text", "qr", "barcode", "image", "shape"]
    value: str = Field("", description="Text, QR or barcode content, or for "
                       "an image the absolute path of a picture, PDF or office "
                       "document. {date}, {time}, {#}, {###} and {column} are "
                       "filled in.")
    x: float | None = None
    y: float | None = None
    w: float | None = Field(None, gt=0)
    h: float | None = Field(None, gt=0)
    align: Literal["left", "center", "right"] = "center"
    bold: bool = False
    italic: bool = False
    underline: bool = False
    invert: bool = Field(False, description="White text on black")
    font: str = render.FONT
    rotate: Literal[0, 90, 180, 270] = 0
    shape: Literal[tuple(render.SHAPES)] = "rect"
    thickness: int = Field(4, ge=1, le=40, description="Shape line, in dots "
                           "(8 per mm)")
    filled: bool = False
    photo: bool = Field(False, description="Dither grays, for photographs")
    page: int = Field(1, ge=1, description="Page of a PDF or document")


class Label(BaseModel):
    model_config = ConfigDict(extra="forbid")

    width_mm: int = Field(50, ge=15, le=60, description="Across the printer")
    length_mm: int = Field(80, ge=10, le=200, description="Along the roll")
    landscape: bool = Field(False, description="Design sideways: the layout is "
                            "length_mm wide and width_mm tall")
    elements: list[Element] = Field(
        min_length=1, description="Drawn in order. Leave out x/y/w/h to stack "
        "items top to bottom automatically; a shape without them frames the "
        "label. Text is sized to fill its box.")


def _layout(spec):
    """Spec -> the label dictionary the renderer and the app use."""
    label = {"size": [spec.width_mm, spec.length_mm],
             "landscape": spec.landscape, "elements": []}
    safe = render.safe_area(label)
    area, stack = QRect(safe), []
    for item in spec.elements:
        el = item.model_dump(exclude={"x", "y", "w", "h", "page"})
        if item.type == "image":
            path = Path(item.value).expanduser()
            if not path.is_file():
                raise ToolError(f"No such file: {item.value}")
            try:
                picture = render.load_document(path, item.page - 1)
            except Exception as e:  # many ways a document can fail to convert
                raise ToolError(f"Could not load {item.value}: {e}") from e
            el["png"], el["value"] = render.png_b64(picture), ""
        box = [item.x, item.y, item.w, item.h]
        if any(v is not None for v in box):
            box = [None if v is None else round(v * DOTS) for v in box]
            el.update(zip("xywh", box))
        elif item.type == "shape" and item.shape != "line":
            el.update(zip("xywh", safe.getRect()))
            area = safe.adjusted(24, 24, -24, -24)  # keep content off the frame
        else:
            stack.append(el)
        label["elements"].append(el)

    for el in label["elements"]:  # parts of a box left out: use the whole area
        for key, value in zip("xywh", area.getRect()):
            if el.get(key) is None:
                el[key] = value

    lines = [el for el in stack if el["type"] == "shape"]
    weights = [0 if el["type"] == "shape" else
               2 if el["type"] in ("qr", "image") else 1 for el in stack]
    gap, line = 8, 16
    free = area.height() - line * len(lines) - gap * (len(stack) - 1)
    if stack and free < 16 * sum(weights):
        raise ToolError("Too many items to stack on this label.")
    top = area.y()
    for el, weight in zip(stack, weights):
        height = free * weight // sum(weights) if weight else line
        el.update(x=area.x(), y=top, w=area.width(), h=height)
        top += height + gap
    return label


def _rows(rows, data_file):
    if rows and data_file:
        raise ToolError("Give rows or data_file, not both.")
    if data_file:
        try:
            rows = load_table(Path(data_file).expanduser())[1]
        except Exception as e:  # corrupt files raise library-specific errors
            raise ToolError(f"Could not read {data_file}: {e}") from e
        if not rows:
            raise ToolError("The file needs a header row and a data row.")
    return rows or [{}]


def _source(label, recent, changes, rows, data_file):
    """The label and rows to use: a new one, or a recent one with new text."""
    if (label is None) == (recent is None):
        raise ToolError("Give either label or recent.")
    if label is not None:
        if changes:
            raise ToolError("changes only applies to a recent label.")
        return _layout(label), _rows(rows, data_file)
    entry = next((e for e in history.load() if e["id"] == recent), None)
    if entry is None:
        raise ToolError(f"No recent label {recent}; call recent_labels.")
    made = entry["label"]
    for number, value in (changes or {}).items():
        if not 1 <= number <= len(made["elements"]):
            raise ToolError(f"There is no element {number}.")
        el = made["elements"][number - 1]
        if el["type"] not in ("text", "qr", "barcode"):
            raise ToolError(f"Element {number} is a {el['type']}: only text, "
                            "QR and barcode content can be changed.")
        el["value"] = value
    given = rows or data_file
    return made, _rows(rows, data_file) if given else entry["rows"]


def _describe(entry):
    label, rows = entry["label"], entry["rows"]
    w, h = label["size"]
    head = (f"{entry['id']}  printed {entry['printed']}, {w}x{h} mm"
            f"{' landscape' if label['landscape'] else ''}, "
            f"copies {entry['copies']}")
    if rows != [{}]:
        head += f", {len(rows)} data row(s), first: {rows[0]}"
    if any(has_counter(e["value"]) for e in label["elements"]):
        head += f", numbering started at {entry['number']}"
    lines = [head]
    for i, el in enumerate(label["elements"], 1):
        what = el.get("shape", "rect") if el["type"] == "shape" \
            else "" if el["type"] == "image" else repr(el["value"])
        box = ", ".join(f"{k}={el[k] / DOTS:g}" for k in "xywh")
        lines.append(f"  {i}. {el['type']} {what}  [mm: {box}]")
    return "\n".join(lines)


@server.tool()
def recent_labels(search: str = "", limit: int = 10) -> str:
    """List recently printed labels, newest first, from the app and from agents.

    To reprint one, pass its id as recent to preview_label and print_label.
    changes replaces the content of numbered elements, e.g. {"2": "new date"}.
    search keeps labels whose text or data contains it.
    """
    wanted = search.casefold()
    found = [e for e in history.load() if wanted in " ".join(
        [el["value"] for el in e["label"]["elements"]]
        + [v for row in e["rows"] for v in row.values()]).casefold()]
    return "\n\n".join(map(_describe, found[:max(1, limit)])) \
        or "No recent labels."


def _unfilled(label, rows):
    used = set().union(*(placeholders(e["value"]) for e in label["elements"]))
    return sorted(used - set.intersection(*(set(r) for r in rows)))


def _warnings(label, rows):
    found = []
    if names := _unfilled(label, rows):
        found.append(f"No data for {', '.join(names)}; print_label will refuse "
                     "unless allow_unfilled is set.")
    safe = render.safe_area(label)
    for i, el in enumerate(label["elements"], 1):
        if not safe.contains(QRect(el["x"], el["y"], el["w"], el["h"])):
            found.append(f"Element {i} reaches outside the printable area.")
    if label["size"] != [50, 80]:
        found.append("Only 50x80 mm labels are tested; placement on other "
                     "sizes is not verified.")
    return found


def _as_printed(label, row, number):
    """The picture in pure black and white, without what the head can't reach."""
    image = render.render(label, row, number).convertToFormat(
        render.QImage.Format_Mono, Qt.MonoOnly | Qt.ThresholdDither)
    image = image.convertToFormat(render.QImage.Format_Grayscale8)
    lost = label["size"][0] * DOTS - printer.HEAD_DOTS
    if lost > 0:
        painter = QPainter(image)
        if label["landscape"]:  # the head's right edge is the design's top
            painter.fillRect(0, 0, image.width(), lost, Qt.white)
        else:
            painter.fillRect(printer.HEAD_DOTS, 0, lost, image.height(),
                             Qt.white)
        painter.end()
    return image


def _show(path):
    """Open the picture on the user's screen. Returns False if that failed."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        subprocess.Popen(["xdg-open", str(path)], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError:
        return False
    return True


@server.tool(structured_output=False)
def preview_label(label: Label | None = None,
                  recent: str | None = None,
                  changes: dict[int, str] | None = None,
                  rows: list[dict[str, str]] | None = None,
                  data_file: str | None = None, preview_row: int = 1,
                  start_number: int = 1, show: bool = True):
    """Render a label without printing it, as it will come out of the printer.

    Give label, or the id of a recent one (changes replaces element content).
    rows or data_file (CSV/.xlsx) give one label per row; preview_row picks
    which one to draw. show also opens the picture on the user's screen.
    """
    made, rows = _source(label, recent, changes, rows, data_file)
    if not 1 <= preview_row <= len(rows):
        raise ToolError(f"preview_row must be from 1 to {len(rows)}.")
    image = _as_printed(made, rows[preview_row - 1], start_number)
    folder = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    handle, path = tempfile.mkstemp(prefix="clabel-", suffix=".png",
                                    dir=folder)
    os.close(handle)
    if not image.save(path, "PNG"):
        raise ToolError(f"Could not save the preview to {path}.")
    notes = [f"Row {preview_row} of {len(rows)}. Saved as {path}."]
    if show:
        notes.append("Opened on the user's screen." if _show(path) else
                     "Could not open it on screen; give the user the path.")
    notes += _warnings(made, rows)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QBuffer.WriteOnly)
    image.save(buffer, "PNG")
    return [Image(data=bytes(data), format="png"), "\n".join(notes)]


@server.tool()
def print_label(label: Label | None = None, recent: str | None = None,
                changes: dict[int, str] | None = None,
                rows: list[dict[str, str]] | None = None,
                data_file: str | None = None, copies: int = 1,
                start_number: int = 1, density: int | None = None,
                allow_unfilled: bool = False,
                confirm_many: bool = False) -> str:
    """Print a label on the real printer. Preview it first with preview_label.

    Give label, or the id of a recent one (changes replaces element content).
    rows or data_file (CSV/.xlsx) print one label per row. density is 1 (light)
    to 15 (dark). More than 10 labels needs confirm_many, after the user agrees.
    """
    made, rows = _source(label, recent, changes, rows, data_file)
    if copies < 1:
        raise ToolError("copies must be at least 1.")
    if (names := _unfilled(made, rows)) and not allow_unfilled:
        raise ToolError(f"No data for {', '.join(names)}: they would print as "
                        "typed. Add rows, or set allow_unfilled.")
    total = copies * len(rows)
    if total > MANY and not confirm_many:
        raise ToolError(f"This prints {total} labels. Ask the user, then set "
                        "confirm_many.")
    settings = QSettings("clabel", "clabel")  # shared with the app
    mode = settings.value("mode", "auto")
    address = settings.value("address")
    if density is None:
        density = int(settings.value("density", 8))
    if not 1 <= density <= 15:
        raise ToolError("density must be from 1 to 15.")
    sent = 0
    with printing:
        try:
            if mode != "usb" and not address:
                address = printer.find_bluetooth(6)
                if address:
                    settings.setValue("address", address)
            with printer.connect(mode, address) as send:
                for row, number, n in render.jobs(made, rows, copies,
                                                  start_number):
                    send(render.print_job(made, row, n, number, density),
                         render.print_seconds(made, n))
                    sent += n
        except printer.PrinterError as e:
            raise ToolError(f"{e} ({sent} of {total} labels sent.)") from e
        finally:
            if sent:
                history.add(made, rows, copies, start_number)
    return f"Sent {total} label(s) to the printer."


def main():
    # Passed as arguments, not set in the environment: the picture viewer we
    # start must not inherit "offscreen".
    app = QGuiApplication(["clabel-mcp", "-platform", "offscreen"])
    server.run("stdio")
    del app


if __name__ == "__main__":
    main()
