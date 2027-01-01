"""On-demand local station measurements. No files, account names or labels in reports."""

from collections import deque
from datetime import datetime
from pathlib import Path
import shutil
import time


def measure():
    cpu = Path("/proc/stat").read_text().splitlines()[0].split()
    values = [int(v) for v in cpu[1:9]]
    mem = {
        line.split(":")[0]: int(line.split()[1])
        for line in Path("/proc/meminfo").read_text().splitlines()
    }
    disk = shutil.disk_usage(Path.home())
    temperatures = []
    for sensor in Path("/sys/class/hwmon").glob("hwmon*/name"):
        try:
            if sensor.read_text().strip() == "coretemp":
                temperatures.extend(
                    int(x.read_text()) for x in sensor.parent.glob("temp*_input")
                )
        except (OSError, ValueError):
            continue
    return (sum(values), values[3] + values[4]), {
        "ram": round(100 * (1 - mem["MemAvailable"] / mem["MemTotal"])),
        "free_mb": mem["MemAvailable"] // 1024,
        "disk_gb": round(disk.free / 2**30, 1),
        "temp": round(max(temperatures) / 1000) if temperatures else None,
    }


class System:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.last = None
        self.stamp = None
        self.snapshot = {}
        self.history = deque(maxlen=45)

    def sample(self):
        now = self.clock()
        if self.stamp is not None and now - self.stamp < 1:
            return self.snapshot
        try:
            counters, data = measure()
            data["cpu"] = None
            if self.last and counters[0] > self.last[0]:
                busy = 1 - (counters[1] - self.last[1]) / (counters[0] - self.last[0])
                data["cpu"] = max(0, min(100, round(100 * busy)))
                self.history.append(data["cpu"])
            self.stamp, self.last, self.snapshot = now, counters, data
        except (OSError, ValueError, IndexError, KeyError, ZeroDivisionError):
            self.snapshot = {}
        return self.snapshot


def schedule_counts(agenda):
    try:
        rows = [
            r
            for r in agenda()["items"]
            if r.get("enabled") or r.get("paused_s") is not None or r.get("snooze_at")
        ]
        return {
            k: sum(item["kind"] == k for item in rows)
            for k in ("timer", "alarm", "reminder")
        }
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def totals(agenda):
    counts = schedule_counts(agenda)
    if not counts:
        return "Расписание недоступно."
    return f"Таймеров — {counts['timer']}, будильников — {counts['alarm']}, напоминаний — {counts['reminder']}."


def phone_info(zone, system, agenda, forecast):
    return {
        "time": datetime.now(zone).strftime("%H:%M"),
        "weather": forecast("погода") + " · Open-Meteo",
        "tomorrow": forecast("погода завтра"),
        "system": system.sample(),
        "agenda": schedule_counts(agenda),
    }


class Journal:
    """Only fixed categories may enter the local in-memory list."""

    LABELS = {
        "На устройстве": "Локальный ответ",
        "ChatGPT": "Ответ ChatGPT",
        "Gemini": "Ответ Gemini",
        "Озвучиваю": "Озвучка",
        "Не получилось": "Ошибка запроса",
        "Проверьте озвучку": "Ошибка озвучки",
        "Не расслышал": "Нет речи",
        "Микрофон недоступен": "Ошибка микрофона",
        "Остановлено": "Прервано",
        "Разговор завершён": "Конец разговора",
        "Ожидание выключено": "Микрофон освобождён",
        "Включаю микрофон": "Ожидание имени",
        "Панель открыта": "Панель открыта",
    }

    def __init__(self, zone):
        self.zone = zone
        self.rows = deque(maxlen=50)

    def add(self, caption):
        tag = self.LABELS.get(caption)
        if tag:
            self.rows.appendleft(f"{datetime.now(self.zone):%H:%M:%S}   {tag}")


def show(parent, journal):
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QPushButton, QListWidget

    dialog = QDialog(parent)
    dialog.setWindowTitle("Домовой · Состояние станции")
    dialog.resize(630, 570)
    box = QVBoxLayout(dialog)
    box.setContentsMargins(24, 20, 24, 20)
    box.setSpacing(12)
    stats = QLabel()
    stats.setWordWrap(True)
    stats.setTextFormat(Qt.PlainText)
    chart = QLabel()
    chart.setStyleSheet("font: 18px monospace;color:#ffb377")
    chart.setAccessibleName("Загрузка процессора по времени")
    box.addWidget(stats)
    box.addWidget(chart)
    box.addWidget(QLabel("События сеанса · без текста разговоров"))
    events = QListWidget()
    events.addItems(list(journal.rows))
    box.addWidget(events, 1)
    clear = QPushButton("Очистить события")

    def erase():
        journal.rows.clear()
        events.clear()

    clear.clicked.connect(erase)
    box.addWidget(clear)
    done = QPushButton("Закрыть")
    done.clicked.connect(dialog.accept)
    box.addWidget(done)
    sampler = System()

    def refresh():
        d = sampler.sample()
        if not d:
            stats.setText("Нет данных о нагрузке")
            return
        cpu = "…" if d["cpu"] is None else str(d["cpu"]) + "%"
        temp = "—" if d["temp"] is None else str(d["temp"]) + " °C"
        stats.setText(
            f"Процессор   {cpu}      Температура   {temp}\nПамять   {d['ram']}%      Свободно   {d['free_mb']} МБ\nНа диске свободно   {d['disk_gb']} ГБ"
        )
        chart.setText(
            "".join("▁▂▃▄▅▆▇█"[min(7, v * 8 // 101)] for v in sampler.history)
            or "Собираю данные…"
        )

    refresh()
    timer = QTimer(dialog)
    timer.timeout.connect(refresh)
    timer.start(2000)
    try:
        dialog.exec()
    finally:
        timer.stop()
        dialog.deleteLater()
