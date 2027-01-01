"""Optional short-lived phone remote for a trusted LAN. No desktop command parser, notes or shell."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import re
import secrets
import subprocess as sp
import threading
import time
from pathlib import Path

PAGE = Path(__file__).with_name("remote.html")
ACTIONS = {
    "/prev": "Previous",
    "/pause": "Pause",
    "/play": "Play",
    "/next": "Next",
    "/stop": "Stop",
}


class Playlist:
    """Read Qt fields on the GUI thread only. The web thread reads snapshots."""

    def __init__(self, files, select, share_titles=False):
        # The queue editor is unavailable while the modal phone window is open.
        self.titles = tuple(
            " ".join(path.stem.split())[:120] if share_titles else f"Запись {i}"
            for i, path in enumerate(files, 1)
        )
        self.select = select
        self.status = {"index": -1, "state": "stopped", "position": 0, "duration": 0}

    def refresh(self, queue):
        player = queue.player
        if player is None:
            return
        state = {
            "PlayingState": "playing",
            "PausedState": "paused",
        }.get(player.playbackState().name, "stopped")
        self.status = {
            "index": queue.index,
            "state": state,
            "position": max(0, player.position() // 1000),
            "duration": max(0, player.duration() // 1000),
        }


def address():
    net = json.loads(
        sp.check_output(["ip", "-j", "-4", "addr", "show", "up"], timeout=3)
    )
    for device in net:
        if not device["ifname"].startswith(("wl", "en", "eth")):
            continue
        for info in device["addr_info"]:
            value = ipaddress.ip_address(info["local"])
            if any(
                value in ipaddress.ip_network(n)
                for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
            ):
                return str(value)
    raise OSError("Нет локального адреса")


class Pairing:
    """One approved browser per QR session. Only the local UI can decide."""

    def __init__(self, expires):
        self.expires = expires
        self.lock = threading.Lock()
        self.pending = None
        self.code = None
        self.until = 0
        self.approved = None
        self.rejected = set()

    def _expire(self):
        if self.pending and time.monotonic() >= self.until:
            self.rejected.add(self.pending)
            self.pending = self.code = None

    def request(self, client):
        if not re.fullmatch(r"[0-9a-f]{32}", client):
            return None
        with self.lock:
            self._expire()
            if time.monotonic() >= self.expires or client in self.rejected:
                return None
            if self.approved:
                return {"ready": True} if secrets.compare_digest(self.approved, client) else None
            if not self.pending and len(self.rejected) < 12:
                self.pending = client
                self.until = min(self.expires, time.monotonic() + 90)
                self.code = f"{secrets.randbelow(1000000):06d}"
            if self.pending != client:
                return None
            return {"ready": False, "code": self.code}

    def challenge(self):
        with self.lock:
            self._expire()
            return (self.pending, self.code) if self.pending else None

    def decide(self, shown, accept):
        with self.lock:
            self._expire()
            if not self.pending or shown != (self.pending, self.code):
                return False
            if accept:
                self.approved = self.pending
            else:
                self.rejected.add(self.pending)
            self.pending = self.code = None
            return True

    def allows(self, client):
        with self.lock:
            return bool(self.approved and client.isascii()
                        and time.monotonic() < self.expires
                        and secrets.compare_digest(self.approved, client))


class PhoneServer(HTTPServer):
    last_seen = None
    last_ping = None

    def status(self):
        now = time.monotonic()
        if self.pairing.approved and self.last_seen is None:
            return "Подключение разрешено"
        if self.last_ping is not None and now - self.last_ping < 8:
            return "Сигнал с телефона получен"
        if self.last_seen is None:
            return "Жду подключения телефона"
        if now - self.last_seen < 20:
            return "Телефон на связи"
        return "Открой пульт на телефоне для проверки связи"


def serve(host, info, control, lifetime=900, *, playlist=None, station=None):
    key = secrets.token_urlsafe(24)
    expires = time.monotonic() + lifetime
    page = PAGE.read_bytes()

    class Request(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(2)
            super().setup()

        def log_message(self, *args):
            pass

        def reply(self, status, body=b"", ctype="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
            )
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def allowed(self):
            return self.headers.get("Host") == authority and time.monotonic() < expires

        def valid_link(self):
            raw = self.headers.get("X-Domovoy", "")
            return self.allowed() and raw.isascii() and secrets.compare_digest(key, raw)

        def paired(self):
            return self.server.pairing.allows(self.headers.get("X-Phone", ""))

        def do_GET(self):
            if not self.allowed():
                return self.reply(403)
            if self.path == "/":
                return self.reply(200, page, "text/html")
            if not self.valid_link() or not self.paired():
                return self.reply(403)
            if station and re.fullmatch(r"/job/[0-9a-f]{20}", self.path):
                return self.reply(200, json.dumps(station.result(self.path[5:])).encode())
            if self.path == "/info":
                data = dict(info())
                if station:
                    data["station"] = station.state()
                if playlist:
                    data["media"] = playlist.status
                self.reply(200, json.dumps(data).encode())
                self.server.last_seen = time.monotonic()
                return
            if self.path == "/queue" and playlist:
                return self.reply(200, json.dumps(playlist.titles).encode())
            self.reply(403)

        def do_POST(self):
            if (
                not self.valid_link()
                or self.headers.get("Origin") != "http://" + authority
            ):
                return self.reply(403)
            if self.path == "/pair":
                reply = self.server.pairing.request(self.headers.get("X-Phone", ""))
                if not reply:
                    return self.reply(403)
                return self.reply(200, json.dumps(reply).encode())
            if not self.paired():
                return self.reply(403)
            if station and self.path in ("/control", "/voice"):
                from mobile import MAX_CLIP
                voice = self.path == "/voice"
                limit = MAX_CLIP if voice else 4096
                kind = "application/octet-stream" if voice else "application/json"
                try:
                    size = int(self.headers.get("Content-Length","0"))
                    if (not 0 < size <= limit or self.headers.get_content_type() != kind
                            or self.headers.get("Transfer-Encoding") is not None):
                        return self.reply(413)
                    self.request.settimeout(4)
                    raw = self.rfile.read(size)
                    if len(raw) != size or not self.allowed():
                        return self.reply(403)
                    result = station.start("voice", raw) if voice else station.action(json.loads(raw))
                except (OSError, ValueError, KeyError, TypeError, RecursionError, sp.SubprocessError, IndexError):
                    result = {"error":"Не удалось выполнить действие. Проверь значение и состояние станции."}
                return self.reply(200, json.dumps(result).encode())
            if self.path == "/ping":
                self.server.last_ping = self.server.last_seen = time.monotonic()
                return self.reply(204)
            cmd = ACTIONS.get(self.path)
            if cmd:
                control(cmd)
                return self.reply(204)
            match = re.fullmatch(r"/track/(0|[1-9][0-9]{0,2})", self.path)
            if match and playlist:
                index = int(match[1])
                if index < len(playlist.titles):
                    playlist.select(index)
                    return self.reply(204)
            self.reply(403)

    server = PhoneServer((host, 0), Request)
    server.pairing = Pairing(expires)
    server.station = station
    authority = f"{host}:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, args=(0.15,), daemon=True)
    thread.start()
    return server, "http://" + authority + "/#" + key


def close(server):
    server.shutdown()
    server.server_close()
    if server.station:
        server.station.close()
