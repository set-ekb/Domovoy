"""Run with temporary state, mocked Home Assistant and a local cloud stub."""

import json, os, tempfile, unittest
from pathlib import Path
from unittest.mock import Mock, patch

import bridge as b
import services as s
import lights, memory, recaps, wake


class Continuity(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name)
        self.seconds = 0
        self.chat = s.Conversation(lambda: self.seconds)
        self.child = Mock(return_value="На балконе. Там много солнца.".encode())
        self.post = Mock(return_value=[])
        for obj, key, value in [
            (s, "CONFIG", self.path),
            (s, "post", self.post),
            (b, "STATE", self.path),
            (b, "schedule", lambda *a, **k: dict(answer=None)),
            (b.characters, "FILE", self.path / "characters.json"),
            (memory, "MODEL", self.path / "missing"),
        ]:
            p = patch.object(obj, key, value)
            p.start()
            self.addCleanup(p.stop)
        self.home = self.path / "home.json"
        self.home.write_text(
            json.dumps(
                dict(
                    url="https://example.invalid",
                    token="dummy",
                    lights={
                        "зале": ["light.a", "light.b"],
                        "кухне": "light.c",
                        "гараже": "switch.power",
                    },
                    scenes={"вечер": "scene.evening"},
                )
            )
        )
        self.home.chmod(0o600)

    def ask(self, text):
        return b.ask(text, True, self.child, self.chat)[1]

    def test_dialogue(self):
        self.assertIn("комнате", self.ask("Включи свет на 35%"))
        self.post.assert_not_called()
        self.ask("В зале")
        self.assertEqual(
            self.post.call_args.args[2],
            {"entity_id": ["light.a", "light.b"], "brightness_pct": 35},
        )
        self.ask("А теперь на двадцать пять процентов")
        self.assertEqual(self.post.call_args.args[2]["brightness_pct"], 25)
        self.ask("А теперь выключи")
        self.assertTrue(self.post.call_args.args[0].endswith("/light/turn_off"))
        self.assertIn("принял", self.ask("Повтори ответ"))
        self.assertEqual(self.post.call_count, 3)
        self.child.assert_not_called()

    def test_lights(self):
        self.ask("Включи свет на кухне на тридцать процентов")
        self.assertEqual(
            self.post.call_args.args[2],
            {"entity_id": ["light.c"], "brightness_pct": 30},
        )
        self.ask("Поставь яркость на кухне на 0%")
        self.assertTrue(self.post.call_args.args[0].endswith("/turn_off"))
        self.assertNotIn("brightness_pct", self.post.call_args.args[2])
        for phrase in (
            "включи свет в гараже",
            "включи свет в ванной",
            "включи свет в зале на 101%",
            "выключи свет в зале на 50%",
        ):
            self.ask(phrase)
        self.assertEqual(self.post.call_count, 2)
        self.assertIn("вечер", self.ask("какие комнаты"))
        self.home.chmod(0o644)
        self.ask("включи свет в зале")
        self.home.unlink()
        self.assertIn("не подключён", self.ask("включи свет"))
        self.assertEqual(self.post.call_count, 2)
        self.child.assert_not_called()

    def test_status(self):
        with patch.object(s.urllib.request, "build_opener") as op:
            stream = op.return_value.open.return_value.__enter__.return_value

            def lamp(suffix, state="on"):
                return json.dumps(
                    dict(
                        entity_id="light." + suffix,
                        state=state,
                        attributes={"brightness": 128},
                    )
                ).encode()

            stream.read.side_effect = [
                lamp("c"),
                lamp("a"),
                lamp("b", "off"),
                lamp("d", "off"),
            ]
            self.assertIn("50%", self.ask("Горит ли свет на кухне?"))
            self.assertIn("1 из 2", self.ask("Включён ли свет в зале?"))
            self.assertIn("Нет актуального", self.ask("Состояние света на кухне"))
            self.assertTrue(
                op.return_value.open.call_args.args[0].full_url.endswith(
                    "/api/states/light.c"
                )
            )
        self.child.assert_not_called()
        self.post.assert_not_called()

    def test_no_stale_room(self):
        self.ask("Включи свет в зале")
        self.seconds = 121
        self.ask("А теперь на 70 процентов")
        self.ask("Включи свет на кухне")
        self.ask("Который час")
        self.ask("А теперь выключи")
        self.assertEqual(self.post.call_count, 2)
        self.assertIsNone(lights.parse("А теперь выключи", None))
        self.ask("Новый разговор")
        self.assertIn("нечего", self.ask("Повтори"))
        self.assertNotIn("зале", self.child.call_args.args[2].decode())

    def test_manual_recaps(self):
        self.ask("Где выращивать помидоры?")
        path = self.path / "domovoy/recaps.db"
        self.assertFalse(path.exists())
        self.assertIn("Сохранил", self.ask("Запомни разговор"))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.chat = s.Conversation()
        self.assertIn("балконе", self.ask("О чём мы говорили?"))
        self.assertNotIn("солнца", self.ask("Вспомни разговор про помидоры"))
        self.assertIn("балконе", self.ask("Вспомни разговор про помидоры"))
        self.child.assert_called_once()
        self.ask("Объясни, что такое ветер")
        self.assertNotIn("помидоры", self.child.call_args.args[2].decode())
        self.assertIn("Стереть", self.ask("Удали конспекты"))
        recaps.clear(self.path)
        self.assertIn("пока нет", self.ask("О чем мы говорили"))

    def test_auto_recaps(self):
        self.chat.auto_recaps = True
        self.ask("Где посадить розы?")
        self.ask("Который час")
        with patch.object(b, "note", return_value="дома"):
            self.ask("Запомни ключи на столе")
        self.child.return_value = b"pass token abc"
        self.ask("Секретный вопрос")
        self.assertIn("розы", self.ask("Покажи конспекты"))
        self.assertNotIn("token", self.ask("Покажи конспекты"))
        self.assertNotIn("ключи", self.ask("Покажи конспекты"))
        path = self.path / "domovoy/recaps.db"
        path.chmod(0o644)
        self.assertIn("недоступна", self.ask("Покажи конспекты"))
        path.chmod(0o600)
        self.assertEqual(
            recaps.save(self.path, [{"question": "Что?", "answer": "пароль"}]), 0
        )
        recaps.save(
            self.path,
            [{"question": f"Пример {i}", "answer": "Ответ."} for i in range(110)],
        )
        rows = recaps.read(self.path, b.zone(), count=150).splitlines()
        self.assertEqual(len(rows), 100)
        self.assertIn("109", rows[0])

    def test_custom_wake(self):
        self.assertEqual(wake.name("  Компьютер "), "компьютер")
        for invalid in ["стоп", "Привет", "свет в зале", "", "x" * 30, "[unk]"]:
            with self.assertRaises(ValueError):
                wake.name(invalid)
        gate = wake.Gate("barge", True, "компьютер")
        self.assertIn("привет компьютер", gate.words)
        self.assertNotIn("домовой", gate.words)
        self.assertIn("стоп", gate.words)
        self.assertIsNone(gate.match({"result": [{"word": "домовой"}]}))

    def test_panel(self):
        with patch.dict(
            os.environ, QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=str(self.path)
        ):
            from PySide6.QtWidgets import QApplication, QMessageBox
            import panel

            app = QApplication.instance() or QApplication([])
            data = dict(
                watch=dict(running=False, paused=False, elapsed_ms=0),
                ring=None,
                items=[],
                now=0,
                answer=None,
            )
            with (
                patch.object(b, "schedule", return_value=data),
                patch.object(b, "note", return_value=""),
            ):
                v = panel.Station()
                v.show()
                try:
                    v.select(4)
                    v.keyword.setText("Компьютер")
                    v.save_keyword.click()
                    self.assertTrue(v.name_check.waitForFinished(40000))
                    app.processEvents()
                    self.assertEqual(v.call_name(), "Компьютер")
                    v.strict.setChecked(True)
                    self.assertEqual(v.call_name(), "Привет, Компьютер")
                    self.assertIsNone(v.listener.proc)
                    v.keyword.setText("стоп")
                    v.set_keyword()
                    self.assertEqual(v.listener.keyword, "компьютер")
                    v.recap_mode.setChecked(True)
                    self.assertTrue(v.conversation.auto_recaps)
                    v.select(2)
                    recaps.save(self.path, [dict(question="Проект", answer="Проба.")])
                    v.show_recaps()
                    self.assertIn("Проба", v.memo.toPlainText())
                    with patch.object(
                        QMessageBox, "question", return_value=QMessageBox.No
                    ):
                        v.erase_recaps()
                    v.show_recaps()
                    self.assertIn("Проба", v.memo.toPlainText())
                    with patch.object(
                        QMessageBox, "question", return_value=QMessageBox.Yes
                    ):
                        v.erase_recaps()
                    self.assertIn("пока нет", v.memo.toPlainText())
                finally:
                    v.close()
                v = panel.Station()
                self.assertEqual(v.call_name(), "Привет, Компьютер")
                self.assertTrue(v.conversation.auto_recaps)
                v.close()


if __name__ == "__main__":
    unittest.main()
