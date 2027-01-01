"""UI exercise with isolated prefs, synthetic speech and no system playback."""

import os, sys, tempfile, time, subprocess
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
import panel
from PySide6.QtWidgets import QApplication

with tempfile.TemporaryDirectory() as tmp:
    panel.b.STATE = Path(tmp)
    panel.b.RUNTIME = Path(tmp) / "run"
    d = panel.b.RUNTIME / "domovoy-schedule"
    d.mkdir(parents=True)
    proc = subprocess.Popen(
        ["scheduler/target/release/domovoy-schedule", "--silent-test"],
        env=dict(os.environ, RUNTIME_DIRECTORY=str(d), STATE_DIRECTORY=str(d)),
    )
    try:
        app = QApplication(sys.argv)
        app.setStyle("Fusion")
        app.setStyleSheet(panel.STYLE)
        window = panel.Station()
        window.show()
        app.processEvents()
        window.speak = False
        window.cloud = False

        def wait():
            end = time.monotonic() + 45
            while window.busy and time.monotonic() < end:
                app.processEvents()
                time.sleep(0.05)
            assert not window.busy
            return window.message.toPlainText()

        for size in [(960, 1028), (1920, 1080), (820, 760)]:
            window.resize(*size)
            app.processEvents()
            for tab in [1, 0]:
                window.tabs[tab].click()
                app.processEvents()
                assert window.tab == tab and window.entry.isVisible()
        window.entry.setText("таймер чай на пять минут")
        window.send.click()
        assert "отсчёт пошёл" in wait()
        window.select(1)
        app.processEvents()
        k = next(iter(window.labels))
        window.act("pause", k)
        assert "Пауза" in window.labels[k].text()
        window.act("resume", k)
        window.act("remove", k)
        assert not window.labels
        window.watch_action()
        assert window.last["watch"]["running"]
        window.command("сбрось секундомер")
        window.start("Проверка без сети")
        assert "не отправлен" in wait()
        # Replace only the test process's recording utility with known PCM.
        pcm = subprocess.check_output(
            [".venv/bin/python", "voice.py", "--speech"], input="который час".encode()
        )
        raw = subprocess.check_output(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "s16le",
                "-ar",
                "22050",
                "-i",
                "-",
                "-ar",
                "16000",
                "-f",
                "s16le",
                "-",
            ],
            input=pcm,
        )
        rec = Path(tmp) / "pw-record"
        (Path(tmp) / "sample").write_bytes(raw + b"\0" * 32000)
        rec.write_text('#!/bin/sh\ncat "$(dirname "$0")/sample"\n')
        rec.chmod(0o700)
        with patch.dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"]):
            window.mic.click()
            result = wait()
            print("Recognized local time query:", result)
            assert len(result) == 5 and result[2] == ":"
        window.close()
        print("UI PASS")
    finally:
        proc.terminate()
        proc.wait()
