"""Opt-in, one remembered browser for the local HTTPS remote."""

import hashlib
import json
import os
import re
import secrets
import ssl
import tempfile
import time
from http.cookies import CookieError, SimpleCookie
from pathlib import Path

PORT = 8443
AGE = 30 * 86400
COOKIE = "__Host-domovoy"
SCOPES = frozenset({"sound", "chat", "agenda", "titles"})
ACTIONS = {
    **dict.fromkeys(
        ("level", "quieter", "louder", "mute", "unmute", "player"), "sound"
    ),
    **dict.fromkeys(("chat", "forget"), "chat"),
    **dict.fromkeys(
        ("timer", "alarm", "reminder", "pause", "resume", "remove", "dismiss"), "agenda"
    ),
}


def directory():
    return (
        Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
        / "domovoy"
        / "phone"
    )


def tls_context():
    """A partial or broken configuration must never fall back to HTTP."""
    cert, key = directory() / "server.crt", directory() / "server.key"
    if not os.path.lexists(cert) and not os.path.lexists(key):
        return None
    if key.stat().st_mode & 0o077:
        raise PermissionError("Private key must be readable only by its owner")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key, password=lambda: b"")
    return context


class Device:
    def __init__(self, folder=None):
        self.path = (folder or directory()) / "browser.json"

    def read(self):
        try:
            data = json.loads(self.path.read_bytes())
            if (
                not isinstance(data, dict)
                or type(data.get("until")) is not int
                or data["until"] <= time.time()
                or not isinstance(data.get("digest"), str)
                or not re.fullmatch("[a-f0-9]{64}", data["digest"])
                or not isinstance(data.get("scopes"), list)
                or not set(data["scopes"]) <= SCOPES
            ):
                return None
            return data
        except (OSError, ValueError, TypeError, RecursionError):
            return None

    def revoke(self):
        self.path.unlink(missing_ok=True)

    def issue(self, scopes):
        value = secrets.token_urlsafe(32)
        data = {
            "digest": hashlib.sha256(value.encode()).hexdigest(),
            "until": int(time.time()) + AGE,
            "scopes": sorted(scopes & SCOPES),
        }
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as tmp:
            try:
                tmp.write(json.dumps(data).encode())
                tmp.flush()
                os.replace(tmp.name, self.path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        return f"{COOKIE}={value}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age={AGE}"

    def verify(self, header):
        cookie = SimpleCookie()
        try:
            cookie.load(header)
            value = cookie[COOKIE].value
        except (CookieError, KeyError):
            return None
        if not re.fullmatch(r"[-_A-Za-z0-9]{43}", value):
            return None
        data = self.read()
        if not data or not secrets.compare_digest(
            data["digest"], hashlib.sha256(value.encode()).hexdigest()
        ):
            return None
        return frozenset(data["scopes"])
