"""Voice transport, cancellation and quiet hours. No network, personal data or audio."""

import datetime as dt
import io
import json
import os
import subprocess as sp
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import bridge
import services
import spoken
import synth


class Voice(unittest.TestCase):
    def test_boundaries(self):
        for one in (
            "Цена 3.14 рубля.",
            "Остановка на ул. Мира.",
            "Пишет А. Пушкин.",
            "Открой example.org.",
            "Она сказала «Пора. Уже поздно».",
            "Пойдём?!",
        ):
            self.assertEqual(spoken.boundary(one), 0)
            self.assertEqual(spoken.boundary(one + " Потом домой."), len(one))
        self.assertEqual(spoken.boundary("В г. Екатеринбурге"), 0)
        self.assertEqual(spoken.boundary("Да. "), 0)
        self.assertEqual(spoken.boundary("1. Задача"), 0)

    def test_only_final_item(self):
        chunks = []
        a = spoken.Answer(lambda text, final: chunks.append(text))
        for phase, ident in (("commentary", "hidden"), ("final_answer", "real")):
            a.receive(
                "item/started",
                {"item": {"type": "agentMessage", "phase": phase, "id": ident}},
            )
            a.receive(
                "item/agentMessage/delta", {"itemId": "hidden", "delta": "служебное"}
            )
        a.receive("item/agentMessage/delta", {"itemId": "real", "delta": "Один."})
        a.receive("item/agentMessage/delta", {"itemId": "real", "delta": " Два."})
        a.receive(
            "item/completed",
            {
                "item": {
                    "type": "agentMessage",
                    "phase": "final_answer",
                    "id": "real",
                    "text": "Один. Два.",
                }
            },
        )
        a.receive("item/agentMessage/delta", {"itemId": "real", "delta": "лишнее"})
        self.assertEqual(chunks, ["Один.", "Один. Два."])
        self.assertTrue(a.done)

    def test_incremental_speech(self):
        start, more = [], []
        turn = spoken.Turn("ru", threading.Event(), start.append, more.append)
        turn.proc = Mock(stdin=io.BytesIO())
        turn.output("Температура 3.", False)
        self.assertFalse(start)
        turn.output("Температура 3.5 градуса. Скоро", False)
        self.assertEqual(start, ["Температура 3.5 градуса."])
        turn.output("Температура 3.5 градуса. Скоро лето. Уже", False)
        turn.output("Температура 3.5 градуса. Скоро лето. Уже тепло!", True)
        self.assertEqual(len(more), 1)
        self.assertEqual(
            turn.proc.stdin.getvalue().decode().splitlines(),
            ["Температура 3.5 градуса.", "Скоро лето.", "Уже тепло!"],
        )
        turn.cancel.set()
        with self.assertRaises(InterruptedError):
            turn.output(turn.sent + " Лишнее.", True)

    def test_cancel_worker_and_discard_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            flag = Path(tmp) / "started"
            next_word = Path(tmp) / "late"
            proc = sp.Popen(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    "import pathlib,time,sys; pathlib.Path(sys.argv[1]).touch(); time.sleep(1); pathlib.Path(sys.argv[2]).touch()",
                    str(flag),
                    str(next_word),
                ],
                stdin=sp.PIPE,
                stdout=sp.PIPE,
                start_new_session=True,
            )
            self.addCleanup(spoken.terminate, proc)
            cancel = threading.Event()
            turn = spoken.Turn("ru", cancel, Mock(), Mock())
            turn.proc = proc
            for _ in range(100):
                if flag.exists():
                    break
                time.sleep(0.015)
            self.assertTrue(flag.exists())
            timer = threading.Timer(0.05, cancel.set)
            timer.start()
            try:
                with self.assertRaises(InterruptedError):
                    next(spoken.events(proc, cancel))
                with self.assertRaises(InterruptedError):
                    turn.wait()
            finally:
                timer.cancel()
                turn.close()
            self.assertIsNotNone(proc.poll())
            self.assertFalse(next_word.exists())
            self.assertIsNone(turn.proc)

    def test_filtered_stream_and_effort(self):
        def messages():
            yield {"id": 1, "result": {}}
            yield {"id": 2, "result": {"thread": {"id": "A"}, "model": "model"}}
            yield {
                "id": 3,
                "result": {
                    "data": [{"model": "model", "defaultReasoningEffort": "medium"}]
                },
            }
            yield {"id": 4, "result": {"turn": {"id": "Q"}}}
            pr = {"threadId": "A", "turnId": "Q"}
            item = {"id": "msg", "type": "agentMessage", "phase": "final_answer"}
            yield {"method": "item/started", "params": {**pr, "item": item}}
            for tid in ("other", "Q"):
                yield {
                    "method": "item/agentMessage/delta",
                    "params": {**pr, "turnId": tid, "itemId": "msg", "delta": "Текст."},
                }
            yield {
                "method": "item/completed",
                "params": {**pr, "item": {**item, "text": "Текст."}},
            }
            yield {
                "method": "turn/completed",
                "params": {**pr, "turn": {"id": "Q", "status": "completed"}},
            }

        with (
            patch.object(spoken.sp, "Popen"),
            patch.object(spoken, "send") as send,
            patch.object(spoken, "events", return_value=messages()),
        ):
            output = Mock()
            self.assertEqual(
                spoken.chatgpt("вопрос", threading.Event(), output), "Текст."
            )
            output.assert_called_once_with("Текст.", False)
            self.assertTrue(send.call_args_list[2].args[2]["isolatedDynamicTools"])
            self.assertEqual(send.call_args.args[2]["effort"], "medium")
        with (
            patch.object(spoken.sp, "Popen"),
            patch.object(spoken, "send"),
            patch.object(spoken, "events", return_value=list(messages())[:4]),
            self.assertRaises(RuntimeError),
        ):
            spoken.chatgpt("вопрос", threading.Event(), Mock())

    def test_gemini_events(self):
        fixture = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"text": "внутреннее", "thought": True},
                            {"text": "Ответ"},
                        ]
                    },
                    "finishReason": "STOP",
                }
            ]
        }
        reply = b"data: " + json.dumps(fixture).encode() + b"\n\n"
        with (
            patch.object(
                services,
                "gemini_settings",
                return_value={"key": "test", "model": "gemini-test"},
            ),
            patch.object(services.urllib.request, "build_opener") as opener,
            patch("sys.stdout", new_callable=io.StringIO) as output,
        ):
            opener.return_value.open.return_value = io.BytesIO(reply)
            spoken.gemini_request("Вопрос")
            self.assertEqual(
                json.loads(output.getvalue()), {"delta": "Ответ", "done": True}
            )
            self.assertIn(
                "streamGenerateContent",
                opener.return_value.open.call_args.args[0].full_url,
            )

    def test_local_and_cancelled_turns(self):
        chat = services.Conversation()
        generate = Mock(side_effect=InterruptedError)
        child = Mock(return_value=b"ok")
        with patch.object(bridge, "local", return_value="Локально"):
            self.assertEqual(
                bridge.ask("Тест", True, child, chat, stream=generate)[1], "Локально"
            )
            generate.assert_not_called()
        with (
            patch.object(bridge, "local", return_value=None),
            patch.object(
                bridge.characters,
                "profiles",
                return_value=("style", {"style": "brief"}),
            ),
            patch.object(bridge.desktop, "reference", return_value=""),
        ):
            with self.assertRaises(InterruptedError):
                bridge.ask("Тест", True, child, chat, stream=generate)
            child.assert_not_called()
            self.assertEqual(chat.snapshot()[1], [])
            self.assertEqual(
                bridge.ask("Тест", True, child, chat, stream=lambda *_: None)[1], "ok"
            )
            child.assert_called_once()

    def test_single_synth_stream(self):
        with (
            patch.object(
                synth,
                "piper_stream",
                side_effect=lambda lines: ((22050, s.encode()) for s in lines),
            ) as engine,
            patch.object(synth, "play") as play,
            patch("sys.stdin", io.StringIO("Первая.\nВторая.\n")),
        ):
            synth.run(["--stream", "piper", "0.225"])
            engine.assert_called_once()
            self.assertEqual(
                [call.args[1].decode() for call in play.call_args_list],
                ["Первая.", "Вторая."],
            )
            self.assertTrue(all(c.args[2] == 0.225 for c in play.call_args_list))


class QuietHours(unittest.TestCase):
    def test_cross_midnight_and_same_day(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=tmp),
        ):
            from PySide6.QtCore import QTime
            from PySide6.QtWidgets import QApplication

            import panel

            app = QApplication.instance() or QApplication([])
            data = {
                "watch": {"running": False, "paused": False, "elapsed_ms": 0},
                "items": [],
                "ring": None,
                "now": 0,
                "answer": None,
            }
            with (
                patch.object(panel.b, "STATE", Path(tmp)),
                patch.object(panel.b, "schedule", return_value=data),
                patch.object(panel.weather, "read", return_value=None),
                patch.object(panel.listening.Listener, "request"),
            ):
                v = panel.Station()
                v.show()
                v.timer.stop()
                app.processEvents()
                try:
                    self.assertFalse(v.night.isChecked())
                    v.night.setChecked(True)
                    for h, m, active in [
                        (22, 59, False),
                        (23, 0, True),
                        (0, 0, True),
                        (6, 59, True),
                        (7, 0, False),
                    ]:
                        v.update_night(dt.datetime(2027, 1, 1, h, m))
                        self.assertEqual(v.night_cover.isVisible(), active)
                        self.assertEqual(v.voice_volume, 0.225 if active else 0.45)
                    v.night_start.setTime(QTime(6, 0))
                    v.night_level.setValue(40)
                    v.update_night(dt.datetime(2027, 1, 1, 6, 30))
                    self.assertAlmostEqual(v.voice_volume, 0.18)
                    v.night_end.setTime(QTime(6, 0))
                    v.update_night(dt.datetime(2027, 1, 1, 6, 0))
                    self.assertEqual(v.voice_volume, 0.45)
                    self.assertFalse(v.night_cover.isVisible())
                finally:
                    v.close()
