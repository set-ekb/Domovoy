"""Local controls. Neither dialog starts playback or runs an imported command."""

import subprocess as sp

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QComboBox,
    QFileDialog,
    QLabel,
    QMessageBox,
    QTextBrowser,
)
import addons
import outputs


def dialog(parent, title):
    view = QDialog(parent)
    view.setWindowTitle("Домовой · " + title)
    view.resize(615, 385)
    layout = QVBoxLayout(view)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(12)
    head = QLabel(title)
    head.setStyleSheet("font-size:23px; font-weight:600; color:#ffb37e")
    layout.addWidget(head)
    combo = QComboBox()
    combo.setAccessibleName(title)
    layout.addWidget(combo)
    detail = QTextBrowser()
    layout.addWidget(detail, 1)
    note = QLabel()
    note.setWordWrap(True)
    note.setTextFormat(Qt.PlainText)
    layout.addWidget(note)
    row = QHBoxLayout()
    layout.addLayout(row)

    def add(name, fn):
        button = QPushButton(name)
        button.setAutoDefault(False)
        button.clicked.connect(lambda: fn())
        row.addWidget(button)
        return button

    return view, combo, detail, note, add


def sound(parent):
    view, combo, detail, note, add = dialog(parent, "Вывод звука")
    detail.setPlainText(
        "Меняется системный выход для новых потоков звука. Микрофон, громкость и режим Bluetooth сохраняются. Для уже открытого плеера может потребоваться повторный запуск."
    )

    def refresh():
        combo.clear()
        try:
            for device in outputs.outputs():
                combo.addItem(device.label, device.name)
                if device.current:
                    combo.setCurrentIndex(combo.count() - 1)
            note.setText(
                "Выбери устройство и нажми «Применить»."
                if combo.count()
                else "Нет подключённых выходов."
            )
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            sp.SubprocessError,
        ):
            note.setText("Не удалось получить список устройств.")
        apply.setEnabled(combo.count() > 0)

    def choose():
        try:
            result = outputs.select(combo.currentData())
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            sp.SubprocessError,
        ):
            result = "Не удалось выбрать выход. Проверь звуковую службу."
        refresh()
        note.setText(result)

    apply = add("Применить", choose)
    add("Обновить", refresh)
    add("Закрыть", view.accept)
    refresh()
    try:
        view.exec()
    finally:
        view.deleteLater()


def confirm(owner, title, body):
    box = QMessageBox(owner)
    box.setTextFormat(Qt.PlainText)
    box.setWindowTitle(title)
    box.setText(body)
    box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
    box.setDefaultButton(QMessageBox.No)
    return box.exec() == QMessageBox.Yes


def packs(parent):
    view, combo, detail, note, add = dialog(parent, "Расширения")
    view.resize(670, 490)

    def display():
        pack = combo.currentData()
        change.setEnabled(bool(pack))
        remove.setEnabled(bool(pack and not pack.builtin))
        if pack:
            detail.setPlainText(pack.preview())
            change.setText("Выключить" if pack.active else "Включить")
            note.setText(
                "Встроенное расширение" if pack.builtin else "Локальное расширение"
            )
        else:
            detail.clear()

    def refresh(preferred=None):
        combo.clear()
        for pack in addons.items():
            combo.addItem(
                ("Вкл   ·   " if pack.active else "Выкл   ·   ") + pack.title, pack
            )
            if pack.title == preferred:
                combo.setCurrentIndex(combo.count() - 1)
        display()

    def toggle():
        pack = combo.currentData()
        addons.set_enabled(pack.title, not pack.active)
        refresh(pack.title)

    def discard():
        pack = combo.currentData()
        if confirm(
            view,
            "Удалить расширение",
            "Убрать «" + pack.title + "» из каталога? Исходный файл сохранится.",
        ):
            addons.remove(pack.title)
            refresh()

    def install():
        path, _ = QFileDialog.getOpenFileName(
            view, "Импорт пакета команд", "", "Пакеты команд (*.json)"
        )
        if not path:
            return
        pack = addons.preview(path)
        if confirm(
            view,
            "Добавить «" + pack.title + "»?",
            pack.preview() + "\n\nПосле импорта пакет будет выключен.",
        ):
            addons.install(pack)
            refresh(pack.title)

    def guarded(fn):
        def run():
            try:
                fn()
            except (ValueError, OSError, TypeError, KeyError, RecursionError) as exc:
                note.setText(
                    str(exc)[:160]
                    if isinstance(exc, ValueError)
                    else "Не удалось прочитать или изменить каталог."
                )

        return run

    change = add("Включить", guarded(toggle))
    add("Импорт JSON", guarded(install))
    remove = add("Удалить", guarded(discard))
    add("Закрыть", view.accept)
    combo.currentIndexChanged.connect(display)
    display()
    guarded(refresh)()
    try:
        view.exec()
    finally:
        view.deleteLater()
