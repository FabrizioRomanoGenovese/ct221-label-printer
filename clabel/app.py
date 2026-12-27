"""The window."""
import json
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QRect, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import (QAction, QActionGroup, QFont, QIcon, QKeySequence,
                           QPainter, QPixmap)
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFontComboBox,
    QFormLayout, QGroupBox, QHBoxLayout, QInputDialog, QListWidget, QMainWindow,
    QMenu, QMessageBox, QPlainTextEdit, QProgressDialog, QPushButton, QSpinBox,
    QTabWidget, QToolBar, QVBoxLayout, QWidget)

from . import __version__, arrange, history, printer, render
from .canvas import Preview
from .data import load_table, placeholders

SYMBOLS = "★ ♥ ✔ ✘ ⚠ ☠ ♻ ❄ ☀ ☂ ☎ ✉ ✂ ⚡ ☕ ♫ ⚙ ➜ ⬆ ⬇".split()
TABLES = {".csv", ".tsv", ".xlsx", ".xlsm"}
DOCUMENTS = ("*.png *.jpg *.jpeg *.bmp *.gif *.webp *.svg *.pdf *.odt *.docx "
             "*.doc *.rtf *.ods *.xlsx *.odg *.txt")


def button(text, slot, layout):
    b = QPushButton(text)
    b.clicked.connect(lambda *_: slot())
    layout.addWidget(b)
    return b


def align_icon(how, color):
    """A guide line with two bars against it."""
    pixmap = QPixmap(24, 24)
    pixmap.fill(Qt.transparent)
    p = QPainter(pixmap)
    if how.startswith("spread"):
        rects = [(3, 4, 3, 16), (10, 6, 4, 12), (18, 4, 3, 16)]
        vertical = how == "spread-v"
    else:
        axis, part = arrange.ALIGN[how]
        line = round(2 + 19 * part)
        rects = [(line, 1, 2, 22)]
        rects += [(round(line + 1 - n * part), y, n, 6)
                  for n, y in ((16, 4), (10, 14))]
        vertical = axis == 1
    for x, y, w, h in rects:
        p.fillRect(QRect(y, x, h, w) if vertical else QRect(x, y, w, h), color)
    p.end()
    return QIcon(pixmap)


class Window(QMainWindow):
    def __init__(self, settings=None):
        super().__init__()
        self.settings = settings or QSettings("clabel", "clabel")
        size, landscape = json.loads(self.settings.value(
            "format", json.dumps([render.SIZES[0], False])))
        self.label = {"size": list(size), "landscape": landscape,
                      "elements": []}
        self.columns, self.rows = [], []
        self.path = None
        self.clipboard = []
        self.history, self.future = [self.snapshot()], []
        self.saved = self.history[0]
        self.settle = QTimer(self, singleShot=True, interval=400)
        self.settle.timeout.connect(self.commit)  # one undo step per burst

        self.preview = Preview(self)
        self.preview.selected.connect(self.show_properties)
        self.preview.dropped.connect(self.open_files)

        root = QWidget()
        self.setCentralWidget(root)
        columns = QHBoxLayout(root)
        columns.addLayout(self._left())
        columns.addWidget(self.preview, 1)
        columns.addLayout(self._right())
        self._menus()
        self.sync_format()
        self.show_properties()
        self.changed()
        self.resize(1100, 760)

    # --- building the window

    def _left(self):
        col = QVBoxLayout()
        box = QGroupBox("Label size (mm)")
        box.setStyleSheet("QPushButton:checked { background: palette(highlight);"
                          " color: palette(highlighted-text); font-weight: bold; }")
        inner = QVBoxLayout(box)
        self.size_buttons = QButtonGroup(self)
        for i, text in enumerate([f"{w} × {h}" for w, h in render.SIZES]
                                 + ["Other…"]):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setChecked(i == 0)
            self.size_buttons.addButton(b, i)
            inner.addWidget(b)
        self.size_buttons.idClicked.connect(self.pick_size)
        self.landscape = QCheckBox("Rotate 90°")
        self.landscape.toggled.connect(lambda on: self.set_format(landscape=on))
        inner.addWidget(self.landscape)
        col.addWidget(box)

        box = QGroupBox("Add")
        inner = QVBoxLayout(box)
        button("Text", lambda: self.add("text", "Text"), inner)
        button("Picture or document…", self.add_document, inner)
        button("QR code", lambda: self.add("qr", "https://example.com"), inner)
        button("Barcode", lambda: self.add("barcode", "12345678"), inner)
        shapes = QMenu(self)
        shapes.addAction("Frame around the label", self.frame_label)
        shapes.addSeparator()
        for key, name in render.SHAPES.items():
            shapes.addAction(name, lambda key=key: self.add("shape", shape=key))
        symbols = QMenu(self)
        for s in SYMBOLS:
            symbols.addAction(s, lambda s=s: self.add("text", s))
        for text, menu in (("Shape or frame", shapes), ("Symbol", symbols)):
            b = QPushButton(text)
            b.setMenu(menu)
            inner.addWidget(b)
        col.addWidget(box)
        col.addStretch()
        return col

    def _right(self):
        col = QVBoxLayout()
        self.tabs = QTabWidget()
        self.tabs.setFixedWidth(300)

        self.props = QWidget()
        form = QFormLayout(self.props)
        self.text = QPlainTextEdit()
        self.text.setFixedHeight(90)
        self.text.setPlaceholderText("{date}, {time}, {#} and {column} work here")
        self.text.textChanged.connect(
            lambda: self.edit("value", self.text.toPlainText()))
        self.font_box = QFontComboBox()
        self.font_box.currentFontChanged.connect(
            lambda f: self.edit("font", f.family()))
        self.align = QComboBox()
        self.align.addItems(list(render.ALIGN))
        self.align.currentTextChanged.connect(lambda v: self.edit("align", v))
        self.checks = {}
        for key, text in (("bold", "Bold"), ("italic", "Italic"),
                          ("underline", "Underline"),
                          ("invert", "White on black"),
                          ("filled", "Filled"),
                          ("photo", "It's a photo (dots for grays)")):
            check = QCheckBox(text)
            check.toggled.connect(lambda on, key=key: self.edit(key, on))
            self.checks[key] = check
        self.thickness = QSpinBox(minimum=1, maximum=40, suffix=" dots")
        self.thickness.valueChanged.connect(lambda v: self.edit("thickness", v))
        self.turn = QComboBox()
        self.turn.addItems(["0°", "90°", "180°", "270°"])
        self.turn.currentIndexChanged.connect(
            lambda i: self.edit("rotate", i * 90))
        form.addRow(self.text)
        form.addRow("Font", self.font_box)
        form.addRow("Lines", self.align)
        form.addRow("Thickness", self.thickness)
        for check in self.checks.values():
            form.addRow(check)
        form.addRow("Turn", self.turn)
        fill = QPushButton("Fill the label")
        fill.clicked.connect(self.fill_label)
        form.addRow(fill)
        self.form = form
        self.tabs.addTab(self.props, "Selected item")

        data = QWidget()
        inner = QVBoxLayout(data)
        button("Load CSV / Excel…", self.load_data, inner)
        self.column_list = QListWidget()
        self.column_list.setToolTip("Double-click to insert {name} into the text")
        self.column_list.itemDoubleClicked.connect(self.insert_variable)
        inner.addWidget(self.column_list)
        self.all_rows = QCheckBox("Print one label per row")
        self.all_rows.toggled.connect(self.update_print_button)
        inner.addWidget(self.all_rows)
        rows = QFormLayout()
        self.row_spin, self.from_spin, self.to_spin = QSpinBox(), QSpinBox(), QSpinBox()
        for spin in (self.row_spin, self.from_spin, self.to_spin):
            spin.setRange(0, 0)
        self.row_spin.valueChanged.connect(self.preview.update)
        self.from_spin.valueChanged.connect(self.update_print_button)
        self.to_spin.valueChanged.connect(self.update_print_button)
        rows.addRow("Preview row", self.row_spin)
        rows.addRow("Print from row", self.from_spin)
        rows.addRow("to row", self.to_spin)
        inner.addLayout(rows)
        self.tabs.addTab(data, "Spreadsheet")
        col.addWidget(self.tabs, 1)

        self.start = QSpinBox(minimum=0, maximum=999999, value=1,
                              prefix="Numbering starts at ")
        self.start.valueChanged.connect(self.preview.update)
        col.addWidget(self.start)
        self.copies = QSpinBox(minimum=1, maximum=999, prefix="Copies ")
        self.copies.valueChanged.connect(self.update_print_button)
        col.addWidget(self.copies)
        self.print_button = button("Print", self.print_labels, col)
        self.print_button.setMinimumHeight(48)
        return col

    def _action(self, menu, text, slot, shortcut=None):
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(lambda *_: slot())
        menu.addAction(action)
        return action

    def _menus(self):
        bar = self.menuBar()
        m = bar.addMenu("&File")
        self._action(m, "New", self.new_label, "Ctrl+N")
        self._action(m, "Open label…", self.open_label, "Ctrl+O")
        self._action(m, "Save", self.save_label, "Ctrl+S")
        self._action(m, "Save as…", lambda: self.save_label(True), "Ctrl+Shift+S")
        self._action(m, "Export as picture…", self.export_png)
        m.addSeparator()
        self._action(m, "Print", self.print_labels, "Ctrl+P")
        m.addSeparator()
        self._action(m, "About CLabel", self.about)
        self._action(m, "Quit", self.close, "Ctrl+Q")

        m = bar.addMenu("&Edit")
        self._action(m, "Undo", self.undo, "Ctrl+Z")
        self._action(m, "Redo", self.redo, "Ctrl+Shift+Z")
        m.addSeparator()
        self._action(m, "Copy", self.copy, "Ctrl+C")
        self._action(m, "Paste", self.paste, "Ctrl+V")
        self._action(m, "Duplicate", self.duplicate, "Ctrl+D")
        self._action(m, "Delete", self.delete, "Del")
        self._action(m, "Select all", lambda: self.preview.select(
            range(len(self.label["elements"]))), "Ctrl+A")
        m.addSeparator()
        self._action(m, "Bring to front", lambda: self.restack(True), "Home")
        self._action(m, "Send to back", lambda: self.restack(False), "End")

        arrange_menu = bar.addMenu("&Align")
        tools = QToolBar("Align")
        tools.setMovable(False)
        tools.setIconSize(QSize(22, 22))
        self.addToolBar(tools)
        color = self.palette().windowText().color()
        names = {"left": "Left edges", "center": "Centre horizontally",
                 "right": "Right edges", "top": "Top edges",
                 "middle": "Centre vertically", "bottom": "Bottom edges",
                 "spread-h": "Space evenly across", "spread-v": "Space evenly down"}
        for how, text in names.items():
            if how in ("top", "spread-h"):
                tools.addSeparator()
                arrange_menu.addSeparator()
            action = self._action(arrange_menu, text,
                                  lambda how=how: self.arrange(how))
            action.setIcon(align_icon(how, color))
            tools.addAction(action)
        tools.addSeparator()
        self.relative = QComboBox()
        self.relative.addItems(["Align to each other", "Align to the label"])
        self.relative.setToolTip("A single item always aligns to the label")
        tools.addWidget(self.relative)

        m = bar.addMenu("&Printer")
        group = QActionGroup(self)
        for mode, text in (("auto", "Automatic (USB, else Bluetooth)"),
                           ("usb", "USB only"), ("bluetooth", "Bluetooth only")):
            action = self._action(m, text, lambda mode=mode:
                                  self.settings.setValue("mode", mode))
            action.setCheckable(True)
            action.setChecked(mode == self.settings.value("mode", "auto"))
            group.addAction(action)
        self._action(m, "Find Bluetooth printer", self.find_printer)
        m.addSeparator()
        self._action(m, "Darkness…", self.pick_darkness)

    # --- state and undo

    def snapshot(self):
        return json.dumps(self.label, sort_keys=True)

    def changed(self):
        self.settings.setValue("format", json.dumps(
            [self.label["size"], self.label["landscape"]]))
        self.preview.update()
        self.settle.start()
        self.update_title()
        self.update_print_button()

    def commit(self):
        self.settle.stop()
        state = self.snapshot()
        if state != self.history[-1]:
            self.history = self.history[-100:] + [state]
            self.future.clear()

    def undo(self):
        self.commit()
        if len(self.history) > 1:
            self.future.append(self.history.pop())
            self.restore(self.history[-1])

    def redo(self):
        self.commit()
        if self.future:
            self.history.append(self.future.pop())
            self.restore(self.history[-1])

    def restore(self, state):
        self.label = json.loads(state)
        self.sync_format()
        self.preview.select(i for i in self.preview.picked
                            if i < len(self.label["elements"]))
        self.update_title()
        self.update_print_button()

    def update_title(self):
        name = Path(self.path).stem if self.path else "New label"
        star = "" if self.snapshot() == self.saved else " •"
        self.setWindowTitle(f"{name}{star} — CLabel")

    def discard_ok(self):
        return (self.snapshot() == self.saved or not self.label["elements"]
                or self.ask("Throw away the unsaved changes?"))

    def closeEvent(self, event):
        event.accept() if self.discard_ok() else event.ignore()

    # --- label editing

    def row(self):
        n = self.row_spin.value() if self.rows else 0
        return self.rows[n - 1] if n else {}

    def first_number(self):
        return self.start.value()

    def sync_format(self):
        size = tuple(self.label["size"])
        index = render.SIZES.index(size) if size in render.SIZES \
            else len(render.SIZES)
        self.size_buttons.button(index).setChecked(True)
        self.landscape.blockSignals(True)
        self.landscape.setChecked(self.label["landscape"])
        self.landscape.blockSignals(False)

    def pick_size(self, index):
        if index < len(render.SIZES):
            self.set_format(size=list(render.SIZES[index]))
            return
        w, h = self.label["size"]
        w, ok = QInputDialog.getInt(self, "Label size",
                                    "Width across the printer (mm)", w, 15, 60)
        if ok:
            h, ok = QInputDialog.getInt(self, "Label size",
                                        "Length along the roll (mm)", h, 10, 200)
        if ok:
            self.set_format(size=[w, h])
        self.sync_format()

    def set_format(self, **changes):
        old = render.safe_area(self.label)
        self.label.update(changes)
        render.refit(self.label, old)
        self.changed()

    def add(self, kind, value="", **extra):
        safe = render.safe_area(self.label)
        height = {"text": safe.height() // 4, "barcode": safe.height() // 3}.get(
            kind, min(safe.width(), safe.height()))
        if kind == "image":
            height = safe.height()
        if extra.get("shape") == "line":
            height = 24
        taken = max((e["y"] + e["h"] for e in self.label["elements"]
                     if e["type"] != "shape"), default=safe.y())
        free = safe.y() + safe.height() - taken
        if free >= 64:  # shrink into the space left under the other items
            height = min(height, free)
        top = min(taken, safe.y() + safe.height() - height)
        width = min(height, safe.width()) if kind == "qr" else safe.width()
        el = {"type": kind, "value": value, "align": "center",
              "x": safe.x() + (safe.width() - width) // 2, "y": top,
              "w": width, "h": height, **extra}
        if kind == "shape":
            el.setdefault("thickness", 4)
        self.label["elements"].append(el)
        self.commit()
        self.preview.select([len(self.label["elements"]) - 1])
        self.changed()

    def frame_label(self):
        x, y, w, h = render.safe_area(self.label).getRect()
        self.label["elements"].insert(0, {
            "type": "shape", "shape": "rounded", "value": "", "thickness": 4,
            "x": x, "y": y, "w": w, "h": h})
        self.preview.select([0])
        self.changed()

    def add_document(self, path=None):
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, "Picture or document", "",
                f"Pictures and documents ({DOCUMENTS})")
        if not path:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                source = Path(path)
                if source.suffix.lower() in render.OFFICE:
                    source = render.office_to_pdf(source, tmp)
                page = 0
                if source.suffix.lower() == ".pdf":
                    pages = render.page_count(source)
                    if pages > 1:
                        QApplication.restoreOverrideCursor()
                        page, ok = QInputDialog.getInt(
                            self, "Page", f"Which page (1–{pages})?", 1, 1, pages)
                        QApplication.setOverrideCursor(Qt.WaitCursor)
                        if not ok:
                            return
                        page -= 1
                picture = render.load_picture(source, page)
        except Exception as e:  # many ways a document can fail to convert
            self.warn(f"Could not load the file.\n\n{e}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.add("image", png=render.png_b64(picture))

    def open_files(self, paths):
        for path in paths:
            suffix = Path(path).suffix.lower()
            if suffix == ".label":
                self.open_label(path)
            elif suffix in TABLES:
                self.load_data(path)
            else:
                self.add_document(path)

    def edit(self, key, value):
        changed = False
        for el in self.preview.chosen():
            if el.get(key) != value:
                if key == "rotate" and (value - el.get("rotate", 0)) % 180:
                    # a quarter turn turns the box too, about its centre
                    el["x"] += (el["w"] - el["h"]) // 2
                    el["y"] += (el["h"] - el["w"]) // 2
                    el["w"], el["h"] = el["h"], el["w"]
                el[key] = value
                changed = True
        if changed:
            self.changed()

    def fill_label(self):
        x, y, w, h = render.safe_area(self.label).getRect()
        for el in self.preview.chosen():
            el.update(x=x, y=y, w=w, h=h)
        self.changed()

    def arrange(self, how):
        chosen = self.preview.chosen()
        if not chosen:
            return
        items = [(e, render.ink_bounds(self.label, e, self.row())) for e in chosen]
        if how.startswith("spread"):
            arrange.distribute(items, 0 if how == "spread-h" else 1)
        else:
            to_label = len(items) == 1 or self.relative.currentIndex() == 1
            reference = render.safe_area(self.label) if to_label \
                else arrange.union([b for _, b in items])
            arrange.align(items, how, reference)
        self.changed()

    def delete(self):
        for i in reversed(self.preview.picked):
            del self.label["elements"][i]
        self.preview.select([])
        self.changed()

    def insert_copies(self, elements):
        first = len(self.label["elements"])
        for el in elements:
            self.label["elements"].append(
                {**el, "x": el["x"] + 12, "y": el["y"] + 12})
        self.preview.select(range(first, len(self.label["elements"])))
        self.changed()

    def copy(self):
        self.clipboard = [dict(e) for e in self.preview.chosen()]
        QApplication.clipboard().setText(
            "\n".join(e["value"] for e in self.clipboard if e["value"]))
        self.copied_text = QApplication.clipboard().text()

    def paste(self):
        system = QApplication.clipboard()
        ours = self.clipboard and system.text() == getattr(self, "copied_text", None)
        if ours:
            self.insert_copies(self.clipboard)
        elif not system.image().isNull():
            self.add("image", png=render.png_b64(system.image()))
        elif system.text().strip():
            self.add("text", system.text().strip())

    def duplicate(self):
        self.insert_copies(self.preview.chosen())

    def restack(self, front):
        chosen = self.preview.chosen()
        rest = [e for i, e in enumerate(self.label["elements"])
                if i not in self.preview.picked]
        self.label["elements"] = rest + chosen if front else chosen + rest
        start = len(rest) if front else 0
        self.preview.select(range(start, start + len(chosen)))
        self.changed()

    def show_properties(self):
        chosen = self.preview.chosen()
        el = chosen[0] if chosen else {}
        kind = el.get("type")
        self.props.setEnabled(bool(chosen))
        widgets = [self.text, self.font_box, self.align, self.thickness,
                   self.turn, *self.checks.values()]
        for w in widgets:
            w.blockSignals(True)
        self.text.setPlainText(el.get("value", ""))
        self.font_box.setCurrentFont(QFont(el.get("font", render.FONT)))
        self.align.setCurrentText(el.get("align", "center"))
        self.thickness.setValue(el.get("thickness", 4))
        self.turn.setCurrentIndex(el.get("rotate", 0) // 90)
        for key, check in self.checks.items():
            check.setChecked(bool(el.get(key)))
        for w in widgets:
            w.blockSignals(False)

        kinds = {e["type"] for e in chosen} or {"text"}
        only = lambda *names: kinds <= set(names)
        self.form.setRowVisible(self.text, len(chosen) < 2
                                and only("text", "qr", "barcode"))
        for widget in (self.font_box, self.align, self.checks["bold"],
                       self.checks["italic"], self.checks["underline"],
                       self.checks["invert"]):
            self.form.setRowVisible(widget, only("text"))
        for widget in (self.thickness, self.checks["filled"]):
            self.form.setRowVisible(widget, only("shape") and kind == "shape")
        self.form.setRowVisible(self.checks["photo"], only("image"))
        if chosen:
            self.tabs.setCurrentWidget(self.props)

    # --- variables

    def load_data(self, path=None):
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, "Data file", "", "Tables (*.csv *.tsv *.txt *.xlsx *.xlsm)")
        if not path:
            return
        try:
            columns, rows = load_table(path)
        except Exception as e:  # corrupt files raise library-specific errors
            self.warn(f"Could not read the table.\n\n{e}")
            return
        if not rows:
            self.warn("The file needs a header row and at least one data row.")
            return
        self.columns, self.rows = columns, rows
        self.column_list.clear()
        self.column_list.addItems(columns)
        for spin, value in ((self.row_spin, 1), (self.from_spin, 1),
                            (self.to_spin, len(rows))):
            spin.setRange(1, len(rows))
            spin.setValue(value)
        self.all_rows.setChecked(True)
        self.tabs.setCurrentIndex(1)
        self.update_print_button()
        self.preview.update()

    def insert_variable(self, item):
        chosen = self.preview.chosen()
        if len(chosen) != 1 or chosen[0]["type"] not in ("text", "qr", "barcode"):
            self.add("text", "{%s}" % item.text())
            return
        self.text.insertPlainText("{%s}" % item.text())

    # --- files

    def new_label(self):
        if self.discard_ok():
            self.label["elements"] = []
            self.path = None
            self.preview.select([])
            self.saved = self.snapshot()
            self.changed()

    def save_label(self, ask_name=False):
        path = self.path
        if ask_name or not path:
            path, _ = QFileDialog.getSaveFileName(self, "Save label", "",
                                                  "Labels (*.label)")
        if not path:
            return
        path = path if path.endswith(".label") else path + ".label"
        try:
            Path(path).write_text(json.dumps(self.label))
        except OSError as e:
            self.warn(f"Could not save.\n\n{e}")
            return
        self.path, self.saved = path, self.snapshot()
        self.update_title()

    def open_label(self, path=None):
        if not self.discard_ok():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Open label", "",
                                                  "Labels (*.label)")
        if not path:
            return
        try:
            label = json.loads(Path(path).read_text())
            render.render(label)  # fails early on a damaged file
        except Exception as e:
            self.warn(f"Could not open that label.\n\n{e}")
            return
        self.label, self.path = label, path
        self.preview.picked = []
        self.history, self.future = [self.snapshot()], []
        self.saved = self.history[0]
        self.sync_format()
        self.show_properties()
        self.changed()

    def export_png(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export picture", "",
                                              "PNG (*.png)")
        if path:
            path = path if path.endswith(".png") else path + ".png"
            if not render.render(self.label, self.row(),
                                 self.first_number()).save(path):
                self.warn("Could not save the picture.")

    def about(self):
        QMessageBox.about(self, "About CLabel", (
            f"<h3>CLabel {__version__}</h3>"
            "<p>A small label editor for the CT221B thermal printer, over USB "
            "or Bluetooth.</p><p>Not made by or affiliated with the printer's "
            "manufacturer.</p><p><b>Handy:</b><br>Shift-click or drag a box to "
            "select several items<br>Arrows nudge (Shift: 1 mm)<br>Hold Alt "
            "to drag without snapping<br>Drop files onto the label to add them"
            "</p><p>In any text: {date}, {time}, {#} or {###} for numbering, "
            "{column} from a spreadsheet.</p>"))

    # --- printing

    def warn(self, message):
        QMessageBox.warning(self, "CLabel", message)

    def ask(self, message):
        return QMessageBox.question(self, "CLabel", message) == QMessageBox.Yes

    def find_printer(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            address = printer.find_bluetooth()
        except printer.PrinterError as e:
            self.warn(str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
        if address:
            self.settings.setValue("address", address)
            QMessageBox.information(self, "CLabel", f"Found it ({address}). "
                                    "No pairing needed.")
        else:
            self.warn("No printer found. Switch it on, keep it close, and make "
                      "sure no phone is connected to it.")

    def pick_darkness(self):
        value, ok = QInputDialog.getInt(
            self, "Darkness", "1 (light) to 15 (dark)",
            int(self.settings.value("density", 8)), 1, 15)
        if ok:
            self.settings.setValue("density", value)

    def jobs(self):
        """One (row, number, copies) per thing to send."""
        if self.all_rows.isChecked() and self.rows:
            rows = self.rows[self.from_spin.value() - 1:self.to_spin.value()]
        else:
            rows = [self.row()]
        return render.jobs(self.label, rows, self.copies.value(),
                           self.first_number())

    def update_print_button(self, *_):
        n = sum(copies for _, _, copies in self.jobs())
        self.print_button.setText("Print" if n == 1 else f"Print {n} labels")

    def print_labels(self):
        if not self.label["elements"]:
            self.warn("The label is empty. Add some text or a picture first.")
            return
        used = set().union(*(placeholders(e["value"])
                             for e in self.label["elements"]))
        unknown = sorted(used - set(self.columns))
        if unknown and not self.ask(
                "These variables have no column in a loaded file and will print "
                f"as typed: {', '.join(unknown)}\n\nPrint anyway?"):
            return
        jobs = self.jobs()
        if not jobs:
            self.warn("No rows selected: check “from row” and “to row”.")
            return
        total = sum(copies for _, _, copies in jobs)
        if total > 10 and not self.ask(f"Print {total} labels?"):
            return
        mode = self.settings.value("mode", "auto")
        address = self.settings.value("address")
        density = int(self.settings.value("density", 8))
        progress = QProgressDialog("Printing…", "Stop", 0, len(jobs), self)
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)
        QApplication.processEvents()
        printed = []  # rows that reached the printer
        try:
            if mode != "usb" and not address:
                address = printer.find_bluetooth(6)
                if address:
                    self.settings.setValue("address", address)
            with printer.connect(mode, address) as send:
                for i, (row, number, copies) in enumerate(jobs):
                    progress.setValue(i)
                    QApplication.processEvents()
                    if progress.wasCanceled():
                        break
                    seconds = render.print_seconds(self.label, copies)
                    send(render.print_job(self.label, row, copies, number,
                                          density), seconds)
                    if row not in printed:
                        printed.append(row)
        except printer.PrinterError as e:
            progress.cancel()
            self.warn(str(e))
            return
        finally:
            if printed:
                history.add(self.label, printed, self.copies.value(),
                            self.first_number())
        progress.setValue(len(jobs))


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("clabel")
    app.setDesktopFileName("clabel")
    window = Window()
    window.show()
    window.open_files(sys.argv[1:])
    sys.exit(app.exec())
