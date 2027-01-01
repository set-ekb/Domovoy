import json, sqlite3, tempfile, unittest
from unittest.mock import patch, Mock
from pathlib import Path
import bridge, services, memory, channels, speakers, desktop, updater


class Features(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        for obj, key, val in (
            (bridge, "STATE", self.root),
            (services, "CONFIG", self.root),
            (bridge, "schedule", lambda *a, **kw: {"answer": None}),
        ):
            p = patch.object(obj, key, val)
            p.start()
            self.addCleanup(p.stop)

    def private(self, name, cfg):
        path = self.root / name
        path.write_text(json.dumps(cfg))
        path.chmod(0o600)
        return path

    def test_memory(self):
        folder = self.root / "domovoy"
        folder.mkdir()
        db = sqlite3.connect(folder / "notes.db")
        db.execute("create table notes(id integer primary key,body text)")
        db.executemany(
            "insert into notes(body) values(?)",
            [("Автомобиль стоит у ворот",), ("Телефон в шкафу",)],
        )
        db.commit()
        db.close()
        cloud = Mock()
        query = "Найди в памяти где " + (
            "машина" if memory.MODEL.exists() else "автомобиль"
        )
        src, result = bridge.ask(query, True, cloud)
        self.assertEqual(src, "На устройстве")
        self.assertIn("у ворот", result)
        self.assertNotIn("Телефон", result)
        self.assertIn("ничего", bridge.ask("Найди в памяти астероид", True, cloud)[1])
        cloud.assert_not_called()

    def test_gemini(self):
        file = self.private(
            "gemini.json", {"model": "gemini-test", "key": "fake-local-secret"}
        )
        with patch.object(
            services,
            "post",
            return_value={"candidates": [{"content": {"parts": [{"text": "ответ"}]}}]},
        ) as api:
            self.assertEqual(
                bridge.ask("Проверка", True, None, provider="Gemini"),
                ("Gemini", "ответ"),
            )
            self.assertNotIn("fake-local-secret", api.call_args.args[0])
            self.assertIn(
                "не отправлен",
                bridge.ask("Другой вопрос", False, None, provider="Gemini")[1],
            )
            file.chmod(0o644)
            with self.assertRaises(ValueError):
                bridge.ask("Другой вопрос", True, None, provider="Gemini")
            api.assert_called_once()

    def test_home(self):
        self.private(
            "home.json",
            {
                "url": "https://example.invalid",
                "token": "dummy",
                "lights": {"зале": ["light.a", "light.b"], "гараже": "lock.gate"},
                "scenes": {"вечер": "scene.movie"},
            },
        )
        with patch.object(services, "post", return_value=[]) as api:
            self.assertIn("принял", bridge.ask("Включи свет в зале", True, None)[1])
            self.assertEqual(
                api.call_args.args[0],
                "https://example.invalid/api/services/light/turn_on",
            )
            self.assertEqual(api.call_args.args[2]["entity_id"], ["light.a", "light.b"])
            bridge.ask("выключи свет в гараже", True, None)
            bridge.ask("выключи свет в спальне", True, None)
            api.assert_called_once()
            bridge.ask("запусти сцену вечер", True, None)
            self.assertTrue(api.call_args.args[0].endswith("scene/turn_on"))

    def test_extensions(self):
        self.private(
            "routines.json",
            {
                "вечер": ["статус системы", "погода"],
                "нельзя": ["статус системы", "выключи компьютер"],
            },
        )
        with patch.object(desktop, "status", return_value="измерено") as stat:
            bridge.ask("Выполни сценарий нельзя", True, None)
            stat.assert_not_called()
            self.assertIn(
                "измерено", bridge.ask("Выполни сценарий вечер", True, None)[1]
            )
            stat.assert_called_once()

    def test_daily(self):
        from datetime import datetime
        import extensions

        with patch.object(extensions, "handle") as run:
            extensions.run_due(datetime(2027, 1, 1, 9, 5), {"09:04": "утро"})
            run.assert_not_called()
            extensions.run_due(datetime(2027, 1, 1, 9, 5), {"09:05": "утро"})
            run.assert_called_once_with("выполни сценарий утро")

    def test_channels(self):
        base = dict(id=1, jsonrpc="2.0", method="tools/call")
        self.assertIn("error", channels.rpc(dict(base, params={"name": "notes"})))
        self.assertIn("result", channels.rpc(dict(base, params={"name": "clock"})))
        self.assertFalse(channels.authorized(dict(chat=dict(id=2, type="private")), 2))
        self.assertTrue(
            channels.authorized(
                {"chat": {"id": 2, "type": "private"}, "from": {"id": 2}}, 2
            )
        )
        self.assertFalse(
            channels.authorized(
                {"chat": {"id": 2, "type": "group"}, "from": {"id": 2}}, 2
            )
        )

    def test_speakers(self):
        with patch.object(speakers, "FILE", self.root / "speakers.json"):
            v = [1.0] + [0.0] * 127
            speakers.store("Первый", v)
            self.assertEqual(speakers.FILE.stat().st_mode & 0o777, 0o600)
            self.assertEqual(speakers.identify(v), "Первый")
            self.assertEqual(speakers.identify(v[::-1]), "")
            speakers.store("Второй", v)
            self.assertEqual(speakers.identify(v), "")
            speakers.store("Первый", None)
            self.assertEqual(speakers.identify(v), "Второй")
            speakers.store("Второй", None)
            self.assertEqual(speakers.load(), {})

    def test_updates(self):
        with patch.object(
            updater, "git", side_effect=[updater.REPO, "main", " M file"]
        ) as git:
            self.assertIn("Пропуск", updater.update(True))
            self.assertEqual(git.call_count, 3)
        with patch.object(
            updater,
            "git",
            side_effect=[
                updater.REPO,
                "main",
                "",
                "old",
                "",
                "new",
                "",
                "old",
                "main",
                "",
                "",
            ],
        ) as git:
            self.assertIn("Обновлены", updater.update(True))
            self.assertEqual(git.call_args.args, ("merge", "--ff-only", "new"))

    def test_web(self):
        with patch.object(desktop, "dispatch") as launch:
            bridge.local("Открой ютуб")
            launch.assert_called_once_with(
                "omarchy", "launch", "browser", "https://www.youtube.com/"
            )
            bridge.local("Открой ютуб и выключи компьютер")
            launch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
