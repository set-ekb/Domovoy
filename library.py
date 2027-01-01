"""Local file queue. Load Qt Multimedia only on first playback."""

from pathlib import Path
import json
import os
import tempfile
from PySide6.QtCore import QObject, QUrl, Signal

FORMATS = {".wav", ".ogg", ".flac", ".opus", ".mp3", ".m4a", ".aac"}


class Queue(QObject):
    changed = Signal(str)

    def __init__(self, parent, state):
        super().__init__(parent)
        self.path = state / "domovoy/library.json"
        self.index = -1
        self.player = None
        self.output = None
        self.volume_percent = 42
        self.ducked = False
        self.files = []
        try:
            data = json.loads(self.path.read_text())
            if isinstance(data, list):
                self.files = [
                    Path(p)
                    for p in data[:500]
                    if isinstance(p, str)
                    and Path(p).is_absolute()
                    and Path(p).suffix.lower() in FORMATS
                ]
        except (OSError, ValueError):
            pass

    def save(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=self.path.parent, delete=False) as f:
            json.dump([str(p) for p in self.files], f, ensure_ascii=False)
        os.replace(f.name, self.path)

    def include(self, paths):
        for p in paths:
            file = Path(p).resolve()
            if (
                file.suffix.lower() in FORMATS
                and file.is_file()
                and file not in self.files
                and len(self.files) < 500
            ):
                self.files.append(file)
        self.save()

    def set_volume(self, percent):
        self.volume_percent = max(0, min(100, int(percent)))
        if self.output is not None:
            scale = 0.25 if self.ducked else 1.0
            self.output.setVolume(scale * self.volume_percent / 100)

    def duck(self, active):
        """Change only this Qt output. Never touch the system sink or alarms."""
        if self.ducked != active:
            self.ducked = active
            self.set_volume(self.volume_percent)

    def play(self, index):
        if not 0 <= index < len(self.files):
            return
        path = self.files[index]
        if not path.is_file():
            self.changed.emit("Файл недоступен")
            return
        if not self.player:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

            self.output = QAudioOutput(self)
            self.set_volume(self.volume_percent)
            self.player = QMediaPlayer(self)
            self.player.setAudioOutput(self.output)
            self.player.errorOccurred.connect(
                lambda *_: self.changed.emit("Не удалось открыть запись")
            )
            self.player.mediaStatusChanged.connect(self.media_status)
        self.index = index
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()
        self.changed.emit(path.stem)

    def media_status(self, status):
        from PySide6.QtMultimedia import QMediaPlayer

        if status == QMediaPlayer.EndOfMedia:
            if self.index + 1 < len(self.files):
                self.play(self.index + 1)
            else:
                self.changed.emit("Очередь завершена")

    def control(self, cmd):
        if not self.files:
            self.changed.emit("Сначала добавь записи в медиатеку.")
            return
        if cmd in ("Next", "Previous"):
            self.play((self.index + (1 if cmd == "Next" else -1)) % len(self.files))
        elif cmd == "Play":
            if self.index < 0:
                self.play(0)
            else:
                self.player.play()
                self.changed.emit(self.files[self.index].stem)
        elif cmd == "Pause" and self.player:
            self.player.pause()
            self.changed.emit("Пауза · " + self.files[self.index].stem)
        elif cmd == "Stop" and self.player:
            self.player.stop()
            self.changed.emit("Воспроизведение остановлено")

    def clear(self):
        self.control("Stop")
        self.files.clear()
        self.index = -1
        self.save()
        self.changed.emit("Очередь очищена. Файлы остались на диске.")
