import datetime
import tempfile
import unittest
from pathlib import Path

import openpyxl
from PySide6.QtCore import QRect, QSettings
from PySide6.QtWidgets import QApplication

from clabel import arrange, printer, render
from clabel.app import Window
from clabel.data import fill, has_counter, load_table, placeholders

app = QApplication.instance() or QApplication([])


def label(size=(50, 80), landscape=False, elements=()):
    return {"size": list(size), "landscape": landscape, "elements": list(elements)}


def box(kind, value, rect):
    x, y, w, h = rect
    return {"type": kind, "value": value, "x": x, "y": y, "w": w, "h": h}


class Data(unittest.TestCase):
    def test_fill(self):
        self.assertEqual(fill("{name} {nope}", {"name": "Ada"}), "Ada {nope}")

    def test_csv_semicolon_and_excel(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "a.csv")
            p.write_text("name;qty\nAda;2\n;\nBob;3\n", encoding="utf-8-sig")
            self.assertEqual(load_table(p), (
                ["name", "qty"],
                [{"name": "Ada", "qty": "2"}, {"name": "Bob", "qty": "3"}]))
            book = openpyxl.Workbook()
            book.active.append(["name", "qty"])
            book.active.append(["Ada", 2.0])
            book.save(Path(tmp, "a.xlsx"))
            self.assertEqual(load_table(Path(tmp, "a.xlsx"))[1],
                             [{"name": "Ada", "qty": "2"}])


class Printing(unittest.TestCase):
    def test_pack_crops_to_head(self):
        gray = bytearray(b"\xff" * 400)
        gray[0] = gray[399] = 0
        row_bytes, data = printer.pack(bytes(gray), 400, 400, 1)
        self.assertEqual((row_bytes, data[0], data[-1]), (48, 0x7F, 0xFF))

    def test_job_shape(self):
        for landscape in (False, True):
            job = render.print_job(label(landscape=landscape), copies=3)
            self.assertTrue(job.startswith(b"SIZE 50 mm,80 mm\r\n"))
            self.assertIn(b"BITMAP 0,0,48,640,1,", job)
            self.assertTrue(job.endswith(b"PRINT 1,3\r\n"))

    def test_every_element_draws_something(self):
        for kind in ("text", "qr", "barcode"):
            image = render.render(label(elements=[
                box(kind, "{v}", (16, 8, 368, 200))]), {"v": "12345"})
            self.assertLess(min(bytes(image.constBits())), 128, kind)

    def test_margins_and_refit(self):
        big = label(elements=[box("text", "x", (16, 8, 368, 624))])
        self.assertEqual(render.safe_area(big), QRect(16, 8, 368, 624))
        old = render.safe_area(big)
        big["size"] = [40, 30]
        render.refit(big, old)
        el = big["elements"][0]
        self.assertEqual((el["x"], el["y"], el["w"], el["h"]), (8, 8, 304, 224))

    def test_shapes_and_turns(self):
        for shape in render.SHAPES:
            el = {**box("shape", "", (40, 40, 200, 100)), "shape": shape}
            self.assertIsNotNone(render.dark_bounds(
                render.render(label(elements=[el]))), shape)


class Features(unittest.TestCase):
    def test_builtins(self):
        today = datetime.date.today().isoformat()
        self.assertEqual(fill("{###} {date}", {}, 7), f"007 {today}")
        self.assertEqual(placeholders("{#}{date}{name}"), {"name"})
        self.assertTrue(has_counter("no. {##}"))

    def test_align_and_distribute(self):
        items = [({"x": x, "y": 0}, QRect(x, 0, 10, 10)) for x in (0, 15, 90)]
        arrange.distribute(items, 0)
        self.assertEqual([e["x"] for e, _ in items], [0, 45, 90])
        items = [({"x": x, "y": 0}, QRect(x, 0, 10, 10)) for x in (0, 30)]
        arrange.align(items, "right", QRect(0, 0, 100, 100))
        self.assertEqual([e["x"] for e, _ in items], [90, 90])

    def test_remembers_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            ini = str(Path(tmp, "s.ini"))
            w = Window(QSettings(ini, QSettings.IniFormat))
            w.set_format(size=[40, 30], landscape=True)
            w.settings.sync()
            again = Window(QSettings(ini, QSettings.IniFormat))
            self.assertEqual((again.label["size"], again.label["landscape"]),
                             ([40, 30], True))
            self.assertTrue(again.landscape.isChecked())
            self.assertEqual(again.size_buttons.checkedId(), 2)

    def test_window_editing(self):
        with tempfile.TemporaryDirectory() as tmp:
            w = Window(QSettings(str(Path(tmp, "s.ini")), QSettings.IniFormat))
            w.add("text", "Hi {##}")
            w.add("qr", "x")
            w.frame_label()
            w.preview.select([1, 2])
            w.arrange("left")
            left = {render.ink_bounds(w.label, e).x()
                    for e in w.preview.chosen()}
            self.assertEqual(len(left), 1)
            w.copies.setValue(3)
            self.assertEqual([j[1] for j in w.jobs()], [1, 2, 3])
            w.commit()
            w.duplicate()
            w.undo()
            self.assertEqual(len(w.label["elements"]), 3)
            w.redo()
            self.assertEqual(len(w.label["elements"]), 5)
            w.preview.select([3, 4])
            w.delete()
            self.assertEqual(len(w.label["elements"]), 3)
            w.preview.select([1])
            el = w.preview.chosen()[0]
            size = el["w"], el["h"]
            w.turn.setCurrentIndex(1)
            self.assertEqual((el["h"], el["w"]), size)


if __name__ == "__main__":
    unittest.main()
