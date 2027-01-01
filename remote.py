"""Optional short-lived phone remote for a trusted LAN. No text input, notes or shell."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import secrets
import subprocess as sp
import threading
import time
from pathlib import Path

PAGE = Path(__file__).with_name("remote.html")
ACTIONS = {"prev": "Previous", "pause": "Pause", "play": "Play", "next": "Next"}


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


def serve(host, info, control, lifetime=900):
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
            if self.path == "/info" and self.authenticated():
                return self.reply(200, json.dumps(info()).encode())
            self.reply(403)

        def do_POST(self):
            cmd = ACTIONS.get(self.path[1:])
            if (
                not self.authenticated()
                or self.headers.get("Origin") != "http://" + authority
                or not cmd
            ):
                return self.reply(403)
            control(cmd)
            self.reply(204)

    server = HTTPServer((host, 0), Request)
    authority = f"{host}:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, args=(0.15,), daemon=True)
    thread.start()
    return server, "http://" + authority + "/#" + key


def close(server):
    server.shutdown()
    server.server_close()
