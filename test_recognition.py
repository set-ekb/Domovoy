"""Synthetic input only. No microphone, speech playback or cloud requests."""

import json, os, select, subprocess as sp, tempfile, time
from pathlib import Path
import unittest
import ear
from test_wake import phrase


class SpeechText(unittest.TestCase):
    def test_weather(self):
        import synth

        self.assertEqual(
            synth.normal("На 08:05. −21°, ощущается как -24°C. Ветер 2,5 м/с."),
            "На 8 ноль 5. минус 21 градус, ощущается как минус 24 градуса. Ветер 2,5 метра в секунду.",
        )
        self.assertEqual(
            synth.normal("12:00, 11°, 1 м/с"), "12 ровно, 11 градусов, 1 метр в секунду"
        )


class Recognition(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.d = Path(folder.name)
        self.fake = self.d / "pw-record"
        self.fake.write_text(
            '#!/bin/sh\ncd "$(dirname "$0")"\ndate +%s%N >stamp\ncat sample\nexec sleep 50\n'
        )
        self.fake.chmod(0o700)
        self.env = dict(
            os.environ,
            PATH=folder.name + os.pathsep + os.environ["PATH"],
            XDG_CONFIG_HOME=folder.name,
        )
        self.sample = self.d / "sample"
        self.stamp = self.d / "stamp"
        self.cmd = [".venv/bin/python", "voice.py"]

    def test_startup(self):
        self.sample.write_bytes(phrase("который час"))
        t = time.time()
        with sp.Popen(self.cmd + ["--listen"], env=self.env, stdout=sp.PIPE) as p:
            assert p.stdout.readline()
            delay = int(self.stamp.read_text()) / 1e9 - t
            self.assertEqual(
                json.loads(p.communicate(timeout=40)[0])["text"], "который час"
            )
            print("Vosk input opened", round(delay, 2), flush=True)

    @unittest.skipUnless(ear.available(), "optional Zipformer")
    def test_neural(self):
        data = [
            ("который час", phrase("который час")),
            ("стоп", phrase("стоп")),
            ("", bytes(12 * 32000)),
        ]
        import synth

        if synth.FAST in synth.voices():
            from tools.check_speech import sample

            data.append(("стоп", sample("стоп")))
        p = sp.Popen(
            self.cmd + ["--session", "--neural"],
            stdin=sp.PIPE,
            stdout=sp.PIPE,
            env=self.env,
            bufsize=0,
        )

        def next_event(kind):
            self.assertTrue(select.select([p.stdout], [], [], 55)[0])
            event = json.loads(p.stdout.readline())
            self.assertEqual(event["event"], kind)
            return event

        try:
            p.stdin.write(b'{"id":1,"mode":"warm"}\n')
            time.sleep(0.35)
            self.assertFalse(self.stamp.exists())
            for i, (expected, sound) in enumerate(data):
                self.sample.write_bytes(sound)
                t = time.time()
                p.stdin.write((json.dumps(dict(id=i + 2, mode="hear")) + "\n").encode())
                next_event("listening")
                next_event("decoding")
                result = next_event("result")
                print(
                    "Zipformer",
                    expected,
                    result["text"],
                    "open",
                    round(int(self.stamp.read_text()) / 1e9 - t, 2),
                    "total",
                    round(time.time() - t, 2),
                    flush=True,
                )
                self.assertEqual(result["text"], expected)
        finally:
            p.stdin.close()
            p.wait(timeout=12)
            p.stdout.close()

    @unittest.skipUnless(ear.available(), "optional Zipformer")
    def test_f4_in_panel(self):
        from unittest.mock import patch
        import synth

        self.sample.write_bytes(phrase("который час"))
        output = self.d / "pw-play"
        output.write_text(
            '#!/bin/sh\ncd "$(dirname "$0")"\nprintf "%s\\n" "$*" >>calls\ncat >>played\n'
        )
        output.chmod(0o700)
        with patch.dict(
            os.environ,
            PATH=self.env["PATH"],
            QT_QPA_PLATFORM="offscreen",
            XDG_CONFIG_HOME=str(self.d),
        ):
            from PySide6.QtWidgets import QApplication
            from PySide6.QtCore import QSettings
            import panel

            app = QApplication.instance() or QApplication([])
            cfg = QSettings(str(self.d / "domovoy/panel.ini"), QSettings.IniFormat)
            cfg.setValue("enhancedInput", True)
            cfg.setValue("cloud", False)
            cfg.setValue("voice", synth.NATURAL)
            cfg.setValue("speech", synth.NATURAL in synth.voices())
            cfg.sync()
            with (
                patch.object(panel.b, "STATE", self.d),
                patch.object(panel.characters, "FILE", self.d / "style.json"),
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
            ):
                v = panel.Station()
                v.show()
                try:
                    app.processEvents()
                    self.assertTrue(v.listener.neural)
                    self.assertFalse(self.stamp.exists())
                    v.mic.click()
                    end = time.monotonic() + 100
                    while v.busy and time.monotonic() < end:
                        app.processEvents()
                        time.sleep(0.03)
                    self.assertFalse(v.busy)
                    self.assertRegex(v.message.toPlainText(), r"^\d\d:\d\d$")
                    self.assertEqual(v.listener.mode, "pause")
                    if v.speak:
                        self.assertIn("--rate=22050", (self.d / "calls").read_text())
                        self.assertGreater((self.d / "played").stat().st_size, 4000)
                    v.mic.click()
                    v.escape()
                    self.assertFalse(v.busy)
                finally:
                    v.close()


if __name__ == "__main__":
    unittest.main()
