"""Local declarative extensions. No Python plug-ins or arbitrary shell access."""

import re
import random
import services
import weather
import desktop


def actions(steps):
    commands = {
        "погода": lambda: weather.answer("погода"),
        "погода вечером": lambda: weather.answer("погода вечером"),
        "погода завтра": lambda: weather.answer("погода завтра"),
        "статус плеера": lambda: services.media("Status"),
        "подбрось монету": lambda: random.choice(("Орёл","Решка")),
        "брось кубик": lambda: f"Выпало {random.randint(1,6)}.",
        "статус системы": desktop.status,
        "громкость": lambda: desktop.volume("громкость"),
        "пауза музыки": lambda: services.media("Pause"),
        "продолжи музыку": lambda: services.media("Play"),
    }
    if not isinstance(steps, list) or not 1 <= len(steps) <= 6:
        return []
    plan = []
    for text in steps:
        if not isinstance(text, str):
            return []
        if text in commands:
            plan.append(commands[text])
        elif re.fullmatch(
            r"(включи свет|выключи свет|запусти сцену|проверь свет) [а-яёa-z0-9 -]{1,40}", text
        ):
            plan.append(lambda q=text: services.home_action(q))
        else:
            return []
    return plan


def handle(s):
    if not (s.startswith("выполни сценарий ") or s == "мои сценарии"):
        return None
    try:
        cfg = services.private_json("routines.json")
        if s == "мои сценарии":
            return (
                ", ".join(k for k, v in cfg.items() if actions(v)) or "Нет сценариев."
            )
        plan = actions(cfg.get(s.removeprefix("выполни сценарий ")))
        if not plan:
            return "Проверь название и разрешённые действия сценария."
        return "\n".join(step() for step in plan)
    except (OSError, ValueError, KeyError, TypeError):
        return "Проверь routines.json и подключение устройств."


def run_due(now, schedule):
    """Daily station time, no catch-up after sleep or a power loss."""
    name = schedule.get(now.strftime("%H:%M"))
    if not isinstance(name, str) or not name.strip():
        return
    handle("выполни сценарий " + name.strip().lower())


if __name__ == "__main__":
    from datetime import datetime
    import bridge

    run_due(datetime.now(bridge.zone()), services.private_json("daily.json"))
