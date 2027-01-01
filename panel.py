#!/usr/bin/python3
"""Домовой · desktop station. Qt paints only changed regions."""

import sys, os, json, threading, subprocess as sp, signal
from datetime import datetime
from pathlib import Path
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QFrame,
    QLabel,
    QPushButton,
    QLineEdit,
    QStackedWidget,
    QScrollArea,
    QCheckBox,
    QSizePolicy,
    QSlider,
    QTimeEdit,
    QSpinBox,
    QTextBrowser,
    QMessageBox,
    QInputDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QListWidget,
    QListWidgetItem,
)
from PySide6.QtCore import Qt, QSize, QTimer, Signal, QSettings, QElapsedTimer, QTime
from PySide6.QtGui import QKeySequence, QShortcut, QPixmap
from scene import Landscape, icon
import bridge as b
import listening, speakers, ear, synth, spoken
import vision, screen_view
import wake, recaps, sqlite3, monitor
import station_controls
from PySide6.QtCore import QProcess
import library, maintenance, remote
import services, desktop, weather, characters
from zoneinfo import ZoneInfo

os.chdir(b.BASE)
PEACH = "#ffab70"
FONT = "Adwaita Sans"
STYLE = """
QWidget{background:transparent;color:#faf6f2;font: 19px "Adwaita Sans";}
QWidget#body,QDialog{background:#101115;}
QFrame#card{background:#1c1d24;border:1px solid #30313a;border-radius:22px;}
QComboBox,QPushButton,QLineEdit{background:#292b34;border:1px solid #363842;border-radius:15px;padding:0 16px;min-height:48px;font-weight:600;}
QComboBox QAbstractItemView,QInputDialog QPlainTextEdit{background:#222430;color:#f8f5f0;selection-background-color:#774834;}
QPushButton:hover{background:#383b47;}
QPushButton:focus,QLineEdit:focus {border:2px solid #ffb384;}
QPushButton:disabled{color:#999ba5;background:#24252c;}
QPushButton:checked{background:#412b23;color:#ffb37e;border:1px solid #73442d;}
QPushButton#primary{background:#ffac72;color:#2b190d;border:0;font-weight:750;font-size:20px;}
QPushButton#primary:hover{background:#ffc18c;}
QPushButton#primary:disabled{background:#79543b;color:#f2dfd2;}
QPushButton#square{min-width:48px;max-width:48px;padding:0;}
QLineEdit{background:#14151a;font-weight:400;selection-background-color:#754529;}
QPlainTextEdit,QTextBrowser,QScrollArea{border:0;background:transparent;}
QScrollBar:vertical{width:7px;background:transparent;}
QScrollBar::handle:vertical{background:#545461;min-height:30px;border-radius:3px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}
QCheckBox{spacing:14px;}
QCheckBox::indicator{width:27px;height:27px;border-radius:9px;background:#383a44;border:1px solid #656777;}
QCheckBox::indicator:checked{background:#ffac72;border:6px solid #60412c;width:17px;height:17px;}
"""


def row(gap=12):
    l = QHBoxLayout()
    l.setSpacing(gap)
    l.setContentsMargins(0, 0, 0, 0)
    return l


def column(widget, pad=0, gap=12):
    v = QVBoxLayout(widget)
    v.setContentsMargins(pad, pad, pad, pad)
    v.setSpacing(gap)
    return v


def label(text, size=19, color="#f8f5f0", weight=500):
    x = QLabel(text)
    x.setTextFormat(Qt.PlainText)
    x.setStyleSheet(f"color:{color};font-size:{size}px;font-weight:{weight}")
    return x


def button(title, fn, symbol=None, style=""):
    x = QPushButton(title)
    x.setObjectName(style)
    x.setCursor(Qt.PointingHandCursor)
    x.clicked.connect(lambda checked=False: fn())
    if symbol:
        x.setIcon(icon(symbol, "#2b190d" if style == "primary" else "#f0e8e1"))
        x.setIconSize(QSize(23, 23))
    if title:
        x.setAccessibleName(title)
    return x


def card(parent, pad=20):
    x = QFrame()
    x.setObjectName("card")
    parent.addWidget(x)
    return column(x, pad)


def dur(total):
    t = max(0, int(total))
    m, s = divmod(t, 60)
    h, m = divmod(m, 60)
    return (f"{h}:" if h else "") + f"{m:02}:{s:02}"


def title(i):
    return (
        i["label"]
        or {"alarm": "Будильник", "timer": "Таймер", "reminder": "Напоминание"}[
            i["kind"]
        ]
    )


def when(i, now, zone):
    if i["paused_s"] is not None:
        return "Пауза  " + dur(i["paused_s"])
    if i["kind"] == "timer":
        return dur(i["fire_at"] - now)
    at = datetime.fromtimestamp(i["snooze_at"] or i["fire_at"], zone)
    ds = i.get("repeat_days") or []
    day = {tuple(range(5)): "Пн–Пт", (5, 6): "Сб–Вс", tuple(range(7)): "Ежедневно"}.get(
        tuple(ds), at.strftime("%d.%m")
    )
    return day + "   " + at.strftime("%H:%M")


def brief(t, n=48):
    return t if len(t) <= n else t[: n - 1] + "…"


def choose_events(parent, preview, zone):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Домовой · вернуть расписание")
    dialog.resize(730, 530)
    box = column(dialog, 20, 14)
    info = label(
        "Выбери события. Пропущено повторов, выключенных и истёкших записей — "
        + str(preview["skipped"])
        + ". Перед добавлением создам копию. Текущие записи останутся на месте.",
        18,
    )
    info.setWordWrap(True)
    box.addWidget(info)
    view = QListWidget()
    view.setAccessibleName("События из архива")
    view.setStyleSheet(
        "QListWidget{background:#1c1d24;border-radius:14px;}"
        "QListWidget::item{padding:10px;} QListWidget::indicator{width:24px;height:24px;}"
    )
    kinds = {"timer": "Таймер", "alarm": "Будильник", "reminder": "Напоминание"}
    for item in preview["items"]:
        if item.get("paused_s") is not None:
            stamp = "Пауза " + dur(item["paused_s"])
        else:
            deadlines = [item["fire_at"]] if item["enabled"] else []
            if item.get("snooze_at"):
                deadlines.append(item["snooze_at"])
            stamp = datetime.fromtimestamp(min(deadlines), zone).strftime("%d.%m.%Y %H:%M:%S")
        if item.get("repeat_days") or item.get("reminder_interval"):
            stamp += " · повтор"
        text = " · ".join(filter(None, [kinds[item["kind"]], stamp, item["label"]]))
        row_item = QListWidgetItem(text, view)
        row_item.setCheckState(Qt.Checked)
    box.addWidget(view, 1)
    buttons = row()
    buttons.addWidget(button("Отмена", dialog.reject), 1)
    buttons.addWidget(button("Добавить выбранные", dialog.accept), 1)
    box.addLayout(buttons)
    try:
        if dialog.exec() != QDialog.Accepted:
            return []
        return [
            obj for n, obj in enumerate(preview["items"])
            if view.item(n).checkState() == Qt.Checked
        ]
    finally:
        dialog.deleteLater()


class Station(QWidget):
    notice = Signal(str, str)
    partial_answer = Signal(str)
    finished = Signal()
    power_requested = Signal(str)
    weather_requested = Signal()
    media_requested = Signal(str)
    track_requested = Signal(int)
    page_requested = Signal(int)

    def __init__(self):
        super().__init__()
        self.setObjectName("body")
        self.setWindowTitle("Домовой • NUC")
        self.setWindowIcon(icon("home", PEACH))
        self.resize(960, 1000)
        self.setMinimumSize(760, 690)
        self.config = QSettings(
            str(b.STATE / "domovoy" / "panel.ini"), QSettings.IniFormat
        )
        self.speak = self.config.value("speech", True, type=bool)
        self.cloud = self.config.value("cloud", True, type=bool)
        self.conversation = services.Conversation()
        self.conversation.auto_recaps = self.config.value(
            "autoRecaps", False, type=bool
        )
        self.dialog_left = 0
        self.handsfree = False
        self.waiting_name = False
        self.tv_turn = False
        self.receiving = False
        self.relisten = False
        self.listener = listening.Listener(self)
        self.single = False
        try:
            self.listener.keyword = wake.name(self.config.value("wakeName", wake.SHORT))
        except ValueError:
            self.listener.keyword = wake.SHORT
        self.listener.neural = ear.available() and self.config.value(
            "enhancedInput", False, type=bool
        )
        self.listener.decoding.connect(lambda: self.caption.setText("Распознаю речь…"))
        self.enrolling = ""
        self.listener.ready.connect(self.hearing)
        self.listener.result.connect(self.heard)
        self.listener.failed.connect(self.audio_failed)
        self.voice_name = self.config.value("voice", "Обычный")
        if self.voice_name not in listening.VOICES:
            self.voice_name = "Обычный"
        self.provider = self.config.value("provider", "ChatGPT")
        self.zone = b.zone()
        self.journal = monitor.Journal(self.zone)
        self.journal.add("Панель открыта")
        self.key = None
        self.labels = {}
        self.last = {}
        self.process = None
        self.worker = None
        self.voice_volume = 0.45
        self.busy = False
        self.cancel = threading.Event()
        self.tab = 0
        self.pending = None
        self.pending_frame = None
        self.notice.connect(self.show_reply)
        self.partial_answer.connect(self.show_partial)
        self.power_requested.connect(self.confirm_power)
        self.weather_requested.connect(self.open_forecast)
        self.library = library.Queue(self, b.STATE)
        self.media_requested.connect(self.library.control)
        self.track_requested.connect(self.library.play)
        self.page_requested.connect(self.select)
        self.weather_minute = None
        self.finished.connect(self.idle)
        outer = column(self, 0, 0)
        wrapper = QWidget()
        wrapper.setMaximumWidth(1300)
        outer.addWidget(wrapper, 1, Qt.AlignHCenter)
        wrapper.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.wrapper = wrapper
        main = column(wrapper, 24, 16)
        head = row()
        logo = QLabel()
        logo.setPixmap(icon("home", PEACH).pixmap(36, 36))
        head.addWidget(logo)
        head.addWidget(label("Домовой", 30, weight=750))
        head.addStretch()
        self.status = label("Подключение", 16, "#a4b3c9")
        head.addWidget(self.status)
        self.wake = button("Ждать имя", self.toggle_name, "mic")
        self.wake.setCheckable(True)
        self.wake.setToolTip(
            "Локальное ожидание имени. Имя и вопрос можно произнести одной фразой. Esc выключает микрофон."
        )
        head.addWidget(self.wake)
        self.sound = button("", self.toggle_speech, None, "square")
        self.update_sound()
        head.addWidget(self.sound)
        self.gear = button(
            "", lambda: self.select(0 if self.tab == 4 else 4), "tune", "square"
        )
        self.gear.setToolTip("Настройки")
        self.gear.setAccessibleName("Настройки")
        head.addWidget(self.gear)
        main.addLayout(head)
        self.hero = Landscape()
        self.hero.setFixedHeight(230)
        self.hero.setToolTip("Нажми, чтобы открыть прогноз на неделю  ·  F8")
        self.hero.setCursor(Qt.PointingHandCursor)
        self.hero.clicked.connect(self.toggle_weather)
        hero_layout = row(16)
        self.hero.setLayout(hero_layout)
        hero_layout.setContentsMargins(26, 6, 10, 6)
        h = QVBoxLayout()
        h.setSpacing(0)
        h.addStretch()
        self.date = label("", 19, "#ffcdac", 600)
        self.clock = label("", 72, "#fffaf2", 650)
        self.place = label("", 16, "#d3cfda")
        h.addWidget(self.date)
        h.addWidget(self.clock)
        h.addWidget(self.place)
        h.addStretch()
        hero_layout.addLayout(h)
        sky = QVBoxLayout()
        sky.setSpacing(3)
        sky.addStretch()
        self.sky = label("", 20, "#ffcdac", 650)
        self.temp = label("", 44, "#fffaf2", 700)
        self.feels = label("", 17, "#fcf7f0")
        self.updated = label("", 15, "#e0e2ed")
        for field in [self.sky, self.temp, self.feels, self.updated]:
            sky.addWidget(field)
        sky.addStretch()
        hero_layout.addLayout(sky)
        hero_layout.addStretch()
        main.addWidget(self.hero)
        nav = row(10)
        self.tabs = []
        for n, (name, shape) in enumerate(
            [
                ("Главная", "chat"),
                ("Расписание", "timer"),
                ("Заметки", "notes"),
                ("Сервисы", "home"),
            ]
        ):
            tab = button(" " + name, lambda n=n: self.select(n), shape)
            tab.setCheckable(True)
            nav.addWidget(tab, 1)
            self.tabs.append(tab)
        main.addLayout(nav)
        self.alert = QFrame()
        self.alert.setObjectName("card")
        ring = row()
        ring.setContentsMargins(12, 8, 12, 8)
        self.alert.setLayout(ring)
        self.alerttext = label("", 18, PEACH, 700)
        ring.addWidget(self.alerttext, 1)
        self.defer = button("Ещё 5 мин", lambda: self.act("snooze"))
        ring.addWidget(self.defer)
        ring.addWidget(button("Стоп", lambda: self.act("dismiss"), "stop", "primary"))
        self.alert.hide()
        main.addWidget(self.alert)
        self.stack = QStackedWidget()
        main.addWidget(self.stack, 1)
        pages = []
        for i in range(7):
            w = QWidget()
            pages.append(column(w, 0, 12))
            self.stack.addWidget(w)
        home, sched, notes, tools_page, settings_page, forecast, music = pages

        def scroll(page):
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            content = QWidget()
            lay = column(content, 0, 10)
            area.setWidget(content)
            page.addWidget(area, 1)
            return lay

        tools = scroll(tools_page)
        settings = scroll(settings_page)
        self.playing = label("Медиатека · локальные записи", 20, PEACH, 700)
        self.library.changed.connect(self.update_playing)
        music.addWidget(self.playing)
        self.tracks = QListWidget()
        self.tracks.setStyleSheet(
            "QListWidget{background:#1c1d24;border-radius:16px;padding:8px} QListWidget::item{padding:10px} QListWidget::item:selected{background:#584237;border-radius:10px}"
        )
        self.tracks.itemActivated.connect(
            lambda item: self.library.play(self.tracks.row(item))
        )
        self.draw_queue()
        music.addWidget(self.tracks, 1)
        controls = row(8)
        for title, cmd in [
            ("Назад", "Previous"),
            ("Играть", "Play"),
            ("Пауза", "Pause"),
            ("Далее", "Next"),
            ("Стоп", "Stop"),
        ]:
            controls.addWidget(button(title, lambda cmd=cmd: self.play_key(cmd)), 1)
        music.addLayout(controls)
        gain = row()
        self.music_level = QSlider(Qt.Horizontal)
        self.music_level.setRange(0, 100)
        self.music_level.setAccessibleName("Громкость медиатеки")
        self.music_level.setStyleSheet(
            "QSlider::groove:horizontal{height:6px;background:#3b3d49;border-radius:3px}"
            "QSlider::sub-page:horizontal{background:#ffab70;border-radius:3px}"
            "QSlider::handle:horizontal{width:20px;margin:-7px 0;border-radius:10px;background:#ffd4b3}"
        )
        self.music_level.setValue(self.config.value("musicVolume", 42, type=int))
        level_text = label("", 18, PEACH, 650)
        level_text.setFixedWidth(64)
        def set_level(percent):
            self.library.set_volume(percent)
            level_text.setText(f"{percent}%")
        self.music_level.valueChanged.connect(set_level)
        self.music_level.valueChanged.connect(lambda v: self.config.setValue("musicVolume", v))
        set_level(self.music_level.value())
        gain.addWidget(label("Музыка", 18))
        gain.addWidget(self.music_level, 1)
        gain.addWidget(level_text)
        self.quiet_music = QCheckBox("Тише при разговоре")
        self.quiet_music.setChecked(self.config.value("quietMusic", True, type=bool))
        self.quiet_music.toggled.connect(self.quiet_changed)
        gain.addWidget(self.quiet_music)
        music.addLayout(gain)
        library_actions = row(8)
        library_actions.addWidget(button("Добавить файлы", self.pick_music, "plus"))
        library_actions.addWidget(button("Очистить очередь", self.clear_tracks))
        library_actions.addWidget(button("Сервисы", lambda: self.select(3), "back"))
        music.addLayout(library_actions)
        external = row()
        external.addWidget(button("YouTube ↗", lambda: self.start("открой ютуб")), 1)
        external.addWidget(
            button("Яндекс Музыка ↗", lambda: self.start("открой яндекс музыку")), 1
        )
        external.addWidget(button("Вывод звука", lambda: station_controls.sound(self)))
        music.addLayout(external)
        self.forecast = QScrollArea()
        self.forecast.setWidgetResizable(True)
        self.forecast.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        forecast.addWidget(self.forecast, 1)
        chat = card(home)
        self.caption = label("Готов к разговору", 18, PEACH, 700)
        self.caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        conversation_bar = row()
        conversation_bar.addWidget(self.caption, 1)
        self.dialog = button("Диалог ×3", self.dialog_start, "chat")
        self.dialog.setToolTip(
            "До трёх голосовых реплик. После ответа микрофон включается снова. Стоп — Esc."
        )
        self.live = button("Разговор", self.live_start, "mic")
        self.live.setToolTip(
            "Без ограничения числа реплик. Пауза 12 секунд завершит разговор. Во время ответа скажи «стоп»."
        )
        conversation_bar.addWidget(self.live)
        conversation_bar.addWidget(self.dialog)
        self.clear = button("Очистить", self.reset_chat)
        conversation_bar.addWidget(self.clear)
        chat.addLayout(conversation_bar)
        self.message = QTextBrowser()
        self.message.setOpenExternalLinks(False)
        self.message.setStyleSheet("font-size:24px;color:#f7f5f4;")
        self.message.setMinimumHeight(68)
        self.message.setPlainText("Нажми «Говорить» или напиши вопрос.")
        chat.addWidget(self.message, 1)
        home.setStretch(0, 1)
        self.quick = row(8)
        for text, cmd in [
            ("Чай · 5 мин", "таймер чай на пять минут"),
            ("Секундомер", "запусти секундомер"),
            ("Прогноз · F8", None),
        ]:
            self.quick.addWidget(
                button(
                    text, (lambda q=cmd: self.start(q)) if cmd else self.toggle_weather
                ),
                1,
            )
        home.addLayout(self.quick)
        self.next = button("Открыть расписание", lambda: self.select(1), "bell")
        home.addWidget(self.next)
        bar = row()
        self.watch = label("00:00", 26, PEACH, 700)
        bar.addWidget(self.watch)
        bar.addStretch()
        self.wbtn = button("Старт", self.watch_action, "timer")
        bar.addWidget(self.wbtn)
        bar.addWidget(button("Сброс", lambda: self.command("сбрось секундомер")))
        sched.addLayout(bar)
        self.listarea = QScrollArea()
        self.listarea.setWidgetResizable(True)
        self.listarea.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sched.addWidget(self.listarea, 1)
        presets = row(8)
        for t, s in [
            ("Таймер", "Таймер на 10 минут"),
            ("Будильник", "Будильник на 07:30"),
            ("Напоминание", "Напомни через час "),
        ]:
            presets.addWidget(button(t, lambda s=s: self.preset(s), "plus"), 1)
        sched.addLayout(presets)
        mem = card(notes)
        mem.addWidget(label("Личные заметки на NUC", 19, PEACH, 650))
        self.memo = QTextBrowser()
        self.memo.setStyleSheet("font-size:20px")
        mem.addWidget(self.memo, 1)
        notes.setStretch(0, 1)
        line = row()
        line.addWidget(button("Добавить", lambda: self.preset("Запомни "), "plus"))
        line.addWidget(button("Найти", lambda: self.preset("Вспомни ")))
        line.addWidget(button("По смыслу", lambda: self.preset("Найди в памяти ")))
        line.addWidget(button("Последние 20", self.show_notes))
        notes.addLayout(line)
        history = row(8)
        history.addWidget(button("Конспекты", self.show_recaps))
        history.addWidget(
            button("Сохранить разговор", lambda: self.start("Сохрани разговор"))
        )
        history.addWidget(button("Стереть конспекты", self.erase_recaps))
        notes.addLayout(history)
        utilities = row(8)
        utilities.addWidget(button("Медиатека", lambda: self.select(6)), 1)
        utilities.addWidget(button("Пульт телефона", self.phone), 1)
        utilities.addWidget(
            button("Диагностика", lambda: self.start("диагностика станции")), 1
        )
        tools.addLayout(utilities)
        extra = row(8)
        extra.addWidget(button("Расширения", lambda: station_controls.packs(self)), 1)
        extra.addWidget(button("Вывод звука", lambda: station_controls.sound(self)), 1)
        tools.addLayout(extra)
        media = card(tools, 14)
        media.addWidget(label("Медиаплеер  ·  MPRIS", 18, PEACH, 700))
        row1 = row(8)
        for title, cmd in [
            ("Назад", "предыдущий трек"),
            ("Пауза", "пауза музыки"),
            ("Играть", "продолжи музыку"),
            ("Далее", "следующий трек"),
        ]:
            row1.addWidget(button(title, lambda cmd=cmd: self.start(cmd)), 1)
        media.addLayout(row1)
        row2 = row(8)
        for title, cmd in [
            ("Датчики дома", "датчики"),
            ("Мои команды", "команды"),
            ("Статус плеера", "статус плеера"),
        ]:
            row2.addWidget(button(title, lambda cmd=cmd: self.start(cmd)), 1)
        tools.addLayout(row2)
        home_controls = row(8)
        home_controls.addWidget(button("Умный дом", self.setup_home))
        home_controls.addWidget(
            button("Комнаты и сцены", lambda: self.start("комнаты и сцены"))
        )
        home_controls.addWidget(
            button("Проверить свет", lambda: self.preset("Горит ли свет в "))
        )
        tools.addLayout(home_controls)
        sysrow = row(8)
        for title, cmd in [
            ("Система", "статус системы"),
            ("Навыки Omarchy", "навыки системы"),
            ("Громкость", "громкость"),
        ]:
            sysrow.addWidget(button(title, lambda cmd=cmd: self.start(cmd)), 1)
        tools.addLayout(sysrow)
        tools.addWidget(
            button("Нагрузка и события", lambda: monitor.show(self, self.journal))
        )
        self.archive = button("Сохранить копию заметок и расписания", self.backup)
        copies = row(8)
        self.archive.setText("Создать копию")
        copies.addWidget(self.archive)
        copies.addWidget(button("Вернуть заметки из ZIP", self.restore_notes))
        tools.addLayout(copies)
        tools.addWidget(button("Вернуть расписание из ZIP", self.restore_schedule))
        self.archive_status = label(
            "Архив останется в домашней папке. Пароли не копируются.", 16, "#bdc2cd"
        )
        self.archive_status.setWordWrap(True)
        tools.addWidget(self.archive_status)
        tools.addStretch()
        opts = card(settings)
        opts.addWidget(label("Настройки станции", 22, PEACH, 700))
        choose = row(8)
        choose.addWidget(label("Характер", 18))
        self.profile = QComboBox()
        self.profile.setAccessibleName("Характер Домового")
        self.profile.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.profile.activated.connect(self.switch_profile)
        choose.addWidget(self.profile, 1)
        self.edit_style = button("Изменить", lambda: self.edit_profile(False))
        choose.addWidget(self.edit_style)
        choose.addWidget(button("Создать", lambda: self.edit_profile(True), "plus"))
        opts.addLayout(choose)
        model_line = row(8)
        model_line.addWidget(label("Голос", 18))
        self.timbre = QComboBox()
        self.timbre.addItems(list(listening.VOICES))
        self.timbre.setCurrentText(self.voice_name)
        self.timbre.currentTextChanged.connect(self.change_voice)
        model_line.addWidget(self.timbre, 1)
        model_line.addWidget(label("Ответы", 18))
        self.provider_box = QComboBox()
        self.provider_box.addItems(["ChatGPT", "Gemini"])
        self.provider_box.setCurrentText(self.provider)
        self.provider_box.activated.connect(self.change_provider)
        model_line.addWidget(self.provider_box, 1)
        opts.addLayout(model_line)
        self.enhanced = QCheckBox("Улучшенное распознавание · Zipformer")
        self.enhanced.setChecked(self.listener.neural)
        self.enhanced.setToolTip(
            "Прогревает русскую модель без записи звука. Для имени и меток говорящих остаётся Vosk."
        )
        self.enhanced.setVisible(ear.available())
        self.enhanced.toggled.connect(self.switch_input)
        opts.addWidget(self.enhanced)
        activation = row(8)
        self.strict = QCheckBox("Сначала «Привет»")
        self.strict.setToolTip(
            "Меньше случайных срабатываний при работающем телевизоре. Сама по себе настройка микрофон не включает."
        )
        self.tv_mode = QCheckBox("Режим ТВ · один вопрос на каждый вызов")
        self.tv_mode.setToolTip(
            "После ответа снова жду «Привет» и имя. Кнопки разговора работают как обычно."
        )
        self.tv_mode.setChecked(self.config.value("tvMode", False, type=bool))
        self.tv_mode.toggled.connect(self.set_tv_mode)
        self.strict.setEnabled(not self.tv_mode.isChecked())
        self.strict.setChecked(
            self.tv_mode.isChecked() or self.config.value("strictWake", False, type=bool)
        )
        self.listener.strict = self.strict.isChecked()
        self.strict.toggled.connect(self.set_strict)
        activation.addWidget(self.strict, 1)
        self.probe = button("Проверить микрофон", self.probe_room, "mic")
        activation.addWidget(self.probe)
        opts.addLayout(activation)
        opts.addWidget(self.tv_mode)
        names = row(8)
        names.addWidget(label("Имя вызова", 18))
        self.keyword = QLineEdit(self.listener.keyword.capitalize())
        self.keyword.setAccessibleName("Имя вызова")
        self.keyword.setMaxLength(18)
        self.keyword.returnPressed.connect(self.set_keyword)
        names.addWidget(self.keyword, 1)
        self.save_keyword = button("Применить", self.set_keyword)
        names.addWidget(self.save_keyword)
        opts.addLayout(names)
        self.keyword_note = label(
            "Одно слово из словаря Vosk. Сейчас — «" + self.call_name() + "».",
            16,
            "#bdc2cd",
        )
        self.keyword_note.setWordWrap(True)
        opts.addWidget(self.keyword_note)
        self.name_check = QProcess(self)
        self.name_check.finished.connect(self.checked_keyword)
        self.name_check.errorOccurred.connect(self.name_error)
        design = row(8)
        design.addWidget(label("Тема", 18))
        theme = QComboBox()
        theme.addItems(["Ночь", "Хвоя", "Черника"])
        theme.setCurrentText(self.config.value("theme", "Ночь"))
        theme.currentTextChanged.connect(self.apply_theme)
        design.addWidget(theme, 1)
        self.layout_mode = QComboBox()
        self.layout_mode.addItems(["Сначала часы", "Сначала погода"])
        self.layout_mode.setCurrentIndex(self.config.value("position", 0, type=int))
        self.layout_mode.currentIndexChanged.connect(self.arrange)
        design.addWidget(self.layout_mode, 1)
        opts.addLayout(design)
        self.night = QCheckBox("Тихие часы")
        self.night.setChecked(self.config.value("nightEnabled", False, type=bool))
        quiet = row(8)
        quiet.addWidget(self.night, 1)
        def night_time(key, hour, caption):
            saved = QTime.fromString(self.config.value(key, "", type=str), "HH:mm")
            edit = QTimeEdit(saved if saved.isValid() else QTime(hour, 0))
            edit.setAccessibleName(caption)
            edit.setDisplayFormat("HH:mm")
            edit.setMinimumWidth(108)
            quiet.addWidget(label(caption, 16))
            quiet.addWidget(edit)
            edit.timeChanged.connect(self.save_night)
            return edit
        self.night_start = night_time("nightStart", 23, "с")
        self.night_end = night_time("nightEnd", 7, "до")
        quiet.addWidget(label("Голос", 16))
        self.night_level = QSpinBox()
        self.night_level.setAccessibleName("Процент от обычной громкости голоса")
        self.night_level.setSuffix("%")
        self.night_level.setRange(10, 100)
        self.night_level.setSingleStep(5)
        self.night_level.setValue(self.config.value("nightLevel", 50, type=int))
        self.night_level.valueChanged.connect(self.save_night)
        self.night.toggled.connect(self.save_night)
        quiet.addWidget(self.night_level)
        opts.addLayout(quiet)
        self.night_status = label("", 16, "#b5b6c2")
        self.night_status.setWordWrap(True)
        opts.addWidget(self.night_status)
        self.apply_theme(theme.currentText())
        self.arrange(self.layout_mode.currentIndex())
        self.check = QCheckBox("Разрешить облачные ответы")
        self.check.setChecked(self.cloud)
        self.check.toggled.connect(self.toggle_cloud)
        opts.addWidget(self.check)
        self.recap_mode = QCheckBox("Автоматически сохранять конспекты")
        self.recap_mode.setChecked(self.conversation.auto_recaps)
        self.recap_mode.toggled.connect(self.toggle_recaps)
        opts.addWidget(self.recap_mode)
        recap_info = label(
            "На этом ПК останутся до 100 фрагментов вопросов и ответов модели. Управление — в «Заметках».",
            16,
            "#bdc2cd",
        )
        recap_info.setWordWrap(True)
        opts.addWidget(recap_info)
        info = label(
            "Облако получает вопрос, стиль, до четырёх пар реплик и при необходимости справку Omarchy. Снимок экрана можно отправить отдельно после предпросмотра. Заметки и звук остаются на NUC.",
            17,
            "#c7c8d3",
        )
        info.setWordWrap(True)
        opts.addWidget(info)
        self.devices = label("", 16, "#c7c8d3")
        self.devices.setWordWrap(True)
        opts.addWidget(self.devices)
        family = row(8)
        self.recognize = QCheckBox("Различать голоса")
        self.recognize.setChecked(
            self.config.value("identify", False, type=bool) and bool(speakers.load())
        )
        self.listener.identify = self.recognize.isChecked()
        self.recognize.toggled.connect(self.identification)
        family.addWidget(self.recognize, 1)
        family.addWidget(button("Добавить голос", self.enroll))
        family.addWidget(button("Забыть голос", self.forget))
        opts.addLayout(family)
        opts.addWidget(button("На главную", lambda: self.select(0), "back"))
        settings.addStretch()
        bottom = row(10)
        self.entry = QLineEdit()
        self.entry.setMaxLength(1800)
        self.entry.returnPressed.connect(self.submit)
        self.entry.setPlaceholderText("Спроси Домового…")
        self.entry.setMinimumHeight(58)
        bottom.addWidget(self.entry, 1)
        self.screen_button = button(
            "", lambda: self.start(vision.DEFAULT), "screen", "square"
        )
        self.screen_button.setToolTip("Снимок экрана и вопрос о нём  ·  F6")
        self.screen_button.setAccessibleName("Снимок экрана")
        bottom.addWidget(self.screen_button)
        self.send = button("", self.submit, "send", "square")
        self.send.setToolTip("Отправить")
        self.send.setAccessibleName("Отправить")
        bottom.addWidget(self.send)
        self.mic = button("  Говорить", self.talk, "mic", "primary")
        self.mic.setFixedSize(180, 60)
        bottom.addWidget(self.mic)
        main.addLayout(bottom)
        self.hint = label("", 15, "#b5b6c2")
        self.hint.setAlignment(Qt.AlignCenter)
        main.addWidget(self.hint)
        self.night_cover = QWidget(self)
        self.night_cover.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.night_cover.setStyleSheet("background-color:rgba(0,0,0,72)")
        self.night_cover.setGeometry(self.rect())
        self.night_cover.hide()
        self.select(0)
        self.idle()
        if self.listener.neural and "--preview" not in sys.argv and "--phone" not in sys.argv:
            self.listener.request("warm")
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.refresh()
        for key, fn in [
            ("F8", self.toggle_weather),
            ("F9", self.phone),
            ("F4", self.talk),
            ("F6", self.screen_button.click),
            ("Escape", self.escape),
            ("F11", self.full),
        ]:
            k = QShortcut(QKeySequence(key), self)
            k.activated.connect(fn)

    def save_night(self, *_):
        self.config.setValue("nightEnabled", self.night.isChecked())
        self.config.setValue("nightStart", self.night_start.time().toString("HH:mm"))
        self.config.setValue("nightEnd", self.night_end.time().toString("HH:mm"))
        self.config.setValue("nightLevel", self.night_level.value())
        self.update_night(datetime.now(self.zone))

    def update_night(self, now):
        start, end = self.night_start.time(), self.night_end.time()
        current = QTime(now.hour, now.minute)
        within = start <= current < end if start <= end else (current >= start or current < end)
        enabled = self.night.isChecked()
        active = enabled and within
        self.voice_volume = round(0.45 * self.night_level.value() / 100, 4) if active else 0.45
        if active == self.night_cover.isHidden():
            self.night_cover.setVisible(active)
            if active:
                self.night_cover.raise_()
        status = "Сейчас тихие часы." if active else "Сейчас обычный режим."
        if enabled and start == end:
            status = "Выбери разное время начала и окончания."
        self.night_status.setText(status + " В тихие часы панель темнее, голос тише. Громкость будильников и таймеров сохраняется.")

    def apply_theme(self, name):
        colors = {
            "Ночь": ("#101115", "#1c1d24", "#292b34", "#ffac72"),
            "Хвоя": ("#0e1d20", "#163134", "#224347", "#8aded0"),
            "Черника": ("#17152b", "#282543", "#373355", "#c7b8ff"),
        }
        base = colors["Ночь"]
        style = STYLE
        for before, after in zip(base, colors.get(name, base)):
            style = style.replace(before, after)
        self.setStyleSheet(style)
        self.config.setValue("theme", name)

    def arrange(self, index):
        root = self.hero.layout()
        slot = 0 if index == 0 else 1
        if root.itemAt(slot).layout().indexOf(self.clock) == -1:
            root.insertItem(0, root.takeAt(1))
        self.config.setValue("position", index)

    def update_playing(self, title):
        self.playing.setText(brief(title, 55))
        self.tracks.setCurrentRow(self.library.index)

    def draw_queue(self):
        self.tracks.clear()
        self.tracks.addItems([p.name for p in self.library.files])
        self.tracks.setCurrentRow(self.library.index)
        self.playing.setText(
            f"Медиатека · {len(self.library.files)} записей"
            if self.library.files
            else "Добавь записи с компьютера или внешнего диска."
        )

    def play_key(self, cmd):
        n = self.tracks.currentRow()
        if cmd == "Play" and n >= 0 and n != self.library.index:
            self.library.play(n)
        else:
            self.library.control(cmd)

    def pick_music(self):
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Добавить в очередь",
            str(Path.home() / "Music"),
            "Аудио (*.mp3 *.wav *.m4a *.ogg *.flac *.opus *.aac)",
        )
        if files:
            try:
                self.library.include(files)
                self.draw_queue()
            except OSError:
                self.playing.setText("Не удалось сохранить список.")

    def clear_tracks(self):
        try:
            self.library.clear()
            self.draw_queue()
        except OSError:
            self.playing.setText("Не удалось сохранить список.")

    def restore_schedule(self):
        if self.busy:
            return
        if self.waiting_name:
            self.wake.setChecked(False)
            self.toggle_name()
        selected, _ = QFileDialog.getOpenFileName(
            self, "Вернуть расписание", str(b.STATE / "domovoy-backups"), "Архив (*.zip)"
        )
        if not selected:
            return
        try:
            preview = maintenance.preview_schedule(selected, b.schedule)
            if not preview["items"]:
                self.archive_status.setText("Нет новых событий. Расписание не изменилось.")
                return
            rows = choose_events(self, preview, self.zone)
        except Exception:
            self.archive_status.setText(
                "Не удалось прочитать расписание. Проверь ZIP и версию службы."
            )
            return
        if not rows:
            return
        try:
            count = maintenance.restore_schedule(b.STATE, rows, b.schedule)
            self.archive_status.setText(
                f"Добавлено событий — {count}. Прежнее расписание сохранено в копии."
            )
            self.refresh()
        except Exception:
            self.archive_status.setText(
                "Нет подтверждения восстановления. Проверь расписание и папку копий."
            )

    def restore_notes(self):
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Восстановить заметки",
            str(b.STATE / "domovoy-backups"),
            "Архив (*.zip)",
        )
        if not selected:
            return
        if (
            QMessageBox.question(
                self,
                "Вернуть заметки?",
                "Сначала сохраню копию. Добавлю только отсутствующие заметки. Расписание останется прежним.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        try:
            count = maintenance.restore(b.STATE, selected)
            self.archive_status.setText(f"Восстановлено заметок — {count}.")
        except Exception:
            self.archive_status.setText(
                "Не удалось вернуть записи. Проверь архив и доступ к базе."
            )

    def setup_home(self):
        if self.busy:
            return
        if self.waiting_name:
            self.wake.setChecked(False)
            self.toggle_name()
        import home_setup

        home_setup.show(self)

    def phone(self, *, start_now=False):
        if self.busy:
            return
        if self.waiting_name:
            self.wake.setChecked(False)
            self.toggle_name()
        import phone_access

        device = phone_access.Device()
        dialog = QDialog(self)
        dialog.setWindowTitle("Домовой · пульт телефона")
        panel = column(dialog, 22)
        info = label(
            "Пульт на 15 минут. Сводка станции доступна всегда. Сними все галочки для режима просмотра. Только для домашней сети.",
            18,
        )
        info.setWordWrap(True)
        info.setFixedWidth(510)
        panel.addWidget(info)
        link = label("", 22, PEACH, 700)
        link.setWordWrap(True)
        link.setFixedWidth(510)
        link.setAlignment(Qt.AlignCenter)
        panel.addWidget(link)
        choices = {}
        for scope, caption in (("sound", "Громкость, плеер и очередь"),
                               ("chat", "Чат и голосовой ввод"),
                               ("agenda", "Расписание и новые события")):
            box = QCheckBox(caption)
            box.setChecked(True)
            choices[scope] = box
            panel.addWidget(box)
        titles = QCheckBox("Показать названия записей на телефоне")
        choices["sound"].toggled.connect(titles.setEnabled)
        titles.setToolTip("По умолчанию пульт показывает только номера записей.")
        panel.addWidget(titles)
        qr = QLabel()
        qr.setAlignment(Qt.AlignCenter)
        panel.addWidget(qr)
        remember = QCheckBox("Запомнить этот браузер на 30 дней")
        remember.hide()
        panel.addWidget(remember)
        server = None
        shown = None
        decision = row()
        def decide(accept):
            if server and shown and server.pairing.decide(
                shown, accept, remember=remember.isVisible() and remember.isChecked()
            ):
                remember.hide()
                remember.setChecked(False)
                allow.hide()
                deny.hide()
                link.setText("Подключение разрешено" if accept else "Запрос отклонён")

        allow = button("Код совпадает", lambda: decide(True), style="primary")
        deny = button("Отклонить", lambda: decide(False))
        for control in (allow, deny):
            control.setAutoDefault(False)
            control.hide()
            decision.addWidget(control)
        panel.addLayout(decision)
        timeout = QTimer(dialog)
        timeout.setSingleShot(True)
        timeout.timeout.connect(dialog.reject)
        progress = QTimer(dialog)

        def forget_phone():
            if server:
                server.pairing.end()
            try:
                device.revoke()
            except OSError:
                info.setText("Не удалось удалить разрешение. Проверь права на каталог phone.")
                return
            if server:
                dialog.reject()
            else:
                revoke.hide()
                link.setText("Доступ отозван")

        revoke = button("Забыть телефон", forget_phone)
        revoke.setVisible(bool(device.read()))
        panel.addWidget(revoke)

        def launch():
            nonlocal server
            start.setEnabled(False)
            try:
                tls = phone_access.tls_context()
            except (OSError, ValueError):
                info.setText("Проверь сертификат и права на ключ в каталоге phone. HTTPS обязателен при наличии файлов.")
                start.setEnabled(True)
                return
            try:
                import mobile
                scopes = {name for name, box in choices.items() if box.isChecked()}
                if "sound" in scopes and titles.isChecked():
                    scopes.add("titles")
                sampler = monitor.System()
                playlist = remote.Playlist(
                    self.library.files, self.track_requested.emit, "titles" in scopes
                )
                playlist.refresh(self.library)
                server, url = remote.serve(
                    remote.address(),
                    lambda: monitor.phone_info(
                        self.zone, sampler, b.schedule, weather.answer
                    ),
                    self.media_requested.emit,
                    playlist=playlist,
                    scopes=scopes,
                    tls=tls,
                    device=device if tls else None,
                    station=mobile.Controls(self.zone, self.provider if self.cloud else None),
                )
                png = sp.check_output(
                    ["qrencode", "-s", "10", "-o", "-", "-t", "PNG"],
                    input=url.encode(),
                    timeout=3,
                )
                img = QPixmap()
                if not img.loadFromData(png):
                    raise ValueError
                qr.setPixmap(img)
                access = {"sound": "звук и плеер", "chat": "чат и голос",
                          "agenda": "события", "titles": "названия записей"}
                def describe():
                    names = ["сводка"] + [title for scope, title in access.items()
                                           if scope in server.pairing.scopes]
                    caption = ("HTTPS · " + url.split("/#")[0] if tls
                               else "HTTP без шифрования · только домашний Wi-Fi")
                    info.setText(caption + "\nДоступно — " + ", ".join(names)
                                 + ("" if server.pairing.approved else "\nСканируй QR и сверь цифры на обоих экранах."))
                describe()
                start.hide()
                for box in choices.values():
                    box.hide()
                titles.hide()
                def tick():
                    nonlocal shown
                    playlist.refresh(self.library)
                    left = max(0, timeout.remainingTime() // 1000)
                    challenge = server.pairing.challenge()
                    if challenge != shown:
                        remember.setChecked(False)
                    shown = challenge
                    if server.pairing.approved:
                        describe()
                    remember.setVisible(bool(tls and shown))
                    if server.pairing.saved or server.pairing.resumed:
                        revoke.show()
                    for control in (allow, deny):
                        control.setVisible(bool(shown))
                    state = "Сверь код   " + shown[1] if shown else server.status()
                    link.setText(state + "   ·   " + dur(left))
                    qr.setVisible(not shown and not server.pairing.approved)

                progress.timeout.connect(tick)
                progress.start(1000)
                timeout.start(900000)
                tick()
            except Exception:
                if server:
                    remote.close(server)
                    server = None
                start.setEnabled(True)
                info.setText("Не удалось открыть пульт. Проверь сеть, свободный порт и qrencode.")

        start = button("Включить на 15 минут", launch)
        panel.addWidget(start)
        panel.addWidget(button("Закрыть", dialog.reject))
        try:
            if start_now:
                launch()
            dialog.exec()
        finally:
            progress.stop()
            if server:
                remote.close(server)
            dialog.deleteLater()

    def open_forecast(self):
        self.show_reply("Готов к разговору", "Чтобы открыть прогноз, нажми F8.")
        self.select(5)

    def toggle_weather(self):
        self.select(0 if self.tab == 5 else 5)

    def render_weather(self, now):
        doc = weather.read()
        state = weather.condition(doc, now)
        self.hero.set_weather(state)
        pane = QWidget()
        rows = column(pane, 0, 10)
        old_scroll = self.forecast.verticalScrollBar().value()
        self.forecast.setWidget(pane)
        if state[0] == "unknown":
            self.sky.setText("Погода")
            self.temp.setText("—")
            self.feels.setText("Данные устарели" if doc else "Нет данных")
            self.updated.setText("Прогноз  ↗")
            msg = (
                "Свежего прогноза нет. Проверяю локальную копию раз в минуту."
                if doc
                else "Нет прогноза. Проверь настройку города и службу domovoy-weather."
            )
            info = label(msg, 19)
            info.setWordWrap(True)
            card(rows).addWidget(info)
            rows.addStretch()
            return
        c, d, h = doc["current"], doc["daily"], doc["hourly"]
        tz = ZoneInfo(doc["timezone"])
        city = brief(doc["city"], 20)
        status = weather.CODES.get(c["weather_code"], "Погода")
        temp = weather.degrees
        stamp = weather.hh(c["time"], tz)
        delay = "  ·  давно" if now - c["time"] > 3600 else ""
        self.sky.setText(status)
        self.temp.setText(temp(c["temperature_2m"]))
        self.feels.setText("Ощущается как " + temp(c["apparent_temperature"]))
        self.updated.setText(f"Open-Meteo  ·  {stamp}{delay}  ↗")
        if str(tz) == str(self.zone):
            self.place.setText(
                city
                + "   ·   UTC"
                + datetime.fromtimestamp(now, tz).strftime("%z")[:3]
                + ":"
                + datetime.fromtimestamp(now, tz).strftime("%z")[3:]
            )
        else:
            self.sky.setText(brief(city, 12) + " · " + status)
        i = max((i for i, t in enumerate(d["time"]) if t <= now), default=0)
        header = card(rows, 14)
        header.setSpacing(8)
        header.addWidget(
            label(
                f"{city}   ·   {status}, {temp(c['temperature_2m'])}   ·   {stamp}{delay}",
                21,
                PEACH,
                700,
            )
        )
        wind = f"{c['wind_speed_10m']:.1f}".replace(".", ",")
        summary = label(
            f"Ветер {wind} м/с     Влажность {c['relative_humidity_2m']}%     Восход {weather.hh(d['sunrise'][i], tz)}     Закат {weather.hh(d['sunset'][i], tz)}",
            17,
            "#d2d5e2",
        )
        summary.setWordWrap(True)
        header.addWidget(summary)
        hours = row(6)
        future = [n for n, t in enumerate(h["time"]) if t > now][:6]
        for n in future:
            hour = QVBoxLayout()
            hour.setSpacing(2)
            for field in [
                label(weather.hh(h["time"][n], tz), 16, "#c5c8d6"),
                label(temp(h["temperature_2m"][n]), 23, weight=650),
                label(
                    brief(weather.CODES.get(h["weather_code"][n], "—"), 12),
                    14,
                    "#c5c8d6",
                ),
            ]:
                field.setAlignment(Qt.AlignCenter)
                hour.addWidget(field)
            hours.addLayout(hour, 1)
        header.addLayout(hours)
        week = card(rows, 14)
        week.setSpacing(7)
        for n in range(i, min(i + 7, len(d["time"]))):
            day = datetime.fromtimestamp(d["time"][n], tz)
            wd = "Пн Вт Ср Чт Пт Сб Вс".split()[day.weekday()]
            line = row()
            line.addWidget(
                label(
                    ("Сегодня" if n == i else wd + day.strftime(", %d.%m")),
                    18,
                    PEACH if n == i else "#d1d6e4",
                    650,
                ),
                2,
            )
            line.addWidget(label(weather.CODES.get(d["weather_code"][n], "—"), 18), 3)
            for k, color in [("min", "#a8cbf1"), ("max", "#ffcb9c")]:
                t = label(temp(d["temperature_2m_" + k][n]), 19, color, 650)
                t.setAlignment(Qt.AlignRight)
                line.addWidget(t, 1)
            week.addLayout(line)
        link = label("Прогноз Open-Meteo · CC BY 4.0", 15, "#bec1d1")
        link.setTextFormat(Qt.RichText)
        link.setOpenExternalLinks(True)
        link.setText(
            '<a style="color:#afbcd2" href="https://open-meteo.com/">Прогноз Open-Meteo</a>   ·   <a style="color:#afbcd2" href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>   ·   F8 — вернуться'
        )
        rows.addWidget(link)
        rows.addStretch()
        QTimer.singleShot(
            0, lambda: self.forecast.verticalScrollBar().setValue(old_scroll)
        )

    def update_profile(self):
        name, choices = characters.profiles()
        self.profile.clear()
        self.profile.addItems(list(choices))
        self.profile.setCurrentText(name)
        self.edit_style.setEnabled(name not in characters.PRESETS)
        self.set_hint()

    def switch_profile(self, index):
        try:
            characters.save(self.profile.itemText(index))
            self.conversation.clear()
        except (OSError, ValueError):
            QMessageBox.warning(
                self, "Характер", "Проверь доступ к characters.json и его формат."
            )
        self.update_profile()

    def edit_profile(self, new):
        name, choices = characters.profiles()
        if new:
            name, ok = QInputDialog.getText(self, "Новый характер", "Как его назвать?")
            name = name.strip()
            if not ok:
                return
            if name in choices:
                QMessageBox.warning(self, "Характер", "Это имя уже занято.")
                return
        elif name in characters.PRESETS:
            return
        text, ok = QInputDialog.getMultiLineText(
            self,
            "Характер · " + name,
            "Как говорить? Описание передаётся в ChatGPT. Не указывай личные данные.",
            choices.get(name, ""),
        )
        if ok:
            try:
                characters.save(name, text)
                self.conversation.clear()
            except (ValueError, OSError):
                QMessageBox.warning(
                    self,
                    "Характер",
                    "Проверь доступ к файлу, имя (до 32 букв или цифр) и описание (до 3500 символов).",
                )
            self.update_profile()

    def confirm_power(self, action):
        self.dialog_left = 0
        if (
            self.cancel.is_set()
            or action not in desktop.POWER_LABELS
            or not self.isVisible()
        ):
            return
        verb = desktop.POWER_LABELS[action]
        box = QMessageBox(self)
        box.setWindowTitle("Домовой · питание")
        box.setText(verb + " компьютер?")
        box.setInformativeText(
            "Приложения закроются. Несохранённые данные могут пропасть. Через 15 секунд запрос отменится."
        )
        cancel = box.addButton("Отмена", QMessageBox.RejectRole)
        confirm = box.addButton(verb, QMessageBox.DestructiveRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        timer = QTimer(box)
        timer.setSingleShot(True)
        timer.timeout.connect(box.reject)
        timer.start(15000)
        box.exec()
        timer.stop()
        if box.clickedButton() is confirm and not self.cancel.is_set():
            try:
                desktop.power(action)
                self.show_reply("Omarchy", "Запрос отправлен.")
            except OSError:
                self.show_reply("Omarchy", "Не удалось передать запрос.")
        else:
            self.show_reply("Отменено", "Питание без изменений.")
        box.deleteLater()

    def full(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def resizeEvent(self, e):
        if hasattr(self, "night_cover"):
            self.night_cover.setGeometry(self.rect())
        if hasattr(self, "hero"):
            self.wrapper.setFixedWidth(min(self.width(), 1300))
            self.hero.setFixedHeight(
                max(145, min(275, self.height() - 690, round(self.width() * 0.28)))
            )
            self.hero.setVisible(self.height() > 860)
        super().resizeEvent(e)

    def backup(self):
        try:
            path = services.backup(b.STATE)
            self.archive_status.setText("Копия сохранена в " + str(path))
        except Exception:
            self.archive_status.setText(
                "Не удалось создать архив. Проверьте доступ к файлам и наличие свободного места."
            )

    def reset_chat(self):
        if self.busy:
            self.stop()
        self.conversation.clear()
        self.entry.clear()
        self.show_reply(
            "Новый разговор", "Контекст вопросов очищен. Локальные заметки сохранены."
        )

    def switch_input(self, enabled):
        self.listener.close()
        self.listener.neural = enabled
        self.config.setValue("enhancedInput", enabled)
        if self.waiting_name:
            self.listener.request("wake")
        elif enabled:
            self.listener.request("warm")

    def change_voice(self, value):
        self.voice_name = value
        self.config.setValue("voice", value)

    def change_provider(self, index):
        value = self.provider_box.itemText(index)
        if value == "Gemini" and not services.gemini_settings():
            self.provider_box.setCurrentText(self.provider)
            QMessageBox.information(
                self,
                "Gemini",
                "Задай модель и ключ API в личном файле gemini.json. Инструкция в docs/station.md.",
            )
            return
        if value != self.provider:
            if self.busy:
                self.stop()
            self.conversation.clear()
            self.provider = value
            self.config.setValue("provider", value)
            self.set_hint()

    def identification(self, enabled):
        if enabled and (not speakers.load() or not speakers.MODEL.is_dir()):
            self.recognize.setChecked(False)
            QMessageBox.information(
                self,
                "Голоса",
                "Сначала добавь свой образец голоса и модель Vosk Speaker.",
            )
            return
        self.config.setValue("identify", enabled)
        self.listener.identify = enabled

    def enroll(self):
        if self.busy:
            return
        if not speakers.MODEL.is_dir():
            QMessageBox.warning(
                self, "Голоса", "Установи модель Vosk Speaker по инструкции."
            )
            return
        if self.waiting_name:
            self.wake.setChecked(False)
            self.toggle_name()
        name, ok = QInputDialog.getText(
            self,
            "Добавить свой голос",
            "Нажав OK, ты разрешаешь сохранить свой голосовой шаблон на этом NUC.\nСырая запись не сохраняется. Введи новое имя до 24 символов.",
        )
        name = name.strip()
        if not ok or not name:
            return
        self.select(0)
        self.enrolling = name
        self.cancel.clear()
        self.receiving = self.busy = True
        self.library.duck(self.quiet_music.isChecked())
        self.enable_buttons(False)
        self.mic.setText("  Стоп")
        self.mic.setIcon(icon("stop", "#2b190d"))
        self.show_reply(
            "Подключаю микрофон",
            "Дождись надписи «Слушаю». Скажи без пауз «За окном сегодня хорошая погода и я хочу поговорить с Домовым».",
        )
        self.listener.request("enroll")

    def forget(self):
        names = list(speakers.load())
        if not names:
            QMessageBox.information(self, "Голоса", "Сохранённых голосов нет.")
            return
        name, ok = QInputDialog.getItem(
            self, "Удалить образец", "Чей голос забыть?", names, 0, False
        )
        if ok:
            try:
                speakers.store(name, None)
                if not speakers.load():
                    self.recognize.setChecked(False)
            except OSError:
                QMessageBox.warning(self, "Голоса", "Не удалось обновить файл.")

    def probe_room(self):
        if self.busy:
            return
        if self.waiting_name:
            self.wake.setChecked(False)
            self.toggle_name()
        dialog = QDialog(self)
        dialog.setWindowTitle("Домовой · проверка микрофона")
        layout = column(dialog, 24, 16)
        layout.addWidget(label("Проверка с телевизором", 24, PEACH, 700))
        description = label(
            f"Первый раз оставь телевизор включённым и помолчи. Затем повтори тест и скажи «{self.call_name()}» три раза с паузами. "
            "Команды и облако отключены. Запись не сохраняется.",
            18,
        )
        description.setFixedWidth(500)
        description.setWordWrap(True)
        layout.addWidget(description)
        status = label("Микрофон выключен", 21, PEACH, 650)
        layout.addWidget(status)
        controls = row()
        layout.addLayout(controls)
        listener = listening.Listener(dialog)
        listener.strict = self.listener.strict
        listener.keyword = self.listener.keyword
        clock = QElapsedTimer()
        timer = QTimer(dialog)
        hits = 0

        def tick():
            status.setText(
                f"Осталось {max(0, 30 - clock.elapsed() // 1000)} с    ·    Срабатываний — {hits}"
            )

        def start():
            nonlocal hits
            hits = 0
            begin.setEnabled(False)
            status.setText("Загружаю распознавание…")
            listener.request("probe")

        def ready(mode):
            clock.start()
            tick()
            timer.start(250)

        def hit():
            nonlocal hits
            hits += 1
            tick()

        def finish(message):
            timer.stop()
            listener.close()
            status.setText(message)
            begin.setText("Повторить")
            begin.setEnabled(True)

        listener.hit.connect(hit)
        listener.ready.connect(ready)
        listener.result.connect(
            lambda *_: finish(f"За 30 с срабатываний — {hits}. Микрофон выключен.")
        )
        listener.failed.connect(
            lambda: finish("Нет звука. Проверь подключение микрофона.")
        )
        timer.timeout.connect(tick)
        begin = button("Начать на 30 с", start, style="primary")
        controls.addWidget(begin)
        controls.addWidget(button("Закрыть", dialog.reject))
        try:
            dialog.exec()
        finally:
            timer.stop()
            listener.close()
            dialog.deleteLater()

    def toggle_recaps(self, enabled):
        self.conversation.auto_recaps = enabled
        self.config.setValue("autoRecaps", enabled)

    def show_recaps(self):
        try:
            self.memo.setPlainText(recaps.read(b.STATE, self.zone, count=recaps.LIMIT))
        except (OSError, ValueError, sqlite3.Error):
            self.memo.setPlainText("Конспекты недоступны.")

    def erase_recaps(self):
        if (
            QMessageBox.question(
                self,
                "Память",
                "Стереть все сохранённые конспекты на этом ПК? Заметки сохранятся.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        try:
            recaps.clear(b.STATE)
            self.conversation.clear()
            self.show_recaps()
        except (OSError, ValueError, sqlite3.Error):
            self.memo.setPlainText("Не удалось удалить конспекты.")

    def set_keyword(self):
        if self.name_check.state() != QProcess.NotRunning or self.busy:
            return
        try:
            self.pending_name = wake.name(self.keyword.text())
        except ValueError as exc:
            self.keyword_note.setText(str(exc))
            return
        self.keyword_note.setText("Проверяю словарь без микрофона…")
        self.save_keyword.setEnabled(False)
        self.keyword.setEnabled(False)
        self.name_check.start(
            str(b.BASE / ".venv/bin/python"),
            [str(b.BASE / "wake.py"), self.pending_name],
        )

    def name_error(self, error):
        self.keyword.setEnabled(True)
        self.save_keyword.setEnabled(True)
        self.keyword_note.setText("Не удалось проверить словарь. Сохраняю прежнее имя.")

    def checked_keyword(self, code, status):
        self.keyword.setEnabled(True)
        self.save_keyword.setEnabled(True)
        if code or status != QProcess.NormalExit:
            self.keyword_note.setText(
                "Выбери другое имя из словаря Vosk. Сейчас — «"
                + self.call_name()
                + "»."
            )
            return
        self.listener.keyword = self.pending_name
        self.keyword.setText(self.pending_name.capitalize())
        self.config.setValue("wakeName", self.pending_name)
        self.keyword_note.setText("Имя сохранено. Вызов — «" + self.call_name() + "».")
        if self.waiting_name and not self.busy:
            self.listener.request("wake")

    def set_tv_mode(self, enabled):
        self.config.setValue("tvMode", enabled)
        self.strict.setEnabled(not enabled)
        self.strict.setChecked(
            enabled or self.config.value("strictWake", False, type=bool)
        )

    def set_strict(self, enabled):
        self.listener.strict = enabled
        if not self.tv_mode.isChecked():
            self.config.setValue("strictWake", enabled)
        self.keyword_note.setText("Вызов — «" + self.call_name() + "».")
        if self.waiting_name and not self.busy:
            self.listener.request("wake")

    def call_name(self):
        return (
            "Привет, " if self.listener.strict else ""
        ) + self.listener.keyword.capitalize()

    def toggle_name(self):
        self.waiting_name = self.wake.isChecked()
        self.wake.setText("Имя · вкл" if self.waiting_name else "Ждать имя")
        if self.waiting_name:
            self.show_reply(
                "Включаю микрофон",
                f"Скажи «{self.call_name()}, который час?» или произнеси имя и дождись «Слушаю». Esc выключает микрофон.",
            )
            self.listener.request("wake")
        else:
            if self.handsfree:
                self.end_live()
            self.listener.close()
            self.show_reply("Ожидание выключено", "Микрофон освобождён.")

    def live_start(self, *, from_wake=False):
        if self.busy:
            return
        self.tv_turn = from_wake and self.tv_mode.isChecked()
        self.select(0)
        self.handsfree = True
        self.listen_next()

    def quiet_changed(self, active):
        self.config.setValue("quietMusic", active)
        self.library.duck(active and (self.receiving or self.caption.text() == "Озвучиваю"))

    def listen_next(self):
        self.library.duck(self.quiet_music.isChecked())
        self.receiving = True
        self.cancel.clear()
        self.busy = True
        self.enable_buttons(False)
        self.mic.setText("  Стоп")
        self.mic.setIcon(icon("stop", "#2b190d"))
        self.caption.setText("Подключаю микрофон")
        self.hint.setText(
            "Режим ТВ    ·    Один вопрос, затем снова жду «" + self.call_name() + "»"
            if self.tv_turn
            else "Разговор    ·    «Стоп» или 12 секунд тишины — завершить    ·    Esc — выключить"
        )
        self.listener.request("hear")

    def hearing(self, mode):
        if mode == "wake":
            self.caption.setText(f"Жду «{self.call_name()}»")
        if mode in ("hear", "enroll"):
            self.caption.setText("Слушаю…")

    def heard(self, mode, text):
        if mode == "enroll" and self.enrolling:
            name, self.enrolling = self.enrolling, ""
            vector, self.listener.sample = self.listener.sample, None
            try:
                if not vector:
                    raise ValueError
                speakers.store(name, vector)
                self.recognize.setChecked(True)
                self.show_reply(
                    "Голос сохранён",
                    f"Профиль «{name}» на этом устройстве. Совпадение не даёт прав управления.",
                )
            except (OSError, ValueError):
                self.show_reply(
                    "Не удалось добавить", "Проверь имя и попробуй фразу подлиннее."
                )
            self.idle()
        elif mode == "wake" and self.waiting_name and not self.busy:
            self.live_start(from_wake=True)
        elif mode == "barge" and self.handsfree:
            self.stop(relisten=text == "домовой")
        elif mode == "hear" and self.single:
            self.receiving = self.single = self.busy = False
            if text:
                self.start(text)
            else:
                self.dialog_left = 0
                self.show_reply(
                    "Не расслышал", "Скажи ещё раз, когда появится «Слушаю»."
                )
                self.idle()
        elif mode == "hear" and self.handsfree:
            self.receiving = False
            value = desktop.normalize(text)
            if not value or value in (
                "стоп",
                "хватит",
                "закончи разговор",
                "заверши разговор",
                "отмена",
                "выключи микрофон",
                "новый разговор",
                "очисти диалог",
                "забудь разговор",
            ):
                if value == "выключи микрофон":
                    self.wake.setChecked(False)
                    self.toggle_name()
                else:
                    self.conversation.clear()
                    self.end_live()
                return
            self.busy = False
            self.start(text)

    def end_live(self):
        self.handsfree = False
        self.listener.request("pause")
        self.show_reply("Разговор завершён", "")
        self.idle()

    def audio_failed(self):
        self.library.duck(False)
        if self.listener.neural:
            self.listener.neural = False
            self.enhanced.blockSignals(True)
            self.enhanced.setChecked(False)
            self.enhanced.blockSignals(False)
        if self.single:
            self.single = self.receiving = self.busy = False
            self.dialog_left = 0
            self.enable_buttons(True)
            self.mic.setText("  Говорить")
            self.mic.setIcon(icon("mic", "#2b190d"))
        if self.enrolling:
            self.enrolling = ""
            self.idle()
        self.waiting_name = False
        self.wake.setChecked(False)
        self.wake.setText("Ждать имя")
        if self.handsfree:
            self.stop()
        self.show_reply(
            "Микрофон недоступен", "Проверь вход звука. Ожидание имени выключено."
        )

    def enable_buttons(self, enabled):
        for control in (
            self.dialog,
            self.live,
            self.clear,
            self.wake,
            self.send,
            self.probe,
            self.tv_mode,
            self.screen_button,
            self.enhanced,
        ):
            control.setEnabled(enabled)

    def dialog_start(self):
        if self.busy:
            return
        self.dialog_left = 3
        self.start("")

    def toggle_cloud(self, value):
        if not value:
            if self.busy:
                self.stop()
            self.conversation.clear()
        self.cloud = value
        self.config.setValue("cloud", value)
        self.set_hint()

    def set_hint(self):
        self.hint.setText(
            (
                (self.provider + "   ·   " + brief(self.profile.currentText(), 21))
                if self.cloud
                else "Без облака"
            )
            + "     ·     F4  Микрофон   ·   F6  Снимок   ·   F11  Во весь экран"
        )

    def toggle_speech(self):
        self.speak = not self.speak
        self.config.setValue("speech", self.speak)
        self.update_sound()
        if not self.speak and self.busy and self.caption.text() == "Озвучиваю":
            self.stop()

    def update_sound(self):
        text = "Отключить озвучку" if self.speak else "Включить озвучку"
        self.sound.setIcon(icon("on" if self.speak else "off"))
        self.sound.setIconSize(QSize(23, 23))
        self.sound.setAccessibleName(text)
        self.sound.setToolTip(text)

    def select(self, n):
        if n and self.busy and (self.dialog_left or self.handsfree or self.enrolling):
            self.stop()
        self.tab = n
        self.stack.setCurrentIndex(n)
        for i, x in enumerate(self.tabs):
            x.setChecked(i == n)
        if n == 2:
            self.show_notes()
        if n == 4:
            self.update_profile()
            devices = []
            for key in ["@DEFAULT_AUDIO_SOURCE@", "@DEFAULT_AUDIO_SINK@"]:
                try:
                    raw = sp.check_output(
                        ["wpctl", "inspect", key],
                        text=True,
                        timeout=1,
                        stderr=sp.DEVNULL,
                    )
                    devices.append(
                        next(
                            (
                                v.split(" = ")[1].strip('"')
                                for v in raw.splitlines()
                                if "node.description = " in v
                            ),
                            "Системный",
                        )
                    )
                except Exception:
                    devices.append("Системный")
            self.devices.setText("Микрофон — " + devices[0] + "\nВывод — " + devices[1])

    def show_notes(self):
        try:
            self.memo.setPlainText(b.note("find"))
        except OSError:
            self.memo.setPlainText("Служба заметок недоступна")

    def preset(self, text):
        self.entry.setText(text)
        self.entry.setFocus()

    def escape(self):
        if self.waiting_name:
            self.waiting_name = False
            self.wake.setChecked(False)
            self.wake.setText("Ждать имя")
            self.listener.close()
            if not self.busy:
                self.show_reply("Ожидание выключено", "Микрофон освобождён.")
                return
        if self.busy:
            self.stop()
        elif self.isFullScreen():
            self.showNormal()
        else:
            self.select(0)

    def submit(self):
        text = self.entry.text().strip()
        if text and not self.busy:
            self.entry.clear()
            self.start(text)

    def watch_action(self):
        w = self.last.get("watch", {})
        self.command(
            "секундомер пауза"
            if w.get("running")
            else "продолжи секундомер"
            if w.get("paused")
            else "запусти секундомер"
        )

    def command(self, text):
        try:
            self.hint.setText(b.local(text) or "Уточните команду")
            self.refresh()
        except (OSError, ValueError):
            self.hint.setText("Служба расписания недоступна")

    def act(self, op, key=""):
        try:
            b.schedule(op, id=key)
            self.refresh()
        except (OSError, ValueError) as exc:
            self.hint.setText(brief(str(exc), 65))

    def show_partial(self, text):
        if self.busy and not self.cancel.is_set() and self.caption.text() == "Озвучиваю":
            self.message.setPlainText(text)

    def show_reply(self, caption, text):
        if caption == "Озвучиваю" and self.cancel.is_set():
            return
        self.journal.add(caption)
        if caption == "Озвучиваю" and not self.cancel.is_set():
            self.library.duck(self.quiet_music.isChecked())
        if self.handsfree and caption == "Озвучиваю" and not self.cancel.is_set():
            self.listener.request("barge")
        elif self.listener.mode == "barge":
            self.listener.request("pause")
        if (
            self.handsfree
            and self.listener.label
            and caption in ("На устройстве", "Gemini", "ChatGPT")
        ):
            caption += " · " + brief(self.listener.label, 12) + "?"
        self.caption.setText(caption)
        if text:
            self.message.setPlainText(text)

    def talk(self):
        if self.busy:
            self.stop()
        else:
            self.start("")

    def stop(self, relisten=False):
        if not relisten:
            self.library.duck(False)
        self.relisten = relisten
        self.single = False
        self.enrolling = ""
        waiting = self.receiving
        self.receiving = False
        self.handsfree = False
        if not relisten:
            self.listener.request("pause")
        self.dialog_left = 0
        self.cancel.set()
        p = self.process
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        self.show_reply("Переключаюсь…" if relisten else "Остановлено", "")
        if waiting:
            self.idle()

    def review_frame(self, frame, prompt):
        dlg = None
        try:
            dlg = screen_view.Preview(self, frame, prompt, self.provider, self.cloud)
            if (
                dlg.exec() == QDialog.Accepted
                and dlg.result_frame
                and self.cloud
                and not self.cancel.is_set()
            ):
                self.busy = False
                self.start(*dlg.result_frame)
                return True
            self.caption.setText("Снимок не отправлен")
        except (ValueError, RuntimeError):
            self.show_reply("Снимок недоступен", "Попробуй ещё раз.")
        finally:
            if dlg:
                dlg.deleteLater()
        return False

    def idle(self):
        pending, self.pending_frame = self.pending_frame, None
        if pending is not None and not self.cancel.is_set() and self.isVisible():
            self.library.duck(False)
            if self.review_frame(*pending):
                return
        self.receiving = False
        self.update_profile()
        self.busy = False
        self.enable_buttons(True)
        if self.relisten:
            self.relisten = False
            if self.tab == 0 and self.isVisible():
                self.handsfree = True
                self.listen_next()
                return
        if (
            self.handsfree
            and not self.tv_turn
            and not self.cancel.is_set()
            and self.tab == 0
        ):
            self.listen_next()
            return
        self.tv_turn = False
        self.handsfree = False
        if self.waiting_name:
            self.listener.request("wake")
        elif self.listener.neural and self.listener.proc:
            self.listener.request("pause")
        else:
            self.listener.close()
        if (
            self.dialog_left > 0
            and not self.cancel.is_set()
            and self.tab == 0
            and self.isActiveWindow()
        ):
            self.start("")
            return
        self.dialog_left = 0
        self.library.duck(False)
        self.mic.setText("  Говорить")
        self.mic.setIcon(icon("mic", "#2b190d"))
        self.send.setEnabled(True)
        self.set_hint()
        self.refresh()

    def start(self, text, image=None):
        if self.busy:
            return
        capture = image is None and vision.question(text)
        if not capture:
            self.select(0)
        self.cancel.clear()
        self.busy = True
        self.enable_buttons(False)
        if self.listener.mode == "wake":
            self.listener.request("pause")
        self.mic.setText("  Стоп")
        self.mic.setIcon(icon("stop", "#2b190d"))
        if self.dialog_left:
            self.hint.setText(
                f"Диалог   ·   Реплика {4 - self.dialog_left} из 3   ·   Esc — завершить"
            )
        if not capture:
            self.show_reply(
                "Изучаю снимок…"
                if image is not None
                else "Обрабатываю…"
                if text
                else "Загружаю распознавание…",
                text
                or ("" if 0 < self.dialog_left < 3 else "Дождись надписи «Слушаю»"),
            )
        if not text and image is None:
            self.library.duck(self.quiet_music.isChecked())
        if not text and image is None and self.listener.neural:
            self.receiving = self.single = True
            self.listener.request("hear")
            return
        self.worker = threading.Thread(target=self.run, args=(text, image), daemon=True)
        self.worker.start()

    def run(self, text, image=None):
        stream = None
        voice = [str(b.BASE / ".venv/bin/python"), "voice.py"]

        def child(args, timeout, data=None, listen=False):
            if self.cancel.is_set():
                raise InterruptedError
            proc = sp.Popen(
                args,
                stdin=sp.PIPE,
                stdout=sp.PIPE,
                stderr=sp.DEVNULL,
                start_new_session=True,
                bufsize=0 if listen else -1,
            )
            self.process = proc
            try:
                if self.cancel.is_set():
                    raise InterruptedError
                if listen:
                    if not proc.stdout.readline():
                        raise RuntimeError("Не удалось открыть распознавание речи")
                    self.notice.emit(
                        "Слушаю…",
                        ""
                        if 0 < self.dialog_left < 3
                        else "Говори. Запись завершится после паузы.",
                    )
                out = proc.communicate(data, timeout=timeout)[0]
                if proc.returncode:
                    raise RuntimeError("Проверьте аудиоустройство")
                return out
            finally:
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
                self.process = None

        try:
            if image is not None:
                src, answer = vision.describe(
                    text, image, self.provider, child, cloud=self.cloud
                )
                image = None
            else:
                if not text:
                    text = json.loads(child(voice + ["--listen"], 35, listen=True))[
                        "text"
                    ]
                    if not text:
                        raise RuntimeError("Не расслышал. Попробуй ещё раз.")
                if self.cancel.is_set():
                    return
                prompt = vision.question(text)
                if prompt:
                    self.dialog_left = 0
                    self.handsfree = False
                    frame = vision.capture()
                    if not self.cancel.is_set():
                        self.pending_frame = (frame, prompt)
                    return
                self.notice.emit("Думаю…", text)
                if self.dialog_left:
                    self.dialog_left -= 1
                    if text.lower().strip(" .!?") in (
                        "стоп",
                        "хватит",
                        "отмена",
                        "заверши разговор",
                        "новый разговор",
                        "забудь разговор",
                        "очисти диалог",
                    ):
                        self.conversation.clear()
                        self.dialog_left = 0
                        self.notice.emit("Диалог завершён", "Контекст очищен.")
                        return
                phrase = desktop.normalize(text)
                if phrase in ("открой медиатеку", "медиатека","открой медятику","открой медётеку","открой медетеку"):
                    self.dialog_left = 0
                    self.handsfree = False
                    self.page_requested.emit(6)
                    self.notice.emit(
                        "Медиатека", "Управляй очередью кнопками или голосом."
                    )
                    return
                if phrase in (
                    "играй из медиатеки",
                    "пауза медиатеки",
                    "следующая запись",
                    "предыдущая запись",
                    "останови медиатеку",
                ):
                    self.media_requested.emit(
                        {
                            "играй из медиатеки": "Play",
                            "пауза медиатеки": "Pause",
                            "следующая запись": "Next",
                            "предыдущая запись": "Previous",
                            "останови медиатеку": "Stop",
                        }[phrase]
                    )
                    self.notice.emit("Медиатека", "Команда передана локальному плееру.")
                    return
                action = desktop.POWER.get(desktop.normalize(text))
                if action:
                    self.handsfree = False
                    self.dialog_left = 0
                    self.power_requested.emit(action)
                    return
                if desktop.normalize(text) in (
                    "покажи погоду",
                    "открой погоду",
                    "покажи прогноз",
                ):
                    self.dialog_left = 0
                    self.handsfree = False
                    self.weather_requested.emit()
                    return
                if self.speak and self.cloud:
                    stream = spoken.Turn(
                        listening.VOICES.get(self.voice_name, "ru"), self.cancel,
                        lambda partial: self.notice.emit("Озвучиваю", partial),
                        self.partial_answer.emit, volume=self.voice_volume,
                        enabled=lambda: self.speak,
                    )
                src, answer = b.ask(
                    text, self.cloud, child, self.conversation, self.provider,
                    stream=stream.generate if stream else None,
                )
            if self.cancel.is_set():
                return
            if stream and stream.sent:
                self.partial_answer.emit(answer)
                played = stream.wait()
                if not self.cancel.is_set():
                    self.notice.emit(src if played else "Проверьте озвучку", answer)
                return
            self.notice.emit(src, answer)
            if self.speak:
                engine = listening.VOICES.get(self.voice_name, "ru")
                if engine in ("piper", "rhvoice"):
                    executable = (
                        str(synth.PIPER) if engine == "piper" else sys.executable
                    )
                    self.notice.emit("Озвучиваю", "")
                    child(
                        [executable, "-B", str(b.BASE / "synth.py"), "--play", engine, str(self.voice_volume)],
                        360,
                        answer[:1500].encode(),
                    )
                else:
                    pcm = child(
                        voice
                        + ["--speech", listening.VOICES.get(self.voice_name, "ru")],
                        15,
                        answer[:500].encode(),
                    )
                    self.notice.emit("Озвучиваю", "")
                    child(
                        [
                            "pw-play",
                            "--raw",
                            "--rate=22050",
                            "--channels=1",
                            "--format=s16",
                            f"--volume={self.voice_volume}",
                            "-",
                        ],
                        70,
                        pcm,
                    )
                if not self.cancel.is_set():
                    self.notice.emit(src, "")
        except Exception as ex:
            self.handsfree = False
            self.dialog_left = 0
            if not self.cancel.is_set():
                self.notice.emit(
                    "Проверьте озвучку" if "answer" in locals() else "Не получилось",
                    "" if "answer" in locals() else brief(str(ex), 170),
                )
        finally:
            if stream:
                stream.close()
            self.finished.emit()

    def closeEvent(self, ev):
        if self.name_check.state() != QProcess.NotRunning:
            self.name_check.kill()
            self.name_check.waitForFinished(600)
        self.waiting_name = False
        self.listener.close()
        if self.busy:
            self.stop()
        if self.worker and self.worker.is_alive():
            self.worker.join(timeout=1.2)
        super().closeEvent(ev)

    def refresh(self):
        self.conversation.snapshot()
        now = datetime.now(self.zone)
        self.update_night(now)
        month = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()[
            now.month - 1
        ]
        day = "Понедельник Вторник Среда Четверг Пятница Суббота Воскресенье".split()[
            now.weekday()
        ]
        self.clock.setText(now.strftime("%H:%M"))
        self.date.setText(f"{day}, {now.day} {month}")
        here = {
            "Asia/Yekaterinburg": "Екатеринбург",
            "US/Mountain": "Горное время США",
            "America/Denver": "Горное время США",
        }.get(str(self.zone), str(self.zone))
        minute = int(now.timestamp() // 60)
        if self.weather_minute != minute:
            self.weather_minute = minute
            self.place.setText(
                here
                + "   ·   UTC"
                + now.strftime("%z")[:3]
                + ":"
                + now.strftime("%z")[3:]
            )
            self.render_weather(now.timestamp())
        try:
            self.last = b.schedule()
            self.status.setText("●  Станция работает")
            self.status.setStyleSheet("color:#8cdec0; font-size:16px")
        except (OSError, ValueError):
            self.status.setText("Нет расписания")
            self.status.setStyleSheet("color:#ffaf77;font-size:16px")
            self.next.setText("Расписание недоступно")
            return
        st = self.last
        watch = st["watch"]
        self.watch.setText(dur(watch["elapsed_ms"] // 1000))
        self.wbtn.setText(
            " Пауза"
            if watch["running"]
            else " Продолжить"
            if watch["paused"]
            else " Секундомер"
        )
        ring = st["ring"]
        self.alert.setVisible(bool(ring))
        if ring:
            self.alerttext.setText(brief(title(ring), 29) + " • Время вышло")
            self.defer.setVisible(ring["kind"] == "alarm")
        items = [
            x
            for x in st["items"]
            if x["enabled"] or x["paused_s"] is not None or x["snooze_at"]
        ]
        items.sort(key=lambda x: x["snooze_at"] or x["fire_at"])
        active = [x for x in items if x["paused_s"] is None] or items
        if active:
            i = active[0]
            summary = brief(title(i), 30) + "     " + when(i, st["now"], self.zone)
            if len(active) > 1:
                summary += "    +" + str(len(active) - 1)
        elif watch["running"] or watch["paused"]:
            summary = "Секундомер    " + self.watch.text()
        else:
            summary = "Добавить будильник или напоминание"
        self.next.setText("  " + summary)
        key = json.dumps(items)
        if key != self.key:
            self.labels = {}
            self.key = key
            pane = QWidget()
            rows = column(pane, 0, 9)
            if not items:
                intro = card(rows)
                intro.addWidget(label("Ближайших событий нет", 22, weight=650))
                sub = label(
                    "Выберите действие внизу или скажите «Напомни через час полить цветы».",
                    18,
                    "#bec0cd",
                )
                sub.setWordWrap(True)
                intro.addWidget(sub)
            for i in items:
                line = row(9)
                card(rows, 12).addLayout(line)
                keyid = i["id"]
                name = label(brief(title(i), 24), 18, weight=650)
                name.setToolTip(title(i))
                line.addWidget(name, 1)
                time_label = label("", 19, PEACH, 650)
                self.labels[keyid] = time_label
                line.addWidget(time_label)
                ops = ["remove"]
                if i["kind"] == "timer":
                    ops.insert(0, "resume" if i["paused_s"] is not None else "pause")
                for op in ops:
                    x = button("", lambda op=op, k=keyid: self.act(op, k), op, "square")
                    helptext = {
                        "resume": "Продолжить",
                        "pause": "Пауза",
                        "remove": "Удалить",
                    }[op]
                    x.setToolTip(helptext)
                    x.setAccessibleName(helptext)
                    line.addWidget(x)
            rows.addStretch()
            self.listarea.setWidget(pane)
        for i in items:
            self.labels[i["id"]].setText(when(i, st["now"], self.zone))


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setApplicationName("Domovoy")
    app.setDesktopFileName("domovoy")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = Station()
    window.show()
    if "--phone" in sys.argv and "--preview" not in sys.argv:
        def standalone_phone():
            window.phone(start_now=True)
            # Do not leave an extra panel behind when a temporary remote expires.
            # Keep a player started from the phone alive, including a paused track.
            if window.library.player is None:
                window.close()

        QTimer.singleShot(0, standalone_phone)
    if "--preview" in sys.argv:
        app.processEvents()
        for tab in (0, 1, 3, 4, 5, 6):
            window.select(tab)
            app.processEvents()
            window.grab().save(f"snapshots/panel-{tab}.png")
        sys.exit()
    sys.exit(app.exec())
