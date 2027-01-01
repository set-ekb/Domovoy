"""Local HA setup checks using synthetic responses and an isolated Qt window."""

import io
import json
import os
import ssl
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QElapsedTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

import home_setup as setup
import services

ROOT = "https://home.example.invalid:8123"
ROWS = [
    {
        "entity_id": "sensor.temp",
        "state": "22",
        "attributes": {"friendly_name": "Воздух"},
    },
    {"entity_id": "light.lamp", "state": "on"},
    {"entity_id": "light.table", "state": "off"},
    {"entity_id": "binary_sensor.window"},
    {"entity_id": "lock.entry"},
    {"entity_id": "camera.door"},
    {"entity_id": "scene.night"},
    {"entity_id": "light.lamp/fake"},
    "bad",
]


def response():
    return io.BytesIO(json.dumps(ROWS).encode())


class HomeSetup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "config"
        cfg = patch.object(services, "CONFIG", folder)
        cfg.start()
        self.addCleanup(cfg.stop)
        self.file = folder / setup.FILE
        self.base = setup.connection({}, ROOT + "/", "dummy")
        self.items = {r["entity_id"]: "test" for r in ROWS[:4]}

    def test_only_read(self):
        with (
            patch("urllib.request.build_opener") as factory,
            patch.object(services, "post") as post,
        ):
            op = factory.return_value
            op.open.return_value = response()
            found = setup.discover(self.base)
            self.assertEqual(set(found), set(self.items))
            self.assertEqual(found["sensor.temp"], "Воздух")
            req = op.open.call_args.args[0]
            self.assertEqual(req.get_method(), "GET")
            self.assertEqual(req.full_url, ROOT + "/api/states")
            self.assertEqual(req.get_header("Authorization"), "Bearer dummy")
            self.assertIn(services.NoRedirect, factory.call_args.args)
            self.assertEqual(factory.call_args.args[0].proxies, {})
            post.assert_not_called()

    def test_bad_credentials(self):
        for url in (
            "http://home.invalid",
            "https://x@y",
            "https://x/path",
            "https://x?extra",
            "https://x#extra",
            "https://x:65536",
            "https://x\\y",
            "https://x\nb",
        ):
            with self.assertRaises(ValueError):
                setup.connection({}, url, "dummy")
        for secret in ("", "two words", "bad\r\nheader"):
            with self.assertRaises(ValueError):
                setup.connection({}, ROOT, secret)
        with self.assertRaises(ValueError):
            setup.connection(self.base, "https://second.invalid", "")
        self.assertEqual(setup.connection(self.base, ROOT, "")["token"], "dummy")

    def test_groups_and_preservation(self):
        self.base["scenes"] = {"вечер": "scene.relax"}
        setup.save(self.base, {})
        data = setup.connection(self.base, ROOT, "renewed")
        setup.assign(data, self.items, "light.lamp", "Зале")
        setup.assign(data, self.items, "light.table", "зале")
        setup.assign(data, self.items, "sensor.temp", "Кухня")
        self.assertNotIn("lights", self.base)
        setup.save(data, self.base)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        saved = setup.load()
        self.assertEqual(saved["token"], "renewed")
        self.assertEqual(saved["scenes"], self.base["scenes"])
        self.assertEqual(saved["sensors"], {"кухня": "sensor.temp"})
        with patch.object(services, "post", return_value=[]) as post:
            services.home_action("включи свет в зале")
            self.assertEqual(
                post.call_args.args[2]["entity_id"], ["light.lamp", "light.table"]
            )

    def test_only_explicit_names(self):
        for item in ("sensor.unknown", "light.new", "scene.night", "lock.entry"):
            with self.assertRaises(ValueError):
                setup.assign(self.base, self.items, item, "имя")
        setup.assign(self.base, self.items, "binary_sensor.window", "окно")
        with self.assertRaises(ValueError):
            setup.assign(self.base, self.items, "sensor.temp", "Окно")
        self.assertFalse(self.file.exists())

    def test_conflicts(self):
        setup.save(self.base, {})
        with self.assertRaises(ValueError):
            setup.save(dict(self.base, token="other"), {})
        self.assertEqual(setup.load(), self.base)
        self.file.chmod(0o644)
        with self.assertRaises(ValueError):
            setup.load()
        self.file.unlink()
        self.file.symlink_to("missing")
        with self.assertRaises(ValueError):
            setup.save(self.base, {})
        self.assertTrue(self.file.is_symlink())

    def test_connection_errors(self):
        errors = [
            urllib.error.HTTPError(ROOT, 401, "dummy", None, None),
            urllib.error.URLError(ssl.SSLCertVerificationError("dummy")),
            TimeoutError("dummy"),
            ValueError("dummy"),
        ]
        for exc in errors:
            result = setup.SimpleQueue()
            with patch.object(setup, "discover", side_effect=exc):
                setup.check(self.base, result)
            devices, error = result.get_nowait()
            self.assertEqual(devices, {})
            self.assertTrue(error)
            self.assertNotIn("dummy", error)
            if isinstance(exc, urllib.error.HTTPError):
                self.assertTrue(exc.closed)
        self.assertFalse(self.file.exists())

    def test_bounds(self):
        with (
            patch("urllib.request.build_opener") as factory,
            patch.object(setup, "LIMIT", 10),
        ):
            factory.return_value.open.return_value = response()
            with self.assertRaises(ValueError):
                setup.discover(self.base)

    def test_window(self):
        app = QApplication.instance() or QApplication([])

        def wait(dlg):
            t = QElapsedTimer()
            t.start()
            while dlg.poll.isActive() and t.elapsed() < 3000:
                QTest.qWait(20)
            self.assertFalse(dlg.poll.isActive())

        with (
            patch("urllib.request.build_opener") as factory,
            patch.object(services, "post") as post,
        ):
            factory.return_value.open.side_effect = [response(), response()]
            dlg = setup.Setup(None, {})
            dlg.show()
            app.processEvents()
            try:
                factory.assert_not_called()
                self.assertEqual(dlg.token.echoMode(), QLineEdit.Password)
                dlg.address.setText(ROOT)
                dlg.token.setText("dummy")
                dlg.find.click()
                wait(dlg)
                self.assertEqual(dlg.token.text(), "")
                self.assertFalse(self.file.exists())
                self.assertEqual(dlg.devices_box.count(), 4)
                dlg.devices_box.setCurrentIndex(dlg.devices_box.findData("light.lamp"))
                dlg.alias.setText("зале")
                dlg.add.click()
                self.assertEqual(dlg.rows.count(), 1)
                dlg.save_button.click()
            finally:
                dlg.close()
            saved = setup.load()
            self.assertEqual(saved["lights"], {"зале": ["light.lamp"]})
            dlg = setup.Setup(None, saved)
            try:
                self.assertEqual(dlg.token.text(), "")
                dlg.find.click()
                wait(dlg)
                dlg.rows.setCurrentRow(0)
                dlg.remove.click()
                self.assertEqual(dlg.rows.count(), 0)
                dlg.reject()
            finally:
                dlg.close()
            self.assertEqual(setup.load(), saved)
            post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
