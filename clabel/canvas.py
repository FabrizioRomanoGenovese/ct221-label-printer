"""The preview: what will be printed, with selection, dragging and snapping."""
from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import arrange, render

HANDLE = 14  # resize handle, screen pixels
SNAP = 7     # snapping distance, dots
BLUE, PINK = QColor(0, 120, 255), QColor(235, 0, 140)


class Preview(QWidget):
    selected = Signal()
    dropped = Signal(list)

    def __init__(self, window):
        super().__init__()
        self.win = window
        self.picked = []  # indices into the element list
        self.drag = None
        self.band = None
        self.guides = []  # (axis, position in dots)
        self.setMinimumSize(360, 420)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAcceptDrops(True)

    @property
    def elements(self):
        return self.win.label["elements"]

    def chosen(self):
        return [self.elements[i] for i in self.picked]

    def select(self, indices):
        self.picked = sorted(set(indices))
        self.selected.emit()
        self.update()

    # --- coordinates

    def _geometry(self):
        w, h = render.canvas_size(self.win.label)
        scale = min((self.width() - 20) / w, (self.height() - 20) / h, 2.0)
        return scale, QPoint(round((self.width() - w * scale) / 2),
                             round((self.height() - h * scale) / 2))

    def _screen(self, x, y, w, h):
        scale, origin = self._geometry()
        return QRect(origin.x() + round(x * scale), origin.y() + round(y * scale),
                     round(w * scale), round(h * scale))

    def _box(self, el):
        return self._screen(el["x"], el["y"], el["w"], el["h"])

    def _hit(self, pos):
        for i in reversed(range(len(self.elements))):
            el = self.elements[i]
            box = self._box(el)
            if el["type"] == "shape" and not el.get("filled") \
                    and el.get("shape") != "line":
                # an empty frame is only grabbed by its border
                edge = max(10, round(el.get("thickness", 4)
                                     * self._geometry()[0]) * 3)
                if box.adjusted(edge, edge, -edge, -edge).contains(pos):
                    continue
                box = box.adjusted(-5, -5, 5, 5)
            if box.contains(pos):
                return i
        return None

    # --- painting

    def paintEvent(self, _):
        painter = QPainter(self)
        label = self.win.label
        w, h = render.canvas_size(label)
        image = render.render(label, self.win.row(), self.win.first_number())
        painter.drawImage(self._screen(0, 0, w, h), image)
        painter.setPen(QPen(QColor(150, 150, 150), 1, Qt.DashLine))
        painter.drawRect(self._screen(*render.safe_area(label).getRect()))
        painter.setPen(QPen(BLUE, 2))
        for el in self.chosen():
            painter.drawRect(self._box(el))
        if len(self.picked) == 1:
            corner = self._box(self.chosen()[0]).bottomRight()
            painter.fillRect(corner.x() - HANDLE // 2, corner.y() - HANDLE // 2,
                             HANDLE, HANDLE, BLUE)
        painter.setPen(QPen(PINK, 1))
        for axis, at in self.guides:
            line = self._screen(at, 0, 0, h) if axis == 0 else \
                self._screen(0, at, w, 0)
            painter.drawLine(line.topLeft(),
                             QPoint(line.x() + (line.width() if axis else 0),
                                    line.y() + (0 if axis else line.height())))
        if self.band:
            painter.setPen(QPen(BLUE, 1, Qt.DashLine))
            painter.drawRect(self.band)

    # --- mouse

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        pos = event.position().toPoint()
        if len(self.picked) == 1:
            el = self.chosen()[0]
            if (pos - self._box(el).bottomRight()).manhattanLength() <= HANDLE * 2:
                self.drag = ("resize", pos, el["w"], el["h"])
                return
        extend = event.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier)
        hit = self._hit(pos)
        if hit is None:
            if not extend:
                self.select([])
            self.drag = ("band", pos, list(self.picked))
            return
        if extend:
            self.select(set(self.picked) ^ {hit})
            return
        if hit not in self.picked:
            self.select([hit])
        self._start_move(pos)

    def _start_move(self, pos):
        label, row = self.win.label, self.win.row()
        moving = self.chosen()
        bounds = arrange.union([render.ink_bounds(label, e, row) for e in moving])
        others = [render.safe_area(label)] + [
            render.ink_bounds(label, e, row)
            for i, e in enumerate(self.elements) if i not in self.picked]
        targets = [{s + round(n * f) for r in others for f in (0, 0.5, 1)
                    for s, n in [arrange._span(r, axis)]} for axis in (0, 1)]
        self.drag = ("move", pos, [(e["x"], e["y"]) for e in moving],
                     bounds, targets)

    def mouseMoveEvent(self, event):
        if not self.drag:
            return
        pos = event.position().toPoint()
        kind, start = self.drag[:2]
        delta = (pos - start) / self._geometry()[0]
        w, h = render.canvas_size(self.win.label)
        if kind == "band":
            self.band = QRect(start, pos).normalized()
            inside = [i for i, e in enumerate(self.elements)
                      if self.band.contains(self._box(e))]
            self.select(self.drag[2] + inside)
            return
        if kind == "resize":
            el = self.chosen()[0]
            el["w"] = max(8, self.drag[2] + delta.x())
            el["h"] = max(8, self.drag[3] + delta.y())
        else:
            origins, bounds, targets = self.drag[2:]
            move = [delta.x(), delta.y()]
            self.guides = []
            if not event.modifiers() & Qt.AltModifier:  # Alt: no snapping
                for axis in (0, 1):
                    at, size = arrange._span(bounds, axis)
                    best = min(((t - (at + move[axis] + round(size * f)), t)
                                for t in targets[axis] for f in (0, 0.5, 1)),
                               key=lambda b: abs(b[0]))
                    if abs(best[0]) <= SNAP:
                        move[axis] += best[0]
                        self.guides.append((axis, best[1]))
            # keep the visible part on the label
            centre = bounds.center()
            move[0] = min(max(move[0], -centre.x()), w - centre.x())
            move[1] = min(max(move[1], -centre.y()), h - centre.y())
            for el, (x, y) in zip(self.chosen(), origins):
                el["x"], el["y"] = x + move[0], y + move[1]
        self.win.changed()

    def mouseReleaseEvent(self, _):
        self.drag = self.band = None
        self.guides = []
        self.update()

    # --- keyboard and drag & drop

    def keyPressEvent(self, event):
        steps = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0),
                 Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}
        if event.key() == Qt.Key_Backspace:
            self.win.delete()
        elif event.key() in steps and self.picked:
            step = 8 if event.modifiers() & Qt.ShiftModifier else 1  # 1 mm
            dx, dy = steps[event.key()]
            for el in self.chosen():
                el["x"] += dx * step
                el["y"] += dy * step
            self.win.changed()
        else:
            super().keyPressEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.dropped.emit([u.toLocalFile() for u in event.mimeData().urls()
                           if u.isLocalFile()])
