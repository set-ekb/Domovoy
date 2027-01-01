"""Synthetic pixels, simulated audio and an isolated Qt panel. No real screenshots."""

import base64
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import Qt, QRect, QPoint, QTimer
from PySide6.QtGui import QImage, QColor, QPainter
from PySide6.QtWidgets import QApplication, QPushButton
from PySide6.QtTest import QTest
import vision, screen_view, panel

app = QApplication.instance() or QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(panel.STYLE)


def frame():
    image = QImage(1600, 900, QImage.Format_RGB32)
    image.fill(QColor("red"))
    painter = QPainter(image)
    painter.fillRect(QRect(800, 0, 800, 900), QColor("blue"))
    painter.end()
    return screen_view.Frame(image).png()


class Tests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        for obj in [
            patch.dict(
                os.environ, XDG_RUNTIME_DIR=d.name, OMASNAP_SCREENSHOT_DIR=d.name
            ),
            patch.object(panel.b, "STATE", self.root),
            patch.object(panel.characters, "FILE", self.root / "style.json"),
            patch.object(
                panel.b,
                "schedule",
                return_value=dict(
                    watch=dict(elapsed_ms=0, running=False, paused=False),
                    items=[],
                    ring=None,
                    now=0,
                ),
            ),
        ]:
            obj.start()
            self.addCleanup(obj.stop)

    def test_intent(self):
        for text in [
            "Привет, Домовой, что на экране?",
            "Сделай скриншот!",
            "снимок экрана",
        ]:
            self.assertEqual(vision.question(text), vision.DEFAULT)
        self.assertEqual(vision.question("Посмотри на экран, где часы?"), "где часы")
        for text in [
            "Запомни что на экране",
            "закрой экран",
            "как сделать скриншот",
            "скриншот и выключи компьютер",
        ]:
            self.assertIsNone(vision.question(text))

    def test_single_output(self):
        png = frame()
        with patch.object(
            vision.sp,
            "check_output",
            side_effect=[
                b'[{"focused":false},{"focused":true,"width":1920,"height":1080,"name":"TEST"}]',
                png,
            ],
        ) as cmd:
            self.assertEqual(vision.capture(), png)
            self.assertEqual(cmd.call_args.args[0][:3], ["grim", "-o", "TEST"])
        with patch.object(vision.sp, "check_output", return_value=b"[]") as cmd:
            with self.assertRaises(RuntimeError):
                vision.capture()
            self.assertEqual(cmd.call_count, 1)

    def test_private_cleanup(self):
        img = frame()
        paths = []

        def child(args, timeout, data):
            p = Path(args[1])
            paths.append(p)
            self.assertEqual(p.read_bytes(), img)
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            self.assertEqual(p.parent.stat().st_mode & 0o777, 0o700)
            if len(paths) == 2:
                raise OSError()
            return b"ok"

        with self.assertRaises(RuntimeError):
            vision.describe("q", img, "ChatGPT", child, cloud=False)
        self.assertEqual(paths, [])
        self.assertEqual(
            vision.describe("q", img, "ChatGPT", child, cloud=True)[1], "ok"
        )
        with self.assertRaises(RuntimeError):
            vision.describe("q", img, "ChatGPT", child, cloud=True)
        self.assertTrue(all(not p.parent.exists() for p in paths))

    def test_gemini(self):
        img = frame()
        with (
            patch.object(
                vision.services,
                "gemini_settings",
                return_value={"model": "gemini-test", "key": "fake"},
            ),
            patch.object(
                vision.services,
                "post",
                return_value={"candidates": [{"content": {"parts": [{"text": "OK"}]}}]},
            ) as api,
        ):
            self.assertEqual(
                vision.describe("test", img, "Gemini", None, cloud=True)[1], "OK"
            )
            parts = api.call_args.args[2]["contents"][0]["parts"]
            self.assertEqual(base64.b64decode(parts[1]["inlineData"]["data"]), img)

    def test_crop_offline(self):
        dlg = screen_view.Preview(None, frame(), "q", "ChatGPT", False)
        dlg.show()
        app.processEvents()
        self.assertFalse(dlg.send.isEnabled())
        dlg.confirm()
        self.assertIsNone(dlg.result_frame)
        f = dlg.frame
        QTest.mousePress(f, Qt.LeftButton, pos=QPoint(410, 50))
        QTest.mouseRelease(f, Qt.LeftButton, pos=QPoint(555, 230))
        dlg.save()
        (png,) = self.root.glob("*.png")
        data = QImage(str(png))
        self.assertGreater(data.width(), 10)
        self.assertLess(data.width(), 800)
        self.assertEqual(data.pixelColor(1, 1), QColor("blue"))
        self.assertEqual(png.stat().st_mode & 0o777, 0o600)
        dlg.close()

    def test_gui(self):
        v = panel.Station()
        v.cloud = True
        v.speak = False
        v.resize(960, 1054)
        v.show()
        self.addCleanup(v.close)
        app.processEvents()
        img = frame()
        with (
            patch.object(vision, "capture", return_value=img) as grab,
            patch.object(
                vision, "describe", return_value=("ChatGPT", "Готово")
            ) as describe,
            patch.object(panel.b, "ask") as ask,
            patch.object(panel.desktop, "power") as power,
        ):
            for accept in (False, True):
                seen = []

                def handle():
                    d = app.activeModalWidget()
                    if not isinstance(d, screen_view.Preview):
                        return
                    seen.append(True)
                    if not accept:
                        d.reject()
                        return
                    next(
                        x for x in d.findChildren(QPushButton) if x.text() == "Справа"
                    ).click()
                    d.input.setText("перезагрузи компьютер")
                    d.send.click()

                timer = QTimer()
                timer.timeout.connect(handle)
                timer.start(100)
                if accept:
                    v.start("Домовой, что на экране?")
                else:
                    v.screen_button.click()
                end = time.monotonic() + 16
                while time.monotonic() < end and v.busy:
                    app.processEvents()
                    time.sleep(0.02)
                timer.stop()
                self.assertEqual(seen, [True])
                self.assertFalse(v.busy)
                if not accept:
                    describe.assert_not_called()
            self.assertEqual(grab.call_count, 2)
            describe.assert_called_once()
            selected = QImage.fromData(describe.call_args.args[1])
            self.assertEqual(selected.width(), 800)
            self.assertEqual(selected.pixelColor(0, 0), QColor("blue"))
            self.assertEqual(v.message.toPlainText(), "Готово")
            self.assertEqual(v.conversation.snapshot()[1], [])
            self.assertIsNone(v.pending_frame)
            ask.assert_not_called()
            power.assert_not_called()


if __name__ == "__main__":
    unittest.main()
