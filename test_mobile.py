"""Phone controls. Tests use loopback, a temporary scheduler and synthetic data."""

import http.client
import json
import subprocess
import threading
import time
import unittest
from datetime import UTC
from unittest.mock import patch
from urllib.parse import urlsplit

import bridge
import desktop
import mobile
import remote
import services
import test_restore_schedule


class PhoneControls(unittest.TestCase):
    def setUp(self):
        self.phone = mobile.Controls(UTC)
        self.addCleanup(self.phone.close)

    def test_sound(self):
        with (
            patch.object(desktop, "volume", return_value="ok") as volume,
            patch.object(services, "media", return_value="ok") as media,
        ):
            for op, arg in (
                ("level", "громкость 65"),
                ("mute", "выключи звук"),
                ("unmute", "включи звук"),
                ("louder", "громче"),
                ("quieter", "тише"),
            ):
                self.phone.action({"op": op, "value": 65})
                volume.assert_called_with(arg)
            self.phone.action({"op": "player", "value": "Pause"})
            media.assert_called_once_with("Pause")
            for op, bad in [
                ("level", 101),
                ("level", True),
                ("level", -1),
                ("player", "OpenUri"),
                ("shell", "id"),
                ("chat", " "),
                ("timer", 0),
                ("alarm", "24:00"),
                ("reminder", 1),
            ]:
                self.phone.last = 0
                with self.assertRaises(ValueError):
                    self.phone.action({"op": op, "value": bad})
            self.assertEqual(volume.call_count, 5)
            self.assertEqual(media.call_count, 1)

    def test_events(self):
        scheduler = test_restore_schedule.RestoreSchedule()
        self.addCleanup(scheduler.doCleanups)
        scheduler.setUp()
        scheduler.start()
        bridge.schedule("voice", text="напомни через час полить цветы")
        other = bridge.schedule()["items"][0]
        with patch.object(desktop, "run", return_value="Volume: 0.40 [MUTED]"):
            for op, value in (("timer", 5), ("alarm", "08:15"), ("reminder", 35)):
                self.phone.last = 0
                result = self.phone.action(
                    {"op": op, "value": value, "label": "Проверка"}
                )
                self.assertIn("установлено", result["text"])
            state = self.phone.state()
            self.assertEqual((state["level"], state["muted"]), (40, True))
            self.assertCountEqual(
                [e["kind"] for e in state["events"]], ["alarm", "timer", "reminder"]
            )
            self.assertNotIn("полить", str(state))
            self.assertNotIn(other["id"], str(state))
            self.assertNotIn("Проверка", str(state))
            with self.assertRaises(ValueError):
                self.phone.action({"op": "remove", "value": other["id"]})
            timer = next(e for e in state["events"] if e["kind"] == "timer")
            for op, paused in [("pause", True), ("resume", False)]:
                self.phone.action({"op": op, "value": timer["id"]})
                updated = next(
                    e for e in self.phone.state()["events"] if e["kind"] == "timer"
                )
                self.assertEqual(updated["paused"], paused)
            self.phone.action({"op": "remove", "value": timer["id"]})
            self.assertEqual(len(self.phone.state()["events"]), 2)
            self.phone.close()
            self.assertEqual(len(bridge.schedule()["items"]), 3)

    def test_questions(self):
        conversation = self.phone.conversation
        with (
            patch.object(bridge, "local", side_effect=AssertionError),
            patch.object(
                mobile.sp,
                "run",
                return_value=subprocess.CompletedProcess([], 0, stdout=b"ok"),
            ) as cli,
        ):
            self.assertRegex(
                mobile.answer("Который час?", None, conversation, UTC), r"^\d\d:\d\d$"
            )
            self.assertIn("выключено", mobile.answer("тест", None, conversation, UTC))
            self.assertEqual(
                mobile.answer("Покажи экран", "ChatGPT", conversation, UTC), "ok"
            )
            self.assertEqual(
                cli.call_args.args[0], [str(mobile.BASE / "cloud"), "--phone"]
            )
            self.assertEqual(len(conversation.snapshot()[1]), 1)
            self.phone.action({"op": "forget"})
            self.assertEqual(conversation.snapshot()[1], [])

    def test_single_voice_job(self):
        started, finish = threading.Event(), threading.Event()

        def recognize(_):
            started.set()
            finish.wait(3)
            return "который час"

        with (
            patch.object(mobile, "recognize", side_effect=recognize),
            patch.object(mobile, "answer") as cloud,
        ):
            try:
                job = self.phone.start("voice", b"test")["job"]
                self.assertTrue(started.wait(1))
                self.assertTrue(self.phone.result(job)["waiting"])
                self.assertIn(
                    "error", self.phone.action({"op": "chat", "value": "тест"})
                )
                finish.set()
                for _ in range(100):
                    if not self.phone.result(job).get("waiting"):
                        break
                    time.sleep(0.01)
                self.assertEqual(self.phone.result(job), {"text": "который час"})
                cloud.assert_not_called()
            finally:
                finish.set()

    def test_clip_bounds(self):
        with patch.object(mobile.sp, "run") as process:
            for data in (b"", bytes(mobile.MAX_CLIP + 1)):
                with self.assertRaises(ValueError):
                    mobile.recognize(data)
            process.assert_not_called()
            process.side_effect = [
                subprocess.CompletedProcess([], 0, stdout=bytes(16000)),
                subprocess.CompletedProcess([], 0, stdout=b"ok"),
            ]
            self.assertEqual(mobile.recognize(b"clip"), "ok")
            decode, stt = process.call_args_list
            args = decode.args[0]
            self.assertEqual(args[args.index("-protocol_whitelist") + 1], "fd,pipe")
            self.assertEqual(args[args.index("-i") + 1], "fd:")
            self.assertEqual(args[args.index("-t") + 1], "15")
            self.assertTrue(decode.kwargs["stdin"].closed)
            self.assertEqual(stt.kwargs["input"], bytes(16000))

    def test_http(self):
        server, url = remote.serve(
            "127.0.0.1", dict, lambda _: None, station=self.phone
        )
        self.addCleanup(remote.close, server)
        u = urlsplit(url)

        def call(path, body=None, ctype="application/json", **extra):
            conn = http.client.HTTPConnection(u.netloc, timeout=3)
            headers = {
                "X-Domovoy": u.fragment,
                "Origin": "http://" + u.netloc,
                "X-Phone": "c" * 32,
                "Content-Type": ctype,
            }
            try:
                conn.request(
                    "GET" if body is None else "POST",
                    path,
                    body=body,
                    headers=headers | extra,
                )
                resp = conn.getresponse()
                return resp.status, json.loads(resp.read() or "{}")
            finally:
                conn.close()

        def poll(job):
            for _ in range(100):
                status, result = call("/job/" + job)
                self.assertEqual(status, 200)
                if not result.get("waiting"):
                    return result
                time.sleep(0.015)
            self.fail("Job timed out")

        chat = json.dumps({"op": "chat", "value": "время"})
        self.assertEqual(call("/control", chat)[0], 403)
        self.assertEqual(call("/pair", b"")[0], 200)
        self.assertTrue(server.pairing.decide(server.pairing.challenge(), True))
        self.assertEqual(call("/control", chat, Origin="null")[0], 403)
        self.assertEqual(call("/control", chat, **{"X-Phone": "b" * 32})[0], 403)
        self.assertEqual(call("/control", b"A" * 4097)[0], 413)
        self.assertIn("error", call("/control", b"[]")[1])
        self.assertEqual(call("/voice", b"x")[0], 413)
        result = call("/control", chat)[1]
        self.assertRegex(poll(result["job"])["text"], r"^\d\d:\d\d$")
        with patch.object(mobile, "recognize", return_value="привет") as stt:
            job = call("/voice", b"abc", "application/octet-stream")[1]["job"]
            self.assertEqual(poll(job), {"text": "привет"})
            stt.assert_called_once_with(b"abc")
            self.assertEqual(call("/job/" + job, **{"X-Domovoy": "bad"})[0], 403)
        self.phone.close()
        self.assertIn("error", self.phone.result(job))
