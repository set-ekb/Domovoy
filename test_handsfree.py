"""Simulated Qt conversation, no real microphone, playback, or network."""

import tempfile, os, subprocess as sp, time
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
import panel
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    panel.b.STATE = folder
    panel.characters.FILE = folder / "characters.json"
    panel.b.schedule = lambda *a, **kw: dict(
        watch=dict(running=False, paused=False, elapsed_ms=0),
        ring=None,
        items=[],
        now=0,
        answer=None,
    )
    for i, phrase in enumerate(
        ["домовой", "который час", "стоп", "домовой который час"]
    ):
        pcm = sp.check_output(
            [".venv/bin/python", "voice.py", "--speech"], input=phrase.encode()
        )
        raw = sp.check_output(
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
        (folder / str(i)).write_bytes(bytes(8000) + raw + bytes(64000))
    fake = folder / "pw-record"
    fake.write_text("""#!/bin/sh
cd "$(dirname "$0")"
n=$(cat counter)
echo $((n+1)) >counter
case "$n" in 0) cat 0;; 1|2|3|4|10) cat 1;; 5|12) cat 2;; 11|20) cat 3;; esac
exec sleep 120
""")
    fake.chmod(0o700)
    player = folder / "pw-play"
    player.write_text(
        '#!/bin/sh\ncd "$(dirname "$0")"\ncat >/dev/null\necho played >>plays\nexec sleep 100\n'
    )
    player.chmod(0o700)
    (folder / "counter").write_text("0")
    os.environ["PATH"] = tmp + os.pathsep + os.environ["PATH"]
    app = QApplication([])
    app.setStyleSheet(panel.STYLE)
    v = panel.Station()
    v.cloud = v.speak = False
    v.show()
    events = []
    v.listener.result.connect(lambda m, t: events.append((m, t)))
    assert v.listener.proc is None
    v.wake.click()
    try:
        end = time.monotonic() + 90
        while time.monotonic() < end:
            app.processEvents()
            if len(events) >= 6 and not v.busy:
                break
            time.sleep(0.02)
        print(events, v.caption.text(), v.message.toPlainText())
        assert events == [
            ("wake", "домовой"),
            *[("hear", "который час")] * 4,
            ("hear", "стоп"),
        ]
        assert v.listener.mode == "wake" and not v.busy
        v.escape()
        assert v.listener.proc is None and not v.waiting_name
        # Interrupt a long simulated playback, hand the rest to the recognizer,
        # then stop the second reply without starting another request.
        events.clear()
        (folder / "counter").write_text("10")
        v.speak = True
        v.live_start()
        end = time.monotonic() + 90
        while time.monotonic() < end:
            app.processEvents()
            if not v.busy:
                break
            time.sleep(0.02)
        print("Interrupt", events, flush=True)
        assert events == [
            ("hear", "который час"),
            ("barge", "домовой"),
            ("hear", "который час"),
            ("barge", "стоп"),
        ]
        assert not v.busy and v.listener.proc is None
        assert len((folder / "plays").read_text().splitlines()) == 2
        v.speak = False

        # In the microphone test even a valid command must not enter the main session.
        events.clear()
        (folder / "counter").write_text("20")
        results = []
        watcher = QTimer()
        end = time.monotonic() + 90

        def inspect():
            dialog = app.activeModalWidget()
            if not dialog:
                return
            for button in dialog.findChildren(QPushButton):
                if button.text() == "Начать на 30 с" and button.isEnabled():
                    button.click()
            for label in dialog.findChildren(QLabel):
                if label.text().startswith("За 30 с"):
                    results.append(label.text())
                    dialog.reject()
                    return
            if time.monotonic() > end:
                dialog.reject()

        watcher.timeout.connect(inspect)
        watcher.start(100)
        with patch.object(v, "start") as start:
            v.probe.click()
            start.assert_not_called()
        watcher.stop()
        print("Mic test", results, flush=True)
        assert len(results) == 1 and "— 1." in results[0] and events == []
        assert not v.busy and not v.waiting_name and v.listener.proc is None
        with patch.object(v.listener, "request") as req:
            v.live_start()
            v.escape()
            assert not v.busy and not v.handsfree
            v.live_start()
            v.receiving = False
            v.show_reply("Озвучиваю", "")
            req.assert_called_with("barge")
            v.heard("barge", "стоп")
            assert v.cancel.is_set() and not v.handsfree
            v.idle()
            v.live_start()
            v.audio_failed()
            assert not v.busy and not v.handsfree
    finally:
        v.close()
print("Handsfree PASS")
