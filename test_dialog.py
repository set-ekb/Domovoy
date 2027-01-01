"""Run the Qt conversation without microphone access, speaker access or cloud."""

import os, sys, tempfile, time
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
import panel
from PySide6.QtWidgets import QApplication
from zoneinfo import ZoneInfo

with tempfile.TemporaryDirectory() as root:
    panel.b.STATE = Path(root)
    panel.b.zone = lambda: ZoneInfo("Asia/Yekaterinburg")
    data = dict(
        watch=dict(running=False, paused=False, elapsed_ms=0),
        ring=None,
        items=[],
        now=0,
    )
    panel.b.schedule = lambda *a, **kw: dict(data, answer=None)
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(panel.STYLE)
    view = panel.Station()
    view.speak = False
    view.cloud = False
    view.show()
    app.processEvents()
    for i in (0, 3):
        view.select(i)
        app.processEvents()
        if "--sample" in sys.argv:
            view.timer.stop()
            view.clock.setText("20:45")
            view.date.setText("Пятница, 1 января")
            view.entry.setFocus()
            app.processEvents()
            p = Path("docs/preview.webp" if not i else "snapshots/services.webp")
            p.parent.mkdir(exist_ok=True)
            assert view.grab().save(str(p), "WEBP", 87)
    view.select(0)
    app.processEvents()

    def one_dialog(messages):
        script = Path(root) / "mic.py"
        script.write_text("""import json,sys
from pathlib import Path
p=Path(__file__).with_suffix('.json')
q=json.loads(p.read_text())
print('ready',flush=True)
print(json.dumps({'text':q.pop(0)}),flush=True)
p.write_text(json.dumps(q))
""")
        import json, subprocess

        seq = script.with_suffix(".json")
        seq.write_text(json.dumps(messages))
        real = subprocess.Popen

        def mock(args, **kw):
            assert args[-1] == "--listen"
            return real([sys.executable, str(script)], **kw)

        with (
            patch("subprocess.Popen", side_effect=mock),
            patch.object(view, "isActiveWindow", return_value=True),
        ):
            view.dialog.click()
            end = time.monotonic() + 12
            while view.busy and time.monotonic() < end:
                app.processEvents()
                time.sleep(0.03)
            assert not view.busy
        return json.loads(seq.read_text())

    assert one_dialog(["который час"] * 4) == ["который час"], (
        view.message.toPlainText()
    )
    assert one_dialog(["стоп", "дальше"]) == ["дальше"]
    assert view.caption.text() == "Диалог завершён"
    print("Dialog PASS")
    view.close()
