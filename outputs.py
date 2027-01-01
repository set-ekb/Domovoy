"""Select one of the existing PipeWire/PulseAudio outputs without profile changes."""

import json
import subprocess as sp
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Output:
    name: str
    title: str
    kind: str
    current: bool
    volume: int | None
    muted: bool

    @property
    def label(self):
        level = (
            "без звука"
            if self.muted
            else (
                f"{self.volume}%" if self.volume is not None else "уровень неизвестен"
            )
        )
        return f"{self.title} · {level}"


def pact(*args):
    return sp.check_output(
        ["pactl", *args], text=True, timeout=3, stderr=sp.DEVNULL
    ).strip()


def outputs():
    current = pact("get-default-sink")
    items = json.loads(pact("--format=json", "list", "sinks"))
    result = []
    for row in items:
        name = row["name"]
        if (
            not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.:-]{0,191}", name)
            or name == "auto_null"
        ):
            continue
        title = " ".join(str(row.get("description") or name).split())[:72]
        kind = (
            "hdmi"
            if "hdmi" in name.lower()
            else ("bluetooth" if name.startswith("bluez_output.") else "other")
        )
        levels = [
            int(v["value_percent"][:-1])
            for v in row.get("volume", {}).values()
            if re.fullmatch(r"\d+%", v.get("value_percent", ""))
        ]
        result.append(
            Output(
                name,
                title,
                kind,
                name == current,
                max(levels, default=None),
                bool(row.get("mute")),
            )
        )
    return result


def select(name):
    devices = outputs()
    target = next((item for item in devices if item.name == name), None)
    if target is None:
        return "Выход отключён. Обнови список устройств."
    if target.current:
        return "Уже выбран выход «" + target.title + "»."
    previous = next((x.name for x in devices if x.current), None)
    mic = pact("get-default-source")
    try:
        pact("set-default-sink", target.name)
        if pact("get-default-source") != mic:
            pact("set-default-source", mic)
        if pact("get-default-sink") != target.name or pact("get-default-source") != mic:
            raise ValueError("Не удалось подтвердить маршрут.")
    except (OSError, sp.SubprocessError, ValueError):
        try:
            if previous:
                pact("set-default-sink", previous)
            if pact("get-default-source") != mic:
                pact("set-default-source", mic)
        except (OSError, sp.SubprocessError):
            return "Устройство отключилось. Проверь выход и микрофон в системе."
        return "Не удалось подтвердить переключение. Проверь подключение."
    return "Выбран выход «" + target.title + "». Микрофон сохранён."


def handle(text):
    target = {
        "звук на телевизор": "hdmi",
        "переключи звук на телевизор": "hdmi",
        "звук на наушники": "bluetooth",
        "переключи звук на наушники": "bluetooth",
    }.get(text)
    if not target and text not in (
        "куда идет звук",
        "куда идёт звук",
        "аудиовыходы",
        "покажи аудиовыходы",
    ):
        return None
    try:
        devices = outputs()
        if target:
            options = [item for item in devices if item.kind == target]
            if not options:
                return "Выход не подключён. Проверь настройки звука."
            if len(options) > 1:
                return "Доступно несколько выходов. Выбери нужный в «Сервисы → Вывод звука»."
            return select(options[0].name)
        if text.startswith("куда"):
            return next(
                ("Звук идёт на " + x.label for x in devices if x.current),
                "Выход не определён.",
            )
        return (
            "\n".join(("Выбран · " if x.current else "") + x.label for x in devices)
            or "Нет доступных выходов."
        )
    except (
        OSError,
        sp.SubprocessError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ):
        return "Нет связи со звуковой службой."
