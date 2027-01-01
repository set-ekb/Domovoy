"""Simulated Qt conversation, no real microphone, playback, or network."""

import tempfile, os, subprocess as sp, time
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
import panel
from PySide6.QtWidgets import QApplication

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
    for i, phrase in enumerate(["домовой", "который час", "стоп"]):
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
case "$n" in 0) cat 0;; 1|2|3|4) cat 1;; 5) cat 2;; esac
exec sleep 120
""")
    fake.chmod(0o700)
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
