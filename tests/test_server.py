import contextlib
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from clabel import printer, render, server

app = QApplication.instance() or QApplication([])


def spec(*elements, **more):
    return server.Label(elements=list(elements), **more)


class Server(unittest.TestCase):
    def test_auto_layout_stays_inside_and_apart(self):
        label = server._layout(spec(
            {"type": "shape"}, {"type": "text", "value": "a"},
            {"type": "shape", "shape": "line"}, {"type": "qr", "value": "b"}))
        safe = render.safe_area(label)
        boxes = [(e["y"], e["y"] + e["h"]) for e in label["elements"][1:]]
        self.assertTrue(all(safe.top() < a < b < safe.bottom()
                            for a, b in boxes))
        self.assertTrue(boxes[0][1] < boxes[1][0] and boxes[1][1] < boxes[2][0])
        self.assertEqual(server._warnings(label, [{}]), [])

    def test_preview(self):
        image, notes = server.preview_label(
            spec({"type": "text", "value": "{name}"}),
            rows=[{"name": "Ada"}], show=False)
        self.assertTrue(image.data.startswith(b"\x89PNG"))
        self.assertIn("Row 1 of 1", notes)

    def test_print(self):
        sent = []

        @contextlib.contextmanager
        def connect(*_):
            yield lambda payload, seconds=0: sent.append(payload)

        label = spec({"type": "text", "value": "{#}"})
        with mock.patch.object(printer, "connect", connect), \
                mock.patch.object(printer, "find_bluetooth", lambda *_: None), \
                mock.patch.object(server, "QSettings") as settings:
            settings.return_value.value = lambda key, default=None: default
            server.print_label(label, copies=2)
            self.assertEqual(len(sent), 2)
            with self.assertRaisesRegex(server.ToolError, "confirm_many"):
                server.print_label(label, copies=11)
            with self.assertRaisesRegex(server.ToolError, "name"):
                server.print_label(spec({"type": "text", "value": "{name}"}))
        self.assertEqual(len(sent), 2)


if __name__ == "__main__":
    unittest.main()
