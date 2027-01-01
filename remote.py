"""Optional short-lived phone remote for a trusted LAN. No text input, notes or shell."""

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


class PhoneServer(HTTPServer):
    last_seen = None
    last_ping = None

    def status(self):
        now = time.monotonic()
        if self.last_ping is not None and now - self.last_ping < 8:
            return "Сигнал с телефона получен"
        if self.last_seen is None:
            return "Жду подключения телефона"
        if now - self.last_seen < 20:
            return "Телефон на связи"
        return "Открой пульт на телефоне для проверки связи"


def serve(host, info, control, lifetime=900, *, playlist=None):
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

        def authenticated(self):
            raw = self.headers.get("X-Domovoy", "")
            return self.allowed() and raw.isascii() and secrets.compare_digest(key, raw)

        def do_GET(self):
            if not self.allowed():
                return self.reply(403)
            if self.path == "/":
                return self.reply(200, page, "text/html")
            if not self.authenticated():
                return self.reply(403)
            if self.path == "/info":
                data = dict(info())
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
                not self.authenticated()
                or self.headers.get("Origin") != "http://" + authority
            ):
                return self.reply(403)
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
    authority = f"{host}:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, args=(0.15,), daemon=True)
    thread.start()
    return server, "http://" + authority + "/#" + key


def close(server):
    server.shutdown()
    server.server_close()
