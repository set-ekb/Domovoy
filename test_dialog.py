"""Run the Qt conversation without microphone access, speaker access or cloud."""

import os, sys, tempfile, time
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
import panel
from test_station import example
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from zoneinfo import ZoneInfo

with tempfile.TemporaryDirectory() as root:
    panel.b.STATE = Path(root)
    panel.characters.FILE = Path(root) / "characters.json"
    panel.weather.read = lambda: example(int(time.time()))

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
            stamp = 1798786800
            panel.weather.read = lambda: example(stamp)
            view.render_weather(stamp)
            view.clock.setText("12:00")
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
    view.hero.clicked.emit()
    app.processEvents()
    assert view.tab == 5 and view.forecast.isVisible()
    view.select(6)
    assert view.tracks.count() == 0
    view.select(4)
    view.arrange(1)
    assert view.hero.layout().itemAt(1).layout().indexOf(view.clock) >= 0
    view.arrange(0)
    view.apply_theme("Хвоя")
    assert "#0e1d20" in view.styleSheet()
    view.apply_theme("Ночь")
    view.switch_profile(view.profile.findText("Инженер"))
    assert panel.characters.load()[0] == "Инженер"
    view.select(0)

    def click_power(confirm):
        dialog = app.activeModalWidget()
        assert dialog.defaultButton().text() == "Отмена"
        if confirm:
            next(
                btn for btn in dialog.buttons() if btn.text() == "Перезагрузить"
            ).click()
        else:
            dialog.reject()

    with patch.object(panel.desktop, "dispatch") as power:
        for accept in (False, True):
            view.cancel.clear()
            QTimer.singleShot(100, lambda accept=accept: click_power(accept))
            view.run("Домовой, перезагрузи компьютер")
            if not accept:
                power.assert_not_called()
        power.assert_called_once_with("omarchy", "system", "reboot")
    print("Dialog PASS")
    view.close()
