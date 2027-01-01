"""Local, opt-in setup for Home Assistant. Only a read request is used here."""

import http.client
import json
import os
import re
import ssl
import tempfile
import threading
import urllib.error
import urllib.request
from copy import deepcopy
from queue import SimpleQueue

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

import services

FILE = "home.json"
LIMIT = 4 * 1024 * 1024
ENTITY = re.compile(r"(light|sensor|binary_sensor)\.[a-z0-9_]{1,240}")


def load():
    path = services.CONFIG / FILE
    if not path.is_symlink() and not path.exists():
        return {}
    if not path.is_file():
        raise ValueError
    saved = services.private_json(FILE)
    services.home_endpoint(saved["url"], saved["token"])
    for group in ("sensors", "lights"):
        mapping = saved.get(group, {})
        if not isinstance(mapping, dict):
            raise TypeError
        for value in mapping.values():
            ids = value if group == "lights" and isinstance(value, list) else [value]
            if not 1 <= len(ids) <= 32:
                raise ValueError
            for entity in ids:
                if not isinstance(entity, str) or not ENTITY.fullmatch(entity):
                    raise ValueError
                if entity.startswith("light.") != (group == "lights"):
                    raise ValueError
    return saved


def connection(saved, address, typed):
    address = address.strip()
    if address.endswith("//"):
        raise ValueError("Нужен адрес HTTPS без пути.")
    address = address.removesuffix("/")
    same = bool(saved) and address == saved["url"].rstrip("/")
    if not typed and not same:
        raise ValueError("Для этого адреса введи токен Home Assistant.")
    token = typed or saved["token"]
    root, _ = services.home_endpoint(address, token)
    if saved and not same:
        # A configured station must never forward its secret or its permissions.
        raise ValueError("Смена сервера требует отдельной настройки home.json.")
    data = deepcopy(saved)
    data.update(url=root, token=token)
    return data


def discover(config):
    root, headers = services.home_endpoint(config["url"], config["token"])
    req = urllib.request.Request(root + "/api/states", headers=headers)
    op = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), services.NoRedirect
    )
    with op.open(req, timeout=6) as response:
        raw = response.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise TypeError
    devices = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        entity = row.get("entity_id")
        if not isinstance(entity, str) or not ENTITY.fullmatch(entity):
            continue
        attrs = row.get("attributes")
        title = attrs.get("friendly_name") if isinstance(attrs, dict) else ""
        title = " ".join(title.split())[:70] if isinstance(title, str) else ""
        devices[entity] = title or entity
    return devices


def check(config, result):
    try:
        devices = discover(config)
    except urllib.error.HTTPError as exc:
        exc.close()
        error = (
            "Проверь токен и права в Home Assistant."
            if exc.code in (401, 403)
            else "Сервер не принял запрос. Проверь адрес."
        )
    except (OSError, http.client.HTTPException) as exc:
        if isinstance(getattr(exc, "reason", exc), ssl.SSLCertVerificationError):
            error = "Сертификат HTTPS не прошёл проверку."
        else:
            error = "Нет связи. Проверь адрес, порт и сеть."
    except (ValueError, TypeError, RecursionError, OverflowError):
        error = "Не удалось прочитать список устройств Home Assistant."
    else:
        result.put((devices, ""))
        return
    result.put(({}, error))


def assign(config, devices, entity, alias):
    if (
        not isinstance(entity, str)
        or entity not in devices
        or not ENTITY.fullmatch(entity)
    ):
        raise ValueError("Выбери устройство из списка.")
    alias = " ".join(alias.lower().split())
    if not re.fullmatch(r"[а-яёa-z0-9][а-яёa-z0-9 -]{0,39}", alias):
        raise ValueError("Введи короткое имя из букв, цифр, пробелов или дефиса.")
    light = entity.startswith("light.")
    group = config.setdefault("lights" if light else "sensors", {})
    keys = [
        k for k in group if k.casefold().replace("ё", "е") == alias.replace("ё", "е")
    ]
    if not light:
        if keys:
            raise ValueError("Имя датчика занято. Удали старую привязку или смени имя.")
        group[alias] = entity
        return
    if len(keys) > 1:
        raise ValueError("У нескольких комнат одинаковое имя.")
    alias = keys[0] if keys else alias
    ids = group.get(alias, [])
    if isinstance(ids, str):
        ids = [ids]
    if entity in ids or len(ids) >= 32:
        raise ValueError("Лампа уже добавлена или в комнате уже 32 лампы.")
    group[alias] = [*ids, entity]


def save(config, original):
    encoded = json.dumps(config, ensure_ascii=False, indent=2).encode()
    if len(encoded) > 65536:
        raise ValueError("Слишком много привязок для home.json.")
    services.CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=services.CONFIG, delete=False) as f:
        try:
            f.write(encoded)
            f.flush()
            os.fsync(f.fileno())
            if load() != original:
                raise ValueError("Настройки изменились. Открой окно заново.")
            os.replace(f.name, services.CONFIG / FILE)
        finally:
            if os.path.exists(f.name):
                os.unlink(f.name)


class Setup(QDialog):
    def __init__(self, parent, saved):
        super().__init__(parent)
        self.setWindowTitle("Домовой · Умный дом")
        self.resize(720, 680)
        self.saved = saved
        self.devices = {}
        self.config = None
        self.result = SimpleQueue()
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.checked)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        intro = QLabel(
            "Home Assistant · выбери сервер и получи список ламп и датчиков. "
            "Проверка только читает список. Команды доступны после сохранения."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.address = QLineEdit(saved.get("url", ""))
        self.address.setAccessibleName("Адрес Home Assistant")
        self.address.setPlaceholderText("https://адрес-сервера")
        self.address.setReadOnly(bool(saved))
        layout.addWidget(self.address)
        self.token = QLineEdit()
        self.token.setAccessibleName("Токен Home Assistant")
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setMaxLength(4096)
        self.token.setPlaceholderText(
            "Сохранённый токен · оставь пустым или введи новый"
            if saved
            else "Токен доступа · вводи только здесь"
        )
        layout.addWidget(self.token)
        self.find = QPushButton("Получить устройства")
        self.find.clicked.connect(self.begin)
        layout.addWidget(self.find)
        self.note = QLabel(
            "Устройства не выбраны." if not saved else "Настройки загружены."
        )
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.devices_box = QComboBox()
        self.devices_box.setAccessibleName("Лампы и датчики")
        self.devices_box.setMinimumContentsLength(15)
        self.devices_box.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.devices_box.currentIndexChanged.connect(self.example)
        layout.addWidget(self.devices_box)
        names = QHBoxLayout()
        self.alias = QLineEdit()
        self.alias.setAccessibleName("Имя для голосовых команд")
        self.alias.setMaxLength(40)
        self.add = QPushButton("Добавить")
        self.add.clicked.connect(self.add_device)
        names.addWidget(self.alias, 1)
        names.addWidget(self.add)
        layout.addLayout(names)
        layout.addWidget(QLabel("Разрешённые устройства"))
        self.rows = QListWidget()
        self.rows.setAccessibleName("Разрешённые устройства")
        layout.addWidget(self.rows, 1)
        buttons = QHBoxLayout()
        self.remove = QPushButton("Убрать из списка")
        self.remove.clicked.connect(self.remove_device)
        self.save_button = QPushButton("Сохранить")
        self.save_button.clicked.connect(self.apply)
        cancel = QPushButton("Закрыть")
        cancel.clicked.connect(self.reject)
        for button in (self.remove, self.save_button, cancel):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.address.textChanged.connect(self.invalidate)
        self.token.textChanged.connect(self.invalidate)
        self.address.textChanged.connect(self.token.clear)
        self.invalidate()

    def invalidate(self):
        self.config = None
        self.devices = {}
        self.devices_box.clear()
        self.note.setText("Проверь подключение, чтобы изменить список.")
        self.draw()

    def begin(self):
        if self.poll.isActive():
            return
        try:
            config = connection(self.saved, self.address.text(), self.token.text())
        except ValueError as exc:
            self.note.setText(str(exc))
            return
        self.token.clear()
        self.invalidate()
        self.config = config
        for control in (self.find, self.address, self.token):
            control.setEnabled(False)
        self.note.setText("Запрашиваю список…")
        threading.Thread(target=check, args=(config, self.result), daemon=True).start()
        self.poll.start(100)

    def checked(self):
        if self.result.empty():
            return
        self.poll.stop()
        self.devices, error = self.result.get()
        for control in (self.find, self.address, self.token):
            control.setEnabled(True)
        if error:
            self.config = None
            self.note.setText(error)
        else:
            for entity, title in sorted(self.devices.items(), key=lambda item: item[1]):
                self.devices_box.addItem(f"{title} · {entity}", entity)
            self.note.setText(
                f"Найдено устройств — {len(self.devices)}. Добавь нужные и сохрани."
                if self.devices
                else "Сервер доступен. Лампы и датчики не найдены."
            )
        self.draw()

    def example(self):
        lamp = (self.devices_box.currentData() or "").startswith("light.")
        self.alias.clear()
        self.alias.setPlaceholderText(
            "Комната, например «зале» или «кухне»"
            if lamp
            else "Имя датчика, например «кухня»"
        )

    def draw(self):
        self.rows.clear()
        self.links = []
        data = self.config or self.saved
        for kind in ("lights", "sensors"):
            for name, ids in data.get(kind, {}).items():
                for entity in ids if isinstance(ids, list) else [ids]:
                    self.links.append((kind, name, entity))
                    self.rows.addItem(f"{name}   ·   {entity}")
        self.remove.setEnabled(bool(self.links) and self.config is not None)
        self.save_button.setEnabled(self.config is not None)
        for control in (self.devices_box, self.alias, self.add):
            control.setEnabled(bool(self.devices))

    def add_device(self):
        try:
            assign(
                self.config,
                self.devices,
                self.devices_box.currentData(),
                self.alias.text(),
            )
        except ValueError as exc:
            self.note.setText(str(exc))
            return
        self.draw()
        self.note.setText(
            "Лампа добавлена. Для группы укажи одну и ту же комнату."
            if self.devices_box.currentData().startswith("light.")
            else "Датчик добавлен. После сохранения скажи «Датчик "
            + self.alias.text().strip()
            + "»."
        )
        self.alias.clear()

    def remove_device(self):
        index = self.rows.currentRow()
        if index == -1:
            self.note.setText("Сначала выбери строку.")
            return
        kind, name, entity = self.links[index]
        mapping = self.config[kind]
        if isinstance(mapping[name], list) and len(mapping[name]) > 1:
            mapping[name].remove(entity)
        else:
            del mapping[name]
        self.draw()
        self.note.setText("Привязка убрана. На сервере устройство останется.")

    def apply(self):
        if self.config is None or self.poll.isActive():
            return
        try:
            save(self.config, self.saved)
        except (OSError, ValueError, TypeError, KeyError):
            self.note.setText(
                "Файл не сохранён. Проверь права или открой настройки заново."
            )
            return
        self.accept()


def show(parent):
    try:
        saved = load()
    except (KeyError, ValueError, OSError, TypeError):
        QMessageBox.warning(
            parent, "Умный дом", "Проверь home.json и права доступа 600."
        )
        return
    dlg = Setup(parent, saved)
    try:
        dlg.exec()
    finally:
        dlg.poll.stop()
        dlg.deleteLater()
