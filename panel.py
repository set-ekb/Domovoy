#!/usr/bin/python3
"""Домовой · desktop station. Qt paints only changed regions."""

import sys, os, json, threading, subprocess as sp, signal
from datetime import datetime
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
    QTextBrowser,
)
from PySide6.QtCore import Qt, QSize, QTimer, Signal, QSettings
from PySide6.QtGui import QKeySequence, QShortcut
from scene import Landscape, icon
import bridge as b
import services

os.chdir(b.BASE)
PEACH = "#ffab70"
FONT = "Adwaita Sans"
STYLE = """
QWidget{background:transparent;color:#faf6f2;font: 19px "Adwaita Sans";}
QWidget#body,QDialog{background:#101115;}
QFrame#card{background:#1c1d24;border:1px solid #30313a;border-radius:22px;}
QPushButton,QLineEdit{background:#292b34;border:1px solid #363842;border-radius:15px;padding:0 16px;min-height:48px;font-weight:600;}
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


class Station(QWidget):
    notice = Signal(str, str)
    finished = Signal()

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
        self.dialog_left = 0
        self.zone = b.zone()
        self.key = None
        self.labels = {}
        self.last = {}
        self.process = None
        self.busy = False
        self.cancel = threading.Event()
        self.tab = 0
        self.pending = None
        self.notice.connect(self.show_reply)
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
        h = column(self.hero, 28, 0)
        h.addStretch()
        self.date = label("", 21, "#ffcdac", 600)
        self.clock = label("", 78, "#fffaf2", 650)
        self.place = label("", 16, "#d3cfda")
        h.addWidget(self.date)
        h.addWidget(self.clock)
        h.addWidget(self.place)
        h.addStretch()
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
        for i in range(5):
            w = QWidget()
            pages.append(column(w, 0, 12))
            self.stack.addWidget(w)
        home, sched, notes, tools, settings = pages
        chat = card(home)
        self.caption = label("Готов к разговору", 18, PEACH, 700)
        conversation_bar = row()
        conversation_bar.addWidget(self.caption, 1)
        self.dialog = button("Диалог ×3", self.dialog_start, "chat")
        self.dialog.setToolTip(
            "До трёх голосовых реплик. После ответа микрофон включается снова. Стоп — Esc."
        )
        conversation_bar.addWidget(self.dialog)
        self.clear = button("Новый разговор", self.reset_chat)
        conversation_bar.addWidget(self.clear)
        chat.addLayout(conversation_bar)
        self.message = QTextBrowser()
        self.message.setOpenExternalLinks(False)
        self.message.setStyleSheet("font-size:24px;color:#f7f5f4;")
        self.message.setMinimumHeight(68)
        self.message.setPlainText("Нажмите «Говорить» или напишите вопрос.")
        chat.addWidget(self.message, 1)
        home.setStretch(0, 1)
        self.quick = row(8)
        for text, cmd in [
            ("Чай · 5 мин", "таймер чай на пять минут"),
            ("Секундомер", "запусти секундомер"),
            ("Который час?", "который час"),
        ]:
            self.quick.addWidget(button(text, lambda q=cmd: self.start(q)), 1)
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
        line.addWidget(button("Последние 20", self.show_notes))
        notes.addLayout(line)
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
        self.archive = button("Сохранить копию заметок и расписания", self.backup)
        tools.addWidget(self.archive)
        self.archive_status = label(
            "Архив останется в домашней папке. Пароли не копируются.", 16, "#bdc2cd"
        )
        self.archive_status.setWordWrap(True)
        tools.addWidget(self.archive_status)
        tools.addStretch()
        opts = card(settings)
        opts.addWidget(label("Настройки станции", 22, PEACH, 700))
        self.check = QCheckBox("Отправлять вопросы в ChatGPT")
        self.check.setChecked(self.cloud)
        self.check.toggled.connect(self.toggle_cloud)
        opts.addWidget(self.check)
        info = label(
            "Речь распознаётся локально. Заметки и расписание остаются на NUC. «Диалог» — до трёх реплик. Четыре последних облачных вопроса и ответа участвуют в уточнениях до пяти минут.",
            17,
            "#c7c8d3",
        )
        info.setWordWrap(True)
        opts.addWidget(info)
        self.devices = label("", 16, "#c7c8d3")
        self.devices.setWordWrap(True)
        opts.addWidget(self.devices)
        opts.addWidget(button("На главную", lambda: self.select(0), "back"))
        settings.addStretch()
        bottom = row(10)
        self.entry = QLineEdit()
        self.entry.setMaxLength(1800)
        self.entry.returnPressed.connect(self.submit)
        self.entry.setPlaceholderText("Спросите Домового…")
        self.entry.setMinimumHeight(58)
        bottom.addWidget(self.entry, 1)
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
        self.select(0)
        self.idle()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.refresh()
        for key, fn in [("F4", self.talk), ("Escape", self.escape), ("F11", self.full)]:
            k = QShortcut(QKeySequence(key), self)
            k.activated.connect(fn)

    def full(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def resizeEvent(self, e):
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
            ("ChatGPT" if self.cloud else "Без облака")
            + "     ·     F4  Микрофон     ·     F11  Во весь экран"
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
        if n and self.busy and self.dialog_left:
            self.stop()
        self.tab = n
        self.stack.setCurrentIndex(n)
        for i, x in enumerate(self.tabs):
            x.setChecked(i == n)
        if n == 2:
            self.show_notes()
        if n == 4:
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

    def show_reply(self, caption, text):
        self.caption.setText(caption)
        if text:
            self.message.setPlainText(text)

    def talk(self):
        if self.busy:
            self.stop()
        else:
            self.start("")

    def stop(self):
        self.dialog_left = 0
        self.cancel.set()
        p = self.process
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        self.show_reply("Остановлено", "")

    def idle(self):
        self.busy = False
        self.dialog.setEnabled(True)
        self.clear.setEnabled(True)
        if (
            self.dialog_left > 0
            and not self.cancel.is_set()
            and self.tab == 0
            and self.isActiveWindow()
        ):
            self.start("")
            return
        self.dialog_left = 0
        self.mic.setText("  Говорить")
        self.mic.setIcon(icon("mic", "#2b190d"))
        self.send.setEnabled(True)
        self.set_hint()
        self.refresh()

    def start(self, text):
        if self.busy:
            return
        self.select(0)
        self.cancel.clear()
        self.busy = True
        self.dialog.setEnabled(False)
        self.clear.setEnabled(False)
        self.send.setEnabled(False)
        self.mic.setText("  Стоп")
        self.mic.setIcon(icon("stop", "#2b190d"))
        if self.dialog_left:
            self.hint.setText(
                f"Диалог   ·   Реплика {4 - self.dialog_left} из 3   ·   Esc — завершить"
            )
        self.show_reply(
            "Обрабатываю…" if text else "Загружаю распознавание…",
            text or ("" if 0 < self.dialog_left < 3 else "Дождитесь надписи «Слушаю»"),
        )
        threading.Thread(target=self.run, args=(text,), daemon=True).start()

    def run(self, text):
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
                        else "Говорите. Запись завершится после паузы.",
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
            if not text:
                text = json.loads(child(voice + ["--listen"], 15, listen=True))["text"]
                if not text:
                    raise RuntimeError("Не расслышал. Попробуйте ещё раз.")
            if self.cancel.is_set():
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
            src, answer = b.ask(text, self.cloud, child, self.conversation)
            if self.cancel.is_set():
                return
            self.notice.emit(src, answer)
            if self.speak:
                pcm = child(voice + ["--speech"], 15, answer[:500].encode())
                self.notice.emit("Озвучиваю", "")
                child(
                    [
                        "pw-play",
                        "--raw",
                        "--rate=22050",
                        "--channels=1",
                        "--format=s16",
                        "--volume=0.45",
                        "-",
                    ],
                    70,
                    pcm,
                )
                if not self.cancel.is_set():
                    self.notice.emit(src, "")
        except Exception as ex:
            self.dialog_left = 0
            if not self.cancel.is_set():
                self.notice.emit(
                    "Проверьте озвучку" if "answer" in locals() else "Не получилось",
                    "" if "answer" in locals() else brief(str(ex), 170),
                )
        finally:
            self.finished.emit()

    def closeEvent(self, ev):
        if self.busy:
            self.stop()
        super().closeEvent(ev)

    def refresh(self):
        self.conversation.snapshot()
        now = datetime.now(self.zone)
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
        self.place.setText(
            here + "   ·   UTC" + now.strftime("%z")[:3] + ":" + now.strftime("%z")[3:]
        )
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
    if "--preview" in sys.argv:
        app.processEvents()
        for tab in (0, 1, 3, 4):
            window.select(tab)
            app.processEvents()
            window.grab().save(f"snapshots/panel-{tab}.png")
        sys.exit()
    sys.exit(app.exec())
