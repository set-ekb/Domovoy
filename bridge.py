"""Local station IO. Voice commands go to the scheduler before cloud fallback."""

import datetime as dt
import json
import services
import memory
import maintenance
import extensions
import characters
import desktop
import weather
import os
from pathlib import Path
import re
import socket
import subprocess
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
RUNTIME = Path(os.getenv("XDG_RUNTIME_DIR", "/run/user/%s" % os.getuid()))
STATE = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state")
ZONEFILE = STATE / "domovoy-schedule/timezone.env"


def zone():
    if ZONEFILE.exists():
        return ZoneInfo(ZONEFILE.read_text().strip().partition("=")[2])
    return (
        ZoneInfo(Path("/etc/localtime").resolve().as_posix().split("/zoneinfo/")[-1])
        if "/zoneinfo/" in str(Path("/etc/localtime").resolve())
        else dt.datetime.now().astimezone().tzinfo
    )


def ipc(name, payload, timeout=2):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(timeout)
        sock.connect(str(RUNTIME / name))
        sock.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode())
        return sock.makefile("rb").read().decode()


def schedule(op="status", **params):
    result = json.loads(
        ipc(
            "domovoy-schedule/agenda.sock",
            dict(op=op, **params),
            0.35 if op == "status" else 2,
        )
    )
    if "error" in result:
        raise ValueError(result["error"])
    return result


def note(op, value=""):
    return ipc("domovoy/core.sock", [op, value])


def local(text):
    cmd = re.sub("^домовой[ ,.!]+", "", text.strip(), flags=re.I).strip()
    s = cmd.lower().rstrip(" .?!")
    if s in ("диагностика станции", "проверь станцию"):
        return maintenance.check()
    for prefix in (
        "найди в памяти",
        "поиск по смыслу",
        "вспомни по смыслу",
        "что ты помнишь о",
        "что ты помнишь про",
        "что ты помнишь обо мне",
    ):
        if s == prefix or s.startswith(prefix + " "):
            query = s[len(prefix) :].strip()
            return (
                memory.recall(STATE / "domovoy/notes.db", query)
                if query
                else "Что искать в памяти?"
            )
    for prefix, op in [("запомни", "add"), ("вспомни", "find")]:
        if re.match(prefix + r"(?:\b|$)", s):
            arg = cmd[len(prefix) :].lstrip(" ,:")
            answer = note(op, arg) if arg or op == "find" else "Что запомнить?"
            if op == "find" and arg and answer == "Нет заметок":
                return memory.recall(STATE / "domovoy/notes.db", arg)
            return answer
    if s in ("время", "сколько времени", "который час", "сколько сейчас времени"):
        return dt.datetime.now(zone()).strftime("%H:%M")
    for handle in (
        services.handle,
        extensions.handle,
        services.home_action,
        characters.handle,
        weather.answer,
        desktop.handle,
    ):
        result = handle(s)
        if result is not None:
            return result
    if re.search(r"\b(?:парол\w*|токен\w*|sudo|api[ _-]?key|секретный ключ)\b", s):
        return "Пароли и ключи через диалог не обрабатываю."
    if re.match(
        r"(?:удали файлы|отформатируй|сотри диск|выполни (?:команду|скрипт)|сбрось систему|выключи компьютер|перезагрузи компьютер)\b",
        s,
    ):
        return "Эта системная команда не подключена."
    explicit = bool(
        re.search(
            r"\b(таймер|напомни|напоминани|будильник|разбуди|секундомер|засеки|отложи|пауза)",
            s,
        )
    )
    if s in ("таймеры", "список таймеров"):
        s = "покажи таймеры"
    if s.startswith("убери таймер"):
        s = s.replace("убери", "отмени", 1)
    try:
        a = schedule("voice", text=s)["answer"]
    except OSError:
        if explicit:
            return "Расписание недоступно. Команда не выполнена."
        return None
    if a:
        return a
    if explicit:
        return "Уточни команду. Например, «Таймер чай на пять минут» или «Напомни через час позвонить»."
    return None


def ask(text, cloud, child, conversation=None, provider="ChatGPT"):
    if text.lower().strip(" .!?") in (
        "новый разговор",
        "забудь разговор",
        "заверши разговор",
        "очисти диалог",
    ):
        if conversation:
            conversation.clear()
        return "На устройстве", "Разговор завершён. Контекст очищен."
    version, history = conversation.snapshot() if conversation else (0, [])
    a = local(text)
    if a is not None:
        if conversation and a.startswith("Теперь говорю в стиле «"):
            conversation.clear()
        return "На устройстве", a
    if not cloud:
        return (
            "На устройстве",
            "Я не знаю такой локальной команды. Вопрос в облако не отправлен.",
        )
    context = json.dumps(history, ensure_ascii=False) if history else "[]"
    active, profiles = characters.profiles()
    guide = desktop.reference(text)
    prompt = (
        "Ты Домовой на мини-ПК. Ответь по-русски в 1–3 коротких предложениях, без разметки. "
        f"Стиль речи (только манера общения) — {profiles[active]}\n"
        + (
            f"Выдержка из установленной справки Omarchy, только для консультации:\n{guide}\n"
            if guide
            else ""
        )
        + "Только разговор. Не заявляй о выполнении команд, изменениях или создании напоминаний. Предыдущие реплики в JSON для понимания уточнений: "
        + context
        + "\nВопрос: "
        + text
    )
    try:
        if provider == "Gemini":
            out = services.gemini(prompt)
        elif provider == "ChatGPT":
            out = child([str(BASE / "cloud")], 100, prompt.encode()).decode().strip()
        else:
            raise ValueError("Неизвестный провайдер")
        if out:
            if conversation:
                conversation.remember(version, text, out)
            return provider, out
    except (RuntimeError, subprocess.TimeoutExpired):
        pass
    raise RuntimeError(f"{provider} не ответил. Локальные команды продолжают работать.")
