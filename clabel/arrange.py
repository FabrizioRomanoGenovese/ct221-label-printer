"""Inkscape-style align and distribute, working on the visible (black) bounds.

Each item is (element, bounds): moving the element moves its bounds with it.
"""
from PySide6.QtCore import QRect

# name -> (axis, fraction of the width or height that should line up)
ALIGN = {"left": (0, 0), "center": (0, 0.5), "right": (0, 1),
         "top": (1, 0), "middle": (1, 0.5), "bottom": (1, 1)}


def union(rects):
    total = QRect(rects[0])
    for r in rects[1:]:
        total = total.united(r)
    return total


def _span(rect, axis):
    return (rect.x(), rect.width()) if axis == 0 else (rect.y(), rect.height())


def align(items, how, reference):
    axis, part = ALIGN[how]
    key = "xy"[axis]
    start, length = _span(reference, axis)
    for el, bounds in items:
        at, size = _span(bounds, axis)
        el[key] += round(start + length * part - (at + size * part))


def distribute(items, axis):
    """Equal gaps between neighbours; the two outermost stay put."""
    if len(items) < 3:
        return
    key = "xy"[axis]
    items = sorted(items, key=lambda i: sum(_span(i[1], axis)) - _span(i[1], axis)[1] / 2)
    first, last = _span(items[0][1], axis), _span(items[-1][1], axis)
    used = sum(_span(b, axis)[1] for _, b in items)
    gap = (last[0] + last[1] - first[0] - used) / (len(items) - 1)
    position = first[0]
    for el, bounds in items:
        at, size = _span(bounds, axis)
        el[key] += round(position - at)
        position += size + gap
