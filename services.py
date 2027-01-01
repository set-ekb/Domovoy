"""Opt-in station services. No background network access or executable plug-ins."""

import base64
import lights
import collections
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess as sp
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile

CONFIG = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "domovoy"


class Conversation:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.guard = threading.Lock()
        self.turns = collections.deque(maxlen=4)
        self.auto_recaps = False
        self.previous_reply = None
        self.expires = 0
        self.generation = 0
        self.topic = None
        self.topic_expires = 0

    def clear(self):
        with self.guard:
            self.turns.clear()
            self.topic = self.previous_reply = None
            self.generation += 1

    def repeat(self, version):
        with self.guard:
            if (
                version == self.generation
                and self.previous_reply
                and self.clock() < self.previous_reply[0]
            ):
                return self.previous_reply[1]
            return "Пока нечего повторить."

    def remember_reply(self, version, text):
        with self.guard:
            if version == self.generation:
                self.previous_reply = (self.clock() + 120, text)

    def take_topic(self, version):
        """Keep a local follow-up only for the very next request, outside cloud history."""
        with self.guard:
            if version != self.generation:
                return None
            topic, self.topic = self.topic, None
            if self.clock() < self.topic_expires:
                return topic

    def set_topic(self, version, topic):
        with self.guard:
            if version == self.generation:
                self.topic = topic
                self.topic_expires = self.clock() + 120

    def snapshot(self):
        with self.guard:
            if self.clock() >= self.expires and self.turns:
                self.turns.clear()
                self.generation += 1
            return self.generation, list(self.turns)

    def remember(self, version, text, answer):
        with self.guard:
            if version == self.generation:
                self.turns.append({"question": text[:700], "answer": answer[:900]})
                self.expires = self.clock() + 300
                return self.auto_recaps


def media(action):
    def bus(*args):
        return sp.check_output(
            ["busctl", "--user", "--no-pager", *args],
            timeout=3,
            text=True,
            stderr=sp.DEVNULL,
        )

    try:
        players = [
            s.split()[0]
            for s in bus("--no-legend", "list").splitlines()
            if s.startswith("org.mpris.MediaPlayer2.")
        ]
        if not players:
            return "Нет открытого медиаплеера с поддержкой MPRIS."
        path = "/org/mpris/MediaPlayer2"
        iface = "org.mpris.MediaPlayer2.Player"
        if len(players) > 1:
            players = [
                p
                for p in players
                if "Playing" in bus("get-property", p, path, iface, "PlaybackStatus")
            ]
        if len(players) != 1:
            return "Открыто несколько плееров. Выберите один для воспроизведения."
        player = players[0]
        if action != "Status":
            bus("call", player, path, iface, action)
        status = bus("get-property", player, path, iface, "PlaybackStatus").strip()
        status = {
            's "Playing"': "Воспроизведение",
            's "Paused"': "Пауза",
            's "Stopped"': "Остановлено",
        }.get(status, "Плеер")
        return status + " · " + player.split(".")[3]
    except (sp.SubprocessError, OSError):
        return "Нет связи с медиаплеером."


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def sensor(alias):
    path = CONFIG / "home.json"
    if not path.is_file():
        return "Home Assistant не подключён. Добавьте домашние датчики в home.json."
    try:
        if path.stat().st_mode & 0o077:
            return "Ограничьте доступ к home.json правами 600."
        cfg = json.loads(path.read_text())
        entity = cfg["sensors"].get(alias)
        if not entity:
            return "Доступные датчики: " + ", ".join(cfg["sensors"])
        url = urllib.parse.urlsplit(cfg["url"])
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or url.path not in ("", "/")
            or url.query
            or url.fragment
        ):
            return "Для датчиков укажите адрес HTTPS без пути."
        if not re.fullmatch(r"(binary_sensor|sensor)\.[a-z0-9_]+", entity):
            return "Допустимы только датчики."
        req = urllib.request.Request(
            cfg["url"].rstrip("/") + "/api/states/" + entity,
            headers={"Authorization": "Bearer " + cfg["token"]},
        )
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
        with op.open(req, timeout=4) as result:
            value = json.loads(result.read(65536))
        if value["entity_id"] != entity or value["state"] in ["unknown", "unavailable"]:
            return "Нет актуального показания."
        return f"{alias} — {value['state']} {value.get('attributes', {}).get('unit_of_measurement', '')}".strip()[
            :240
        ]
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        return "Не удалось прочитать датчик. Проверьте подключение Home Assistant."


def backup(state):
    dest = state / "domovoy-backups"
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        folder = Path(tmp)
        db = state / "domovoy/notes.db"
        if not db.exists():
            raise FileNotFoundError("База заметок не найдена")
        src = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
        out = sqlite3.connect(folder / "notes.db")
        try:
            src.backup(out)
            if out.execute("pragma integrity_check").fetchone() != ("ok",):
                raise ValueError("Ошибка проверки копии")
        finally:
            out.close()
            src.close()
        with zipfile.ZipFile(folder / "copy.zip", "w", zipfile.ZIP_DEFLATED) as z:
            z.write(folder / "notes.db", "domovoy/notes.db")
            for item in [
                "domovoy/panel.ini",
                "domovoy-schedule/agenda.json",
                "domovoy-schedule/timezone.env",
            ]:
                if (state / item).is_file():
                    z.write(state / item, item)
        with zipfile.ZipFile(folder / "copy.zip") as z:
            if z.testzip():
                raise ValueError("Ошибка архива")
        name = time.strftime("domovoy-%Y%m%d-%H%M%S-") + folder.name[-6:] + ".zip"
        (folder / "copy.zip").chmod(0o600)
        (folder / "copy.zip").rename(dest / name)
    return dest / name


MEDIA = {
    "пауза музыки": "Pause",
    "поставь музыку на паузу": "Pause",
    "продолжи музыку": "Play",
    "следующий трек": "Next",
    "предыдущий трек": "Previous",
    "статус плеера": "Status",
}


def handle(s):
    if s in MEDIA:
        return media(MEDIA[s])
    if s == "датчики" or s.startswith("датчик "):
        return sensor(s[7:].strip())
    if s == "команды" or s.startswith("команда "):
        try:
            commands = json.loads((CONFIG / "commands.json").read_text())
            if not isinstance(commands, dict) or not all(
                isinstance(x, str) for x in commands.values()
            ):
                raise ValueError
            if s == "команды":
                return ", ".join(commands) or "Команд нет."
            return commands.get(s[8:].strip(), "Команда не найдена.")[:1500]
        except (OSError, ValueError):
            return "Добавьте собственные команды в commands.json."
    return None


def private_json(name):
    f = CONFIG / name
    if f.is_symlink() or f.stat().st_mode & 0o077 or f.stat().st_size > 65536:
        raise ValueError("Требуется личный файл с правами 600.")
    obj = json.loads(f.read_text())
    if not isinstance(obj, dict):
        raise ValueError("Неверные настройки")
    return obj


def gemini_settings():
    try:
        cfg = private_json("gemini.json")
        if re.fullmatch(r"gemini-[a-zA-Z0-9._-]+", cfg["model"]) and re.fullmatch(
            r"[A-Za-z0-9_-]{12,256}", cfg["key"]
        ):
            return cfg
    except (KeyError, TypeError, ValueError, OSError):
        pass
    return None


def post(url, headers, body, timeout):
    req = urllib.request.Request(
        url,
        headers={**headers, "Content-Type": "application/json"},
        data=json.dumps(body).encode(),
        method="POST",
    )
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
    with op.open(req, timeout=timeout) as res:
        return json.loads(res.read(262144))


def gemini(prompt, image=None):
    cfg = gemini_settings()
    if not cfg:
        raise ValueError("Проверь gemini.json, модель и ключ API.")
    parts = [{"text": prompt}]
    if image:
        parts.append(
            {
                "inlineData": {
                    "mimeType": "image/png",
                    "data": base64.b64encode(image).decode("ascii"),
                }
            }
        )
    try:
        data = post(
            "https://generativelanguage.googleapis.com/v1beta/models/"
            + cfg["model"]
            + ":generateContent",
            {"x-goog-api-key": cfg["key"]},
            {"contents": [{"role": "user", "parts": parts}]},
            25,
        )
        parts = data["candidates"][0]["content"]["parts"]
        return " ".join(
            p["text"] for p in parts if "text" in p and not p.get("thought")
        ).strip()[:3000]
    except (ValueError, TypeError, OSError, KeyError, IndexError, AttributeError):
        raise RuntimeError("Gemini недоступен") from None


def lamp_status(url, headers, ids):
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
    end = time.monotonic() + 5
    states = []
    for entity in ids:
        remaining = end - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        request = urllib.request.Request(url + "/api/states/" + entity, headers=headers)
        with op.open(request, timeout=min(remaining, 3)) as response:
            item = json.loads(response.read(65536))
        if item["entity_id"] != entity or item["state"] not in ("on", "off"):
            return "Нет актуального состояния всех ламп."
        states.append(item)
    if len(states) > 1:
        n = sum(x["state"] == "on" for x in states)
        return f"Включено ламп — {n} из {len(states)}."
    if states[0]["state"] == "off":
        return "Свет выключен."
    level = states[0].get("attributes", {}).get("brightness")
    if type(level) in (float, int) and 0 <= level <= 255:
        return f"Свет включён. Яркость {round(level * 100 / 255)}%."
    return "Свет включён."


def home_action(text, previous=None, remember=None):
    """Allow only named lights and explicitly registered scenes."""
    try:
        request = lights.parse(text, previous)
    except ValueError:
        return "Укажи яркость от нуля до ста процентов."
    if request is None:
        return None
    try:
        cfg = private_json("home.json")
        url = urllib.parse.urlsplit(cfg["url"])
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or url.path not in ("", "/")
            or url.query
            or url.fragment
            or not cfg["token"]
        ):
            raise ValueError
        root = cfg["url"].rstrip("/")
        headers = {"Authorization": "Bearer " + cfg["token"]}
        scene = request.action == "scene"
        domain = "scene" if scene else "light"
        mapping = cfg.get("scenes" if scene else "lights", {})
        if request.action == "list":
            return (
                "Комнаты — "
                + (", ".join(mapping) or "нет")
                + ". Сцены — "
                + (", ".join(cfg.get("scenes", {})) or "нет")
                + "."
            )
        if not request.room and not scene:
            if not mapping:
                return "В home.json нет разрешённых ламп."
            if remember:
                remember(request)
            return "В какой комнате? " + ", ".join(mapping) + "."
        names = [
            key for key in mapping if key.casefold().replace("ё", "е") == request.room
        ]
        if len(names) != 1:
            return "Такой комнаты или сцены нет в списке разрешённых."
        alias = names[0]
        ids = mapping[alias]
        if isinstance(ids, str):
            ids = [ids]
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= 32
            or not all(
                isinstance(x, str) and re.fullmatch(domain + r"\.[a-z0-9_]+", x)
                for x in ids
            )
        ):
            raise ValueError
        if request.action == "status":
            answer = lamp_status(root, headers, ids)
        else:
            action = "turn_off" if request.action == "off" else "turn_on"
            payload = {"entity_id": ids}
            if request.level:
                payload["brightness_pct"] = request.level
            post(root + f"/api/services/{domain}/{action}", headers, payload, 6)
            answer = "Home Assistant принял команду для «" + alias + "»."
        if remember and not scene:
            remember(request)
        return answer
    except FileNotFoundError:
        return "Home Assistant не подключён. Добавь комнаты в home.json."
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "Нет подтверждения от Home Assistant. Проверь home.json и подключение."
