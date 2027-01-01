"""Test the actual HTTP(S) handler on loopback with a disposable local identity."""

import datetime as dt
import http.client
import json
import ssl
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import bridge
import desktop
import mobile
import phone_access
import remote


class Access(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.device = phone_access.Device(self.folder)
        self.tls = None
        self.cookie = ""
        self.server = None
        self.addCleanup(self.stop)
        directory = patch.object(phone_access, "directory", return_value=self.folder)
        directory.start()
        self.addCleanup(directory.stop)

    def configure_tls(self):
        cert = self.folder / "server.crt"
        key = self.folder / "server.key"
        subprocess.run(
            [
                "openssl",
                "req",
                "-new",
                "-x509",
                "-nodes",
                "-newkey",
                "ec",
                "-pkeyopt",
                "ec_paramgen_curve:prime256v1",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
                "-keyout",
                str(key),
                "-out",
                str(cert),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        key.chmod(0o600)
        self.tls = phone_access.tls_context()
        self.client = ssl.create_default_context(cafile=str(cert))

    def start(self, scopes):
        self.stop()
        self.play = Mock()
        self.station = mobile.Controls(dt.UTC, "ChatGPT")
        self.server, url = remote.serve(
            "127.0.0.1",
            lambda: {"time": "11:15", "agenda": {"timer": 1}},
            self.play,
            playlist=remote.Playlist([Path("Пример.ogg")], self.play, True),
            station=self.station,
            scopes=scopes,
            port=0,
            tls=self.tls,
            device=self.device if self.tls else None,
        )
        self.url = urlsplit(url)

    def stop(self):
        if self.server:
            remote.close(self.server)
            self.server = None

    def call(self, path, data=None, *, client="a" * 32, key=None, origin=None):
        u = self.url
        conn = (
            http.client.HTTPSConnection(u.netloc, context=self.client, timeout=4)
            if self.tls
            else http.client.HTTPConnection(u.netloc, timeout=4)
        )
        headers = {
            "Origin": origin or u.scheme + "://" + u.netloc,
            "Cookie": self.cookie,
            "X-Phone": client,
            "X-Domovoy": u.fragment if key is None else key,
        }
        if isinstance(data, dict):
            headers["Content-Type"] = "application/json"
            data = json.dumps(data)
        elif data is not None:
            headers["Content-Type"] = "application/octet-stream"
        try:
            conn.request(
                "POST" if data is not None else "GET", path, body=data, headers=headers
            )
            result = conn.getresponse()
            self.issued = result.getheader("Set-Cookie")
            if self.issued:
                self.cookie = self.issued.split(";")[0]
            return result.status, json.loads(result.read() or b"{}")
        finally:
            conn.close()

    def approve(self, remember=False):
        self.assertIn("code", self.call("/pair", b"")[1])
        pairing = self.server.pairing
        self.assertTrue(pairing.decide(pairing.challenge(), True, remember=remember))
        ready = self.call("/pair", b"")[1]
        self.assertTrue(ready["ready"])
        return ready

    def test_summary_only(self):
        self.start(set())
        self.assertEqual(self.approve(True)["scopes"], [])
        self.assertFalse(self.cookie)
        with (
            patch.object(desktop, "run") as sound,
            patch.object(bridge, "schedule") as agenda,
        ):
            status, info = self.call("/info")
            self.assertEqual(status, 200)
            self.assertNotIn("agenda", info)
            self.assertNotIn("media", info)
            self.assertIsNone(info["station"]["provider"])
            sound.assert_not_called()
            agenda.assert_not_called()
        self.assertEqual(self.call("/ping", b"")[0], 204)
        with (
            patch.object(self.station, "action") as action,
            patch.object(self.station, "start") as start,
        ):
            for op in list(phone_access.ACTIONS) + ["other"]:
                self.assertEqual(self.call("/control", {"op": op})[0], 403)
            for url, body in [
                ("/queue", None),
                ("/play", b""),
                ("/track/0", b""),
                ("/voice", b"clip"),
                ("/job/" + "c" * 20, None),
                ("/resume", b""),
            ]:
                self.assertEqual(self.call(url, body)[0], 403)
            action.assert_not_called()
            start.assert_not_called()
            self.play.assert_not_called()

    def test_scoped_player(self):
        self.start({"sound"})
        self.approve()
        self.assertEqual(self.call("/queue")[1], ["Запись 1"])
        self.assertEqual(self.call("/track/0", b"")[0], 204)
        self.play.assert_called_once_with(0)
        self.assertEqual(self.call("/control", {"op": "timer", "value": 10})[0], 403)
        self.assertEqual(self.call("/control", {"op": "chat", "value": "time"})[0], 403)

    def test_https_pair_reconnect_and_revoke(self):
        self.configure_tls()
        self.start({"sound", "chat"})
        oldkey = self.url.fragment
        self.assertFalse(self.call("/resume", b"", key="")[1]["ready"])
        self.approve(True)
        for marker in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(marker, self.issued)
        self.assertNotIn(self.cookie.split("=")[1], self.device.path.read_text())
        self.assertEqual(self.device.path.stat().st_mode & 0o077, 0)
        self.start({"sound", "agenda", "titles"})
        self.assertEqual(self.call("/info", key=oldkey)[0], 403)
        self.assertEqual(
            self.call("/resume", b"", origin="http://" + self.url.netloc)[0], 403
        )
        resume = self.call("/resume", b"", key="")[1]
        self.assertTrue(resume["ready"])
        self.assertEqual(resume["scopes"], ["sound"])
        self.assertEqual(resume["key"], self.url.fragment)
        self.assertNotEqual(oldkey, resume["key"])
        self.assertFalse(self.call("/resume", b"", client="b" * 32)[1]["ready"])
        self.assertEqual(self.call("/queue")[1], ["Запись 1"])
        self.assertEqual(
            self.call("/control", {"op": "alarm", "value": "09:00"})[0], 403
        )
        self.server.pairing.end()
        self.device.revoke()
        self.assertEqual(self.call("/queue")[0], 403)
        self.start({"sound"})
        self.assertFalse(self.call("/resume", b"", key="")[1]["ready"])
        self.assertEqual(self.call("/queue")[0], 403)
        self.cookie = ""
        self.approve()
        self.assertFalse(self.cookie)

    def test_expiry_replacement_and_invalid_config(self):
        self.assertIsNone(phone_access.tls_context())
        with self.assertRaises(ValueError):
            remote.serve("127.0.0.1", dict, Mock(), device=self.device)
        with patch.object(phone_access.time, "time", return_value=500) as clock:
            first = self.device.issue({"chat"}).split(";")[0]
            self.assertEqual(self.device.verify(first), {"chat"})
            second = self.device.issue(set()).split(";")[0]
            self.assertIsNone(self.device.verify(first))
            self.assertEqual(self.device.verify(second), set())
            clock.return_value += phone_access.AGE
            self.assertIsNone(self.device.verify(second))
        (self.folder / "server.crt").write_text("bad")
        with self.assertRaises(OSError):
            phone_access.tls_context()
        key = self.folder / "server.key"
        key.write_text("bad")
        key.chmod(0o644)
        with self.assertRaises(PermissionError):
            phone_access.tls_context()
