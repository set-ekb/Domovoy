"""Local, versioned action packs. Read-only built-ins plus explicitly imported JSON."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import tempfile
import threading

import extensions
import services

LOCK = threading.RLock()
FILE = "action-packs.json"
BUILTINS = {
    "Сводка дня": {
        "утро": ["погода", "погода вечером"],
        "планы на завтра": ["погода завтра"],
    },
    "Станция": {
        "проверка станции": ["статус системы", "громкость", "статус плеера"],
    },
    "Жребий": {
        "монетка": ["подбрось монету"],
        "кубик": ["брось кубик"],
    },
}


@dataclass(frozen=True)
class Pack:
    title: str
    commands: dict
    active: bool
    builtin: bool = False

    def preview(self):
        return "\n\n".join(
            f"«Навык {phrase}»\n"
            + "\n".join(f"  {i}. {step}" for i, step in enumerate(steps, 1))
            for phrase, steps in self.commands.items()
        )


def unique(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("Повторяется поле в файле.")
        data[key] = value
    return data


def check(title, commands):
    if (
        not isinstance(title, str)
        or not re.fullmatch("[а-яА-ЯёЁa-zA-Z0-9][а-яА-ЯёЁa-zA-Z0-9 -]{1,35}", title)
        or title != title.strip()
    ):
        raise ValueError("Проверь название расширения.")
    if not isinstance(commands, dict) or not 1 <= len(commands) <= 12:
        raise ValueError("Нужно от 1 до 12 команд.")
    for name, steps in commands.items():
        if (
            not isinstance(name, str)
            or not re.fullmatch("[а-яёa-z0-9][а-яёa-z0-9 -]{1,48}", name)
            or " ".join(name.split()) != name
            or not extensions.actions(steps)
        ):
            raise ValueError("Проверь фразу и разрешённые действия.")


def key(text):
    return " ".join(text.casefold().replace("ё", "е").split())


def catalog(data):
    if (
        set(data) != {"custom", "disabled"}
        or not isinstance(data["custom"], dict)
        or not isinstance(data["disabled"], list)
    ):
        raise ValueError("Ошибка конфигурации расширений.")
    if len(data["custom"]) > 30 or set(data["custom"]).intersection(BUILTINS):
        raise ValueError("Уже есть такое расширение или каталог заполнен.")
    titles = set()
    phrases = set()
    result = []
    for title, commands in (BUILTINS | data["custom"]).items():
        check(title, commands)
        if key(title) in titles:
            raise ValueError("Название занято.")
        titles.add(key(title))
        for phrase in commands:
            if key(phrase) in phrases:
                raise ValueError("Фраза уже занята другим расширением.")
            phrases.add(key(phrase))
        result.append(
            Pack(title, commands, title not in data["disabled"], title in BUILTINS)
        )
    return result


def read():
    if (
        not (services.CONFIG / FILE).is_symlink()
        and not (services.CONFIG / FILE).exists()
    ):
        return {"custom": {}, "disabled": []}
    return services.private_json(FILE)


def items():
    with LOCK:
        return catalog(read())


def save(data):
    catalog(data)
    content = json.dumps(data, ensure_ascii=False, indent=2).encode()
    if len(content) > 65536:
        raise ValueError("Недостаточно места в каталоге расширений.")
    services.CONFIG.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=services.CONFIG, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            os.replace(tmp, services.CONFIG / FILE)
        finally:
            tmp.unlink(missing_ok=True)


def preview(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.suffix.lower() != ".json":
        raise ValueError("Выбери обычный файл JSON.")
    with path.open("rb") as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError("Файл должен быть не больше 16 КБ.")
    try:
        data = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Не удалось разобрать JSON.") from exc
    if (
        not isinstance(data, dict)
        or set(data) != {"version", "title", "commands"}
        or type(data["version"]) is not int
        or data["version"] != 1
    ):
        raise ValueError("Ожидается пакет команд версии 1.")
    check(data["title"], data["commands"])
    return Pack(data["title"], data["commands"], False)


def install(pack):
    with LOCK:
        data = read()
        if pack.title in BUILTINS or pack.title in data["custom"]:
            raise ValueError("Название уже занято.")
        data["custom"][pack.title] = pack.commands
        data["disabled"].append(pack.title)
        save(data)


def set_enabled(title, enabled):
    with LOCK:
        data = read()
        if title not in BUILTINS and title not in data["custom"]:
            raise ValueError("Нет такого расширения.")
        disabled = set(data["disabled"])
        (disabled.discard if enabled else disabled.add)(title)
        data["disabled"] = sorted(disabled)
        save(data)


def remove(title):
    with LOCK:
        data = read()
        if title not in data["custom"]:
            raise ValueError("Встроенное расширение можно выключить.")
        del data["custom"][title]
        data["disabled"] = [t for t in data["disabled"] if t != title]
        save(data)


def handle(text):
    if text not in (
        "мои навыки",
        "расширения",
        "список расширений",
        "навык",
    ) and not text.startswith("навык "):
        return None
    try:
        entries = items()
        if not text.startswith("навык "):
            phrases = [
                phrase for pack in entries if pack.active for phrase in pack.commands
            ]
            return (
                ("Скажи «навык» и название. " + ", ".join(phrases))
                if phrases
                else "Расширения выключены."
            )
        wanted = key(text[6:])
        for pack in entries:
            for phrase, steps in pack.commands.items():
                if key(phrase) == wanted:
                    if not pack.active:
                        return "Расширение выключено. Открой «Сервисы → Расширения»."
                    return "\n".join(action() for action in extensions.actions(steps))
        return "Такого навыка нет. Скажи «Мои навыки»."
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return "Не удалось выполнить навык. Проверь каталог расширений."
