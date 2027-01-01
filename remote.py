"""Optional short-lived phone remote for a trusted LAN. No desktop command parser, notes or shell."""

import ipaddress
import json
import re
import secrets
import subprocess as sp
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import phone_access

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

    def __init__(self, expires, scopes=phone_access.SCOPES):
        self.scopes = frozenset(scopes) & phone_access.SCOPES
        self.expires = expires
        self.lock = threading.Lock()
        self.pending = None
        self.code = None
        self.until = 0
        self.approved = None
        self.rejected = set()
        self.remember = False
        self.resumed = False
        self.saved = False

    def end(self):
        with self.lock:
            self.expires = 0
            self.approved = self.pending = self.code = None

    def reconnect(self, client, scopes):
        if not re.fullmatch(r"[0-9a-f]{32}", client):
            return False
        with self.lock:
            self._expire()
            if (
                time.monotonic() >= self.expires
                or self.pending
                or client in self.rejected
                or (self.approved and self.approved != client)
            ):
                return False
            if not self.approved:
                self.scopes = self.scopes & scopes
                self.approved = client
                self.resumed = True
            return True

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
                return (
                    {"ready": True}
                    if secrets.compare_digest(self.approved, client)
                    else None
                )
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

    def decide(self, shown, accept, *, remember=False):
        with self.lock:
            self._expire()
            if not self.pending or shown != (self.pending, self.code):
                return False
            if accept:
                self.remember = remember
                self.approved = self.pending
            else:
                self.rejected.add(self.pending)
            self.pending = self.code = None
            return True

    def allows(self, client):
        with self.lock:
            return bool(
                self.approved
                and client.isascii()
                and time.monotonic() < self.expires
                and secrets.compare_digest(self.approved, client)
            )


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


def serve(
    host,
    info,
    control,
    lifetime=900,
    *,
    playlist=None,
    station=None,
    scopes=phone_access.SCOPES,
    tls=None,
    device=None,
    port=None,
):
    if device is not None and tls is None:
        raise ValueError("Remembering a browser requires HTTPS")
    if port is None:
        port = phone_access.PORT if tls else 0
    scheme = "https" if tls else "http"
    key = secrets.token_urlsafe(24)
    expires = time.monotonic() + lifetime
    page = PAGE.read_bytes()

    class Request(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(2)
            if tls:
                self.request = tls.wrap_socket(self.request, server_side=True)
            super().setup()

        def finish(self):
            try:
                super().finish()
            finally:
                if tls:
                    self.request.close()

        @property
        def rights(self):
            return self.server.pairing.scopes

        def log_message(self, *args):
            pass

        def reply(self, status, body=b"", ctype="application/json", cookie=None):
            self.send_response(status)
            if cookie and tls:
                self.send_header("Set-Cookie", cookie)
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
            if (
                station
                and "chat" in self.rights
                and re.fullmatch(r"/job/[0-9a-f]{20}", self.path)
            ):
                return self.reply(
                    200, json.dumps(station.result(self.path[5:])).encode()
                )
            if self.path == "/info":
                data = dict(info())
                if "agenda" not in self.rights:
                    data.pop("agenda", None)
                if station:
                    data["station"] = station.state(self.rights)
                if playlist and "sound" in self.rights:
                    data["media"] = playlist.status
                self.reply(200, json.dumps(data).encode())
                self.server.last_seen = time.monotonic()
                return
            if self.path == "/queue" and playlist and "sound" in self.rights:
                titles = (
                    playlist.titles
                    if "titles" in self.rights
                    else [f"Запись {n + 1}" for n in range(len(playlist.titles))]
                )
                return self.reply(200, json.dumps(titles).encode())
            self.reply(403)

        def do_POST(self):
            if (
                not self.allowed()
                or self.headers.get("Origin") != scheme + "://" + authority
            ):
                return self.reply(403)
            pairing = self.server.pairing
            client = self.headers.get("X-Phone", "")
            if self.path == "/resume" and device:
                granted = device.verify(self.headers.get("Cookie", ""))
                if granted is None or not pairing.reconnect(client, granted):
                    return self.reply(200, b'{"ready":false}')
                return self.reply(
                    200,
                    json.dumps(
                        {"ready": True, "key": key, "scopes": sorted(self.rights)}
                    ).encode(),
                )
            if not self.valid_link():
                return self.reply(403)
            if self.path == "/pair":
                reply = pairing.request(client)
                if not reply:
                    return self.reply(403)
                cookie = None
                if reply["ready"]:
                    reply["scopes"] = sorted(self.rights)
                    with pairing.lock:
                        if not pairing.approved:
                            return self.reply(403)
                        if device and pairing.remember and not pairing.saved:
                            try:
                                cookie = device.issue(self.rights)
                                pairing.saved = True
                            except OSError:
                                reply["saveFailed"] = True
                return self.reply(200, json.dumps(reply).encode(), cookie=cookie)
            if not self.paired():
                return self.reply(403)
            if station and self.path in ("/control", "/voice"):
                from mobile import MAX_CLIP

                voice = self.path == "/voice"
                if voice and "chat" not in self.rights:
                    return self.reply(403)
                limit = MAX_CLIP if voice else 4096
                kind = "application/octet-stream" if voice else "application/json"
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if (
                        not 0 < size <= limit
                        or self.headers.get_content_type() != kind
                        or self.headers.get("Transfer-Encoding") is not None
                    ):
                        return self.reply(413)
                    self.request.settimeout(4)
                    raw = self.rfile.read(size)
                    if len(raw) != size or not self.allowed() or not self.paired():
                        return self.reply(403)
                    if voice:
                        result = station.start("voice", raw)
                    else:
                        data = json.loads(raw)
                        if not isinstance(data, dict):
                            raise ValueError
                        if phone_access.ACTIONS.get(data.get("op")) not in self.rights:
                            return self.reply(403)
                        result = station.action(data)
                except (
                    OSError,
                    ValueError,
                    KeyError,
                    TypeError,
                    RecursionError,
                    sp.SubprocessError,
                    IndexError,
                ):
                    result = {
                        "error": "Не удалось выполнить действие. Проверь значение и состояние станции."
                    }
                return self.reply(200, json.dumps(result).encode())
            if self.path == "/ping":
                self.server.last_ping = self.server.last_seen = time.monotonic()
                return self.reply(204)
            if "sound" not in self.rights:
                return self.reply(403)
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

    server = PhoneServer((host, port), Request)
    server.pairing = Pairing(expires, scopes)
    server.station = station
    authority = f"{host}:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, args=(0.15,), daemon=True)
    thread.start()
    return server, scheme + "://" + authority + "/#" + key


def close(server):
    server.pairing.end()
    server.shutdown()
    server.server_close()
    if server.station:
        server.station.close()
