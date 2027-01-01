"""Qt driver for explicit, local voice sessions."""

import json
from pathlib import Path
import synth
from PySide6.QtCore import QObject, QProcess, Signal

BASE = Path(__file__).resolve().parent
VOICES = {**synth.voices(), "Обычный": "ru", "Низкий": "ru+m3", "Светлый": "ru+f3"}


class Listener(QObject):
    result = Signal(str, str)
    ready = Signal(str)
    hit = Signal()
    decoding = Signal()
    failed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.proc = None
        self.mode = "pause"
        self.identify = False
        self.neural = False
        self.strict = False
        self.keyword = "домовой"
        self.sample = None
        self.label = ""
        self.serial = 0

    def request(self, mode):
        if mode == "pause" and not self.proc:
            return
        if not self.proc:
            p = QProcess(self)
            self.proc = p
            p.readyReadStandardOutput.connect(lambda: self.read(p))
            p.finished.connect(lambda *_: self.lost(p))
            p.errorOccurred.connect(lambda *_: self.lost(p))
            p.start(
                str(BASE / ".venv/bin/python"),
                [str(BASE / "voice.py"), "--session"]
                + (["--neural"] if self.neural else []),
            )
        if self.proc is None:
            return
        self.serial += 1
        self.mode = mode
        self.proc.write(
            (
                json.dumps(
                    {
                        "id": self.serial,
                        "mode": mode,
                        "identify": self.identify,
                        "strict": self.strict,
                        "keyword": self.keyword,
                    }
                )
                + "\n"
            ).encode()
        )

    def read(self, p):
        while self.proc is p and p.canReadLine():
            try:
                e = json.loads(bytes(p.readLine()))
                if e["id"] != self.serial:
                    continue
                mode = self.mode
                if e["event"] == "listening":
                    self.ready.emit(mode)
                elif e["event"] == "decoding":
                    self.decoding.emit()
                elif e["event"] == "hit" and mode == "probe":
                    self.hit.emit()
                elif e["event"] == "result":
                    self.mode = "pause"
                    self.label = e.get("label", "")
                    self.sample = e.get("sample")
                    self.result.emit(mode, e["text"])
            except (ValueError, KeyError, TypeError):
                self.lost(p)

    def lost(self, p):
        if p is self.proc:
            self.close()
            self.failed.emit()

    def close(self):
        p, self.proc = self.proc, None
        self.mode = "pause"
        self.serial += 1
        if p:
            p.closeWriteChannel()
            if p.state() != QProcess.NotRunning and not p.waitForFinished(1200):
                p.kill()
                p.waitForFinished(400)
            p.deleteLater()
