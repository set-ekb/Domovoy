"""Dashboard, private summaries and local speech chunks. Never access user devices."""

import os, unittest, json, tempfile
from datetime import timezone
from pathlib import Path
from unittest.mock import patch

import channels, monitor, synth


class Dashboard(unittest.TestCase):
    def test_counters(self):
        clock = [12]
        sample = monitor.System(lambda: clock[0])
        with patch.object(
            monitor,
            "measure",
            side_effect=[((500, 50), {"ram": 66}), ((700, 100), {"ram": 68})],
        ) as m:
            self.assertIsNone(sample.sample()["cpu"])
            self.assertEqual(sample.sample()["ram"], 66)
            clock[0] += 5
            self.assertEqual(sample.sample()["cpu"], 75)
            self.assertEqual(m.call_count, 2)
            self.assertEqual(list(sample.history), [75])

    def test_summary(self):
        def agenda():
            return {
                "items": [
                    {"kind": "alarm", "enabled": True, "label": "приватно"},
                    {"kind": "timer", "paused_s": 10},
                    {"kind": "reminder", "enabled": False},
                ]
            }

        with patch.object(monitor, "measure", side_effect=OSError):
            data = monitor.phone_info(
                timezone.utc, monitor.System(), agenda, lambda s: s
            )
        self.assertEqual(data["agenda"], dict(timer=1, alarm=1, reminder=0))
        self.assertEqual(data["system"], {})
        self.assertNotIn("приватно", json.dumps(data, ensure_ascii=False))
        with patch.object(channels.bridge, "schedule", agenda):
            m = channels.rpc(
                dict(
                    jsonrpc="2.0",
                    id=1,
                    method="tools/call",
                    params={"name": "schedule"},
                )
            )
        self.assertIn("Таймеров — 1", m["result"]["content"][0]["text"])
        self.assertNotIn("приватно", json.dumps(m, ensure_ascii=False))

    def test_split(self):
        text = "Число 3.14 можно найти в учебнике. Пройдите по ул. Лесной к музею им. Пушкина. Он открыт в субботу."
        parts = synth.parts(text)
        self.assertEqual(len(parts), 2)
        self.assertEqual(" ".join(parts), text)
        with patch.object(synth, "rh_chunk", side_effect=lambda s: [(24000, s)]):
            self.assertEqual([p for _, p in synth.alexander(text)], parts)
        with patch.object(synth, "ROOT", Path("/nonexistent")):
            self.assertEqual(synth.parts(text), [text])

    def test_journal(self):
        j = monitor.Journal(timezone.utc)
        j.add("Личная запись")
        self.assertFalse(j.rows)
        for _ in range(60):
            j.add("На устройстве")
        self.assertEqual(len(j.rows), 50)

    def test_tv_mode(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.dict(os.environ, QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=d),
        ):
            from PySide6.QtWidgets import QApplication
            import panel

            app = QApplication.instance() or QApplication([])
            data = dict(
                watch=dict(running=False, paused=False, elapsed_ms=0),
                ring=None, items=[], now=0, answer=None,
            )
            with (
                patch.object(panel.b, "STATE", Path(d)),
                patch.object(panel.b, "schedule", return_value=data),
                patch.object(panel.characters, "FILE", Path(d) / "characters.json"),
                patch.object(panel.listening.Listener, "request") as request,
            ):
                v = panel.Station()
                try:
                    v.show()
                    app.processEvents()
                    v.tv_mode.click()
                    request.assert_not_called()
                    self.assertTrue(v.listener.strict)
                    self.assertFalse(v.strict.isEnabled())
                    v.wake.click()
                    request.assert_called_with("wake")
                    self.assertFalse(v.library.ducked)
                    v.music_level.setValue(36)
                    v.heard("wake", "домовой")
                    self.assertTrue(v.library.ducked)
                    request.assert_called_with("hear")
                    self.assertTrue(v.tv_turn)
                    v.idle()
                    self.assertFalse(v.library.ducked)
                    request.assert_called_with("wake")
                    self.assertFalse(v.handsfree)
                    v.escape()
                    v.live.click()
                    v.idle()
                    self.assertTrue(v.handsfree)
                    request.assert_called_with("hear")
                    self.assertTrue(v.library.ducked)
                    v.escape()
                    self.assertFalse(v.library.ducked)
                    v.live_start()
                    v.audio_failed()
                    self.assertFalse(v.library.ducked)
                    v.quiet_music.setChecked(False)
                    v.live_start()
                    self.assertFalse(v.library.ducked)
                    v.escape()
                finally:
                    v.close()
                v = panel.Station()
                try:
                    self.assertTrue(v.tv_mode.isChecked())
                    self.assertEqual(v.library.volume_percent, 36)
                    self.assertFalse(v.quiet_music.isChecked())
                    self.assertFalse(v.waiting_name)
                    v.tv_mode.click()
                    self.assertFalse(v.listener.strict)
                    v.strict.click()
                    v.tv_mode.click()
                    v.tv_mode.click()
                    self.assertTrue(v.listener.strict)
                finally:
                    v.close()

    def test_window(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.dict(os.environ, QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=d),
        ):
            from PySide6.QtWidgets import QApplication, QLabel, QPushButton
            from PySide6.QtCore import QTimer
            import panel

            app = QApplication.instance() or QApplication([])
            data = dict(
                watch=dict(running=False, paused=False, elapsed_ms=0),
                ring=None,
                items=[],
                now=0,
                answer=None,
            )
            seen = []

            def inspect():
                dlg = app.activeModalWidget()
                if not dlg:
                    return
                seen.extend(w.text() for w in dlg.findChildren(QLabel))
                for w in dlg.findChildren(QPushButton):
                    if w.text() == "Очистить события":
                        w.click()
                dlg.accept()

            with (
                patch.object(panel.b, "STATE", Path(d)),
                patch.object(panel.b, "schedule", return_value=data),
                patch.object(panel.characters, "FILE", Path(d) / "characters.json"),
            ):
                v = panel.Station()
                try:
                    v.show()
                    v.select(3)
                    v.show_reply("На устройстве", "Личная запись")
                    QTimer.singleShot(350, inspect)
                    monitor.show(v, v.journal)
                    self.assertFalse(v.journal.rows)
                    self.assertTrue(any("Процессор" in x for x in seen))
                    self.assertFalse(any("Личная запись" in x for x in seen))
                finally:
                    v.close()


if __name__ == "__main__":
    unittest.main()
