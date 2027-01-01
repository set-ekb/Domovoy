"""Russian light commands. A follow-up can only use the last explicit room."""

from dataclasses import dataclass
import re

from desktop import spoken_number


@dataclass(frozen=True)
class Request:
    action: str
    room: str = ""
    level: int | None = None


def percent(value):
    if value is None:
        return None
    number = int(value) if re.fullmatch("[0-9]{1,3}", value) else spoken_number(value)
    if number is None or not 0 <= number <= 100:
        raise ValueError
    return number


def parse(text, previous=None):
    s = " ".join(text.lower().replace("ё", "е").strip(" .!?").split())
    last = previous if isinstance(previous, Request) else None
    if s in (
        "умный дом",
        "комнаты",
        "какие комнаты",
        "список комнат",
        "комнаты и сцены",
    ):
        return Request("list")
    scene = re.fullmatch(r"(?:сценарий дома|запусти сцену) (?:в )?(.+)", s)
    if scene:
        return Request("scene", scene[1])
    # A question without an explicit action is always read-only.
    check = re.fullmatch(
        r"(?:горит ли свет|горит свет|включен ли свет|включен свет|состояние света|какая яркость(?: света)?|проверь свет|свет)(?: (?:в|на) (.+?))?(?: (?:включен|горит))?",
        s,
    )
    if check:
        return Request("status", check[1] or (last.room if last else ""))
    match = re.fullmatch(
        r"(включи свет|выключи свет|погаси свет|зажги свет|(?:установи |поставь |сделай )?яркость(?: света)?)(?: (.+))?",
        s,
    )
    if match:
        verb, rest = match[1], match[2] or ""
        off = verb in ("выключи свет", "погаси свет")
        level = None
        amount = re.fullmatch(
            r"(?:(.+?) на |на )?([0-9]{1,3}|[а-я]+(?: [а-я]+)?)(?: ?%| процент(?:а|ов)?)",
            rest,
        )
        if amount:
            if off:
                raise ValueError
            level = percent(amount[2])
            rest = amount[1] or ""
        elif "яркость" in verb:
            if not rest:
                return Request("status", last.room if last else "")
            raise ValueError
        rest = re.sub(r"^(в|на) ", "", rest)
        if "%" in rest or "процент" in rest:
            raise ValueError
        return Request(
            "off" if off or level == 0 else "on",
            rest or (last.room if last else ""),
            level,
        )
    if last:
        if not last.room:
            room = re.fullmatch(r"(?:в|на) ([а-яa-z0-9 -]{1,45})", s)
            if room and "процент" not in s:
                return Request(last.action, room[1], last.level)
        else:
            follow = re.fullmatch(
                r"(?:а )?(?:теперь )?(?:сделай |поставь )?на ([а-я0-9 ]+?)(?: ?%| процент(?:а|ов)?)",
                s,
            )
            if follow:
                level = percent(follow[1])
                return Request("off" if level == 0 else "on", last.room, level)
            if s in (
                "а теперь выключи",
                "теперь выключи",
                "а теперь включи",
                "теперь включи",
            ):
                return Request("off" if s.endswith("выключи") else "on", last.room)
    return None
