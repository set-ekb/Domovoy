"""Personal style preferences. Only the active description joins a cloud request."""

import json
import os
import tempfile
import threading
from pathlib import Path
import re

ROOT = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "domovoy"
FILE = ROOT / "characters.json"
LOCK = threading.RLock()
PRESETS = {
    "Домовой": "Говори на ты, тепло и просто. Помоги решить вопрос без лишнего вступления.",
    "Краткий": "Отвечай одной короткой фразой с самым важным фактом или действием.",
    "Инженер": "Сначала дай вывод, затем объясни причину и предложи один проверяемый шаг. Явно обозначай предположения.",
    "Дворецкий": "Держись сдержанно и доброжелательно. Обращайся на вы. Изредка допускай мягкую иронию.",
}


def load():
    if not FILE.exists():
        return "Домовой", {}
    if FILE.is_symlink() or FILE.stat().st_mode & 0o077:
        raise ValueError("Ограничь доступ к characters.json правами 600.")
    data = json.loads(FILE.read_text())
    if not isinstance(data, dict) or not isinstance(data.get("custom"), dict):
        raise ValueError("Ошибка формата characters.json")
    custom = data["custom"]
    for name, text in custom.items():
        if (
            name in PRESETS
            or not re.fullmatch(r"[\w -]{1,32}", name)
            or not isinstance(text, str)
            or not 1 <= len(text.strip()) <= 3500
        ):
            raise ValueError("Проверь имя и описание характера.")
    active = data.get("active")
    if not isinstance(active, str) or active not in PRESETS | custom:
        raise ValueError("Неизвестный характер")
    return active, custom


def profiles():
    try:
        active, custom = load()
        return active, PRESETS | custom
    except (OSError, ValueError):
        return "Домовой", PRESETS.copy()


def save(name, text=None):
    with LOCK:
        _, custom = load()
        if text is not None:
            if (
                not re.fullmatch(r"[\w -]{1,32}", name)
                or not 1 <= len(text.strip()) <= 3500
            ):
                raise ValueError(
                    "Имя — до 32 букв и цифр, описание — от 1 до 3500 символов."
                )
            if any(
                k.casefold() == name.casefold() and (k in PRESETS or k != name)
                for k in PRESETS | custom
            ):
                raise ValueError("Выбери новое имя.")
            custom[name] = text.strip()
        if name not in PRESETS | custom:
            raise ValueError("Нет такого характера.")
        FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=FILE.parent, delete=False) as tmp:
            json.dump(
                dict(active=name, custom=custom), tmp, ensure_ascii=False, indent=2
            )
        os.replace(tmp.name, FILE)


def handle(s):
    switch = re.fullmatch(
        r"(?:включи |выбери |поставь |смени )?(?:характер|стиль|манеру)(?: на)? (.+)", s
    )
    if not switch and s not in (
        "характеры",
        "какие есть характеры",
        "какой у тебя характер",
        "стили общения",
    ):
        return None
    active, choices = profiles()
    if switch:
        for name in choices:
            if switch[1].strip(' «»"').casefold() == name.casefold():
                try:
                    save(name)
                    return f"Теперь говорю в стиле «{name}»."
                except (ValueError, OSError):
                    return (
                        "Не удалось сохранить характер. Проверь файл characters.json."
                    )
    return f"Сейчас — «{active}». Доступны " + ", ".join(choices) + "."
