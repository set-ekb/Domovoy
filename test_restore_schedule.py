"""Restore from synthetic ZIPs against an isolated silent scheduler."""

import json
import os
import sqlite3
import subprocess
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from datetime import UTC

import bridge
import maintenance
import services


class RestoreSchedule(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.data = self.root / "domovoy-schedule"
        self.data.mkdir()
        self.archive = self.root / "copy.zip"
        runtime = patch.object(bridge, "RUNTIME", self.root)
        runtime.start()
        self.addCleanup(runtime.stop)

    def start(self):
        p = subprocess.Popen(
            ["scheduler/target/release/domovoy-schedule", "--silent-test"],
            env=dict(
                os.environ,
                RUNTIME_DIRECTORY=str(self.data),
                STATE_DIRECTORY=str(self.data),
                DOMOVOY_TZ="UTC",
            ),
        )

        def stop():
            if p.poll() is None:
                p.terminate()
                p.wait(timeout=5)

        self.addCleanup(stop)
        for _ in range(120):
            try:
                bridge.schedule()
                return stop
            except OSError:
                time.sleep(0.035)
        self.fail("Silent scheduler unavailable")

    def test_round_trip(self):
        notes = self.root / "domovoy"
        notes.mkdir()
        sqlite3.connect(notes / "notes.db").close()
        stop = self.start()
        for text in (
            "таймер чай на пять минут",
            "пауза таймер чай",
            "напомни через час полить цветы",
            "будильник на 7:30 по будням",
        ):
            bridge.schedule("voice", text=text)
        original = bridge.schedule()["items"]
        self.assertEqual(len(original), 3)
        archive = services.backup(self.root)
        keep = next(i for i in original if i["kind"] == "reminder")
        for item in original:
            if item["id"] != keep["id"]:
                bridge.schedule("remove", id=item["id"])
        preview = maintenance.preview_schedule(archive, bridge.schedule)
        self.assertEqual(preview["skipped"], 1)
        self.assertEqual(bridge.schedule()["items"], [keep])
        paused = next(i for i in preview["items"] if i["kind"] == "timer")
        self.assertGreater(paused["paused_s"], 0)
        self.assertEqual(
            maintenance.restore_schedule(self.root, [paused], bridge.schedule), 1
        )
        self.assertEqual(len(list(archive.parent.glob("*.zip"))), 2)
        self.assertEqual(
            maintenance.restore_schedule(self.root, preview["items"], bridge.schedule),
            1,
        )
        self.assertEqual(
            maintenance.preview_schedule(archive, bridge.schedule)["count"], 0
        )
        stop()
        self.start()
        self.assertCountEqual(bridge.schedule()["items"], original)

    def test_bad_archive(self):
        from unittest.mock import Mock

        call = Mock()
        for data in (b"{}", b"[", b"x" * 262145, json.dumps([{}] * 257).encode()):
            with zipfile.ZipFile(self.archive, "w") as z:
                z.writestr("domovoy-schedule/agenda.json", data)
            with self.assertRaises(ValueError):
                maintenance.preview_schedule(self.archive, call)
        with zipfile.ZipFile(self.archive, "w") as z:
            z.writestr("../agenda.json", "[]")
        with self.assertRaises(ValueError):
            maintenance.preview_schedule(self.archive, call)
        with (
            patch.object(services, "backup", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            maintenance.restore_schedule(self.root, [{}], call)
        call.assert_not_called()

    def test_selection(self):
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtWidgets import QApplication, QListWidget

        import panel

        app = QApplication.instance() or QApplication([])
        view = {
            "skipped": 1,
            "items": [
                {"kind": "timer", "paused_s": 30, "label": "Кофе"},
                {
                    "kind": "reminder",
                    "enabled": True,
                    "fire_at": 1893456000,
                    "label": "Почта",
                },
            ],
        }

        def choose():
            dialog = app.activeModalWidget()
            dialog.findChild(QListWidget).item(0).setCheckState(Qt.Unchecked)
            dialog.accept()

        QTimer.singleShot(100, choose)
        self.assertEqual(panel.choose_events(None, view, UTC), view["items"][1:])
        QTimer.singleShot(100, lambda: app.activeModalWidget().reject())
        self.assertEqual(panel.choose_events(None, view, UTC), [])


if __name__ == "__main__":
    unittest.main()
