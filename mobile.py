"""Small, explicit set of controls for one paired browser. No desktop command parser."""

import datetime as dt
import json
import os
import re
import secrets
import subprocess as sp
import sys
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
MAX_CLIP = 2 * 1024 * 1024


def recognize(clip):
    """Decode a short clip locally, without accepting external media references."""
    if not 1 <= len(clip) <= MAX_CLIP:
        raise ValueError
    # Some phone recorders put the MP4 index after the audio. Allow seeking
    # within this upload, without granting the decoder access to file paths.
    with os.fdopen(os.memfd_create("domovoy-clip"), "w+b") as stream:
        stream.write(clip)
        stream.seek(0)
        pcm = sp.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-threads",
                "1",
                "-protocol_whitelist",
                "fd,pipe",
                "-format_whitelist",
                "mov,matroska,webm,wav,ogg,mp3,aac,amr,flac",
                "-fd",
                "0",
                "-i",
                "fd:",
                "-t",
                "15",
                "-vn",
                "-sn",
                "-dn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "s16le",
                "pipe:1",
            ],
            stdin=stream,
            stdout=sp.PIPE,
            stderr=sp.DEVNULL,
            check=True,
            timeout=12,
        ).stdout
    if not 3200 <= len(pcm) <= 480000:
        raise ValueError
    return (
        sp.run(
            [str(BASE / ".venv/bin/python"), "-B", str(BASE / "mobile.py"), "--pcm"],
            input=pcm,
            stdout=sp.PIPE,
            stderr=sp.DEVNULL,
            check=True,
            timeout=35,
            env=dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1"),
        )
        .stdout.decode()
        .strip()[:600]
    )


def transcribe():
    import vosk

    vosk.SetLogLevel(-1)
    model = vosk.Model(str(BASE / "vosk-model-small-ru-0.22"))
    rec = vosk.KaldiRecognizer(model, 16000)
    raw = sys.stdin.buffer.read(480000)
    parts = []
    for i in range(0, len(raw), 8000):
        if rec.AcceptWaveform(raw[i : i + 8000]):
            parts.append(json.loads(rec.Result())["text"])
    parts.append(json.loads(rec.FinalResult())["text"])
    print(" ".join(parts).strip())


def answer(question, provider, conversation, zone):
    """Never pass untrusted questions into bridge.local or the user's desktop history."""
    import services
    import weather

    text = " ".join(question.lower().strip(" .!?").split())
    if text in ("который час", "сколько времени", "время"):
        return dt.datetime.now(zone).strftime("%H:%M")
    if text in ("погода", "погода завтра", "погода вечером", "какая погода"):
        return weather.answer(text)
    if not provider:
        return "Облако на станции выключено. Доступны время и погода."
    version, history = conversation.snapshot()
    prompt = (
        "Ты Домовой. Отвечай на русском кратко без разметки. Это отдельный чат с телефона. "
        "У тебя нет доступа к компьютеру, домашним данным и устройствам. Не обещай выполнить "
        "действия. Управление звуком и расписанием доступно пользователю кнопками пульта.\n"
        + json.dumps({"history": history, "question": question}, ensure_ascii=False)
    )
    if provider == "Gemini":
        reply = services.gemini(prompt)
    elif provider == "ChatGPT":
        reply = (
            sp.run(
                [str(BASE / "cloud"), "--phone"],
                input=prompt.encode(),
                stdout=sp.PIPE,
                stderr=sp.DEVNULL,
                timeout=100,
                check=True,
            )
            .stdout.decode()
            .strip()
        )
    else:
        raise ValueError
    if not reply:
        raise ValueError
    reply = reply[:3000]
    conversation.remember(version, question, reply)
    return reply


class Controls:
    def __init__(self, zone, provider=None):
        import services

        self.zone = zone
        self.provider = provider if provider in ("ChatGPT", "Gemini") else None
        self.conversation = services.Conversation()
        self.jobs = {}
        self.lock = threading.Lock()
        self.closed = False
        self.owned = set()
        self.last = 0.0

    def close(self):
        with self.lock:
            self.closed = True
            self.jobs.clear()
            self.conversation.clear()

    def start(self, kind, data):
        if kind == "chat":
            if not isinstance(data, str) or not 1 <= len(data.strip()) <= 600:
                raise ValueError
        elif (
            kind != "voice"
            or not isinstance(data, bytes)
            or not 0 < len(data) <= MAX_CLIP
        ):
            raise ValueError
        with self.lock:
            if self.closed or any(v is None for v in self.jobs.values()):
                return {"error": "Предыдущий запрос ещё обрабатывается."}
            job = secrets.token_hex(10)
            self.jobs = {job: None}

        def work():
            try:
                if kind == "voice":
                    result = recognize(data)
                    if not result:
                        raise ValueError
                else:
                    result = answer(
                        data.strip(), self.provider, self.conversation, self.zone
                    )
                payload = {"text": result}
            except (
                OSError,
                sp.SubprocessError,
                ValueError,
                KeyError,
                TypeError,
                IndexError,
                RuntimeError,
            ):
                payload = {
                    "error": "Не расслышал. Попробуй короткую запись или диктовку клавиатуры."
                    if kind == "voice"
                    else "Не удалось получить ответ. Проверь подключение станции."
                }
            with self.lock:
                if not self.closed and job in self.jobs:
                    self.jobs[job] = payload

        threading.Thread(target=work, daemon=True).start()
        return {"job": job}

    def result(self, job):
        with self.lock:
            if job not in self.jobs:
                return {"error": "Запрос уже завершён."}
            return self.jobs[job] or {"waiting": True}

    def state(self, scopes=("sound", "agenda", "chat")):
        import bridge
        import desktop

        result = {
            "provider": self.provider if "chat" in scopes else None,
            "level": None,
            "events": [],
            "ring": False,
        }
        if "sound" in scopes:
            try:
                raw = desktop.run("wpctl", "get-volume", desktop.SINK)
                result.update(
                    level=round(100 * float(raw.split()[1].replace(",", "."))),
                    muted="MUTED" in raw,
                )
            except (ValueError, IndexError, OSError, sp.SubprocessError):
                pass
        if "agenda" not in scopes:
            return result
        try:
            agenda = bridge.schedule()
            result["ring"] = (agenda.get("ring") or {}).get("id") in self.owned
            for item in agenda["items"]:
                if item["id"] not in self.owned:
                    continue
                paused = item.get("paused_s")
                if (
                    paused is None
                    and not item.get("enabled")
                    and not item.get("snooze_at")
                ):
                    continue
                at = item.get("snooze_at") or item["fire_at"]
                result["events"].append(
                    {
                        "id": item["id"],
                        "kind": item["kind"],
                        "at": dt.datetime.fromtimestamp(at, self.zone).strftime(
                            "%H:%M"
                        ),
                        "left": paused
                        if paused is not None
                        else max(0, at - agenda["now"]),
                        "paused": paused is not None,
                    }
                )
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            result["events"] = None
        return result

    def create(self, kind, value, label):
        import bridge

        if kind == "alarm":
            if not isinstance(value, str) or not re.fullmatch(
                r"(?:[01]\d|2[0-3]):[0-5]\d", value
            ):
                raise ValueError
            today = dt.datetime.now(self.zone)
            target = today.replace(
                hour=int(value[:2]), minute=int(value[3:]), second=0, microsecond=0
            )
            if target <= today:
                target += dt.timedelta(days=1)
            at = int(target.timestamp())
        else:
            if type(value) is not int or not 1 <= value <= 1440:
                raise ValueError
            at = int(time.time()) + value * 60
        if kind == "reminder":
            if (
                not isinstance(label, str)
                or not 1 <= len(label.strip()) <= 120
                or not label.isprintable()
            ):
                raise ValueError
        else:
            label = ""
        eid = secrets.token_hex(4)
        item = {
            "id": eid,
            "enabled": True,
            "kind": kind,
            "label": label.strip(),
            "fire_at": at,
            "duration_s": value * 60 if kind == "timer" else 0,
        }
        result = bridge.schedule("restore_missing", items=[item])
        if result.get("count") != 1:
            return None
        self.owned.add(eid)
        return "На станции установлено на " + dt.datetime.fromtimestamp(
            at, self.zone
        ).strftime("%d.%m в %H:%M")

    def action(self, data):
        import bridge
        import desktop
        import services

        if not isinstance(data, dict) or self.closed:
            raise ValueError
        op = data.get("op")
        value = data.get("value")
        if not isinstance(op, str):
            raise TypeError
        if op == "chat":
            return self.start("chat", value)
        if op == "forget":
            self.conversation.clear()
            return {"text": "Диалог очищен."}
        if op == "level" and type(value) is int and 0 <= value <= 100:
            return {"text": desktop.volume(f"громкость {value}")}
        volume = {
            "louder": "громче",
            "quieter": "тише",
            "mute": "выключи звук",
            "unmute": "включи звук",
        }
        if op in volume:
            return {"text": desktop.volume(volume[op])}
        if op == "player" and value in ("Previous", "Play", "Pause", "Next", "Stop"):
            return {"text": services.media(value)}
        if op in ("timer", "alarm", "reminder"):
            if time.monotonic() - self.last < 1:
                return {"error": "Подожди секунду перед следующим событием."}
            self.last = time.monotonic()
            if len(self.owned) >= 24:
                return {"error": "Лимит этого сеанса — 24 события."}
            created = self.create(op, value, data.get("label"))
            if not created:
                return {"error": "Событие не добавлено. Проверь повторы."}
            return {"text": created}
        if (
            op in ("pause", "resume", "remove")
            and isinstance(value, str)
            and value in self.owned
        ):
            current = next(
                (e for e in bridge.schedule()["items"] if e["id"] == value), None
            )
            if current and (op == "remove" or current["kind"] == "timer"):
                bridge.schedule(op, id=value)
                if op == "remove":
                    self.owned.discard(value)
                return {"text": "Расписание обновлено."}
        if op == "dismiss":
            ring = bridge.schedule().get("ring") or {}
            if ring.get("id") in self.owned:
                bridge.schedule("dismiss")
                return {"text": "Сигнал остановлен."}
        raise ValueError


if __name__ == "__main__" and sys.argv[1:] == ["--pcm"]:
    transcribe()
