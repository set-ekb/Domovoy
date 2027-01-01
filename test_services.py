import io, json, sqlite3, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
import services as s
import bridge as b


class Tests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        config = patch.object(s, "CONFIG", self.dir)
        config.start()
        self.addCleanup(config.stop)
        schedule = patch.object(b, "schedule", return_value={"answer": None})
        schedule.start()
        self.addCleanup(schedule.stop)

    def test_context(self):
        clock = [0]
        c = s.Conversation(lambda: clock[0])
        prompts = []

        def cloud(args, timeout, data):
            prompts.append(data.decode())
            return b"cloud answer"

        b.ask("Первый вопрос", True, cloud, c)
        with patch.object(b, "note", return_value="приватно"):
            b.ask("Домовой, запомни секрет", True, cloud, c)
            b.ask("Вспомни секрет", True, cloud, c)
        b.ask("А завтра?", True, cloud, c)
        self.assertEqual(len(prompts), 2)
        self.assertIn("Первый вопрос", prompts[-1])
        self.assertNotIn("секрет", prompts[-1])
        self.assertNotIn("приватно", prompts[-1])
        for x in range(8):
            b.ask("номер " + str(x), True, cloud, c)
        self.assertEqual(len(c.snapshot()[1]), 4)
        clock[0] = 301
        self.assertEqual(c.snapshot()[1], [])
        b.ask("вопрос", True, cloud, c)
        b.ask("Новый разговор", True, cloud, c)
        self.assertEqual(c.snapshot()[1], [])

    def test_home(self):
        cfg = self.dir / "home.json"
        cfg.write_text(
            json.dumps(
                dict(
                    url="https://example.invalid",
                    token="dummy",
                    sensors={"кухня": "sensor.kitchen"},
                )
            )
        )
        cfg.chmod(0o600)
        with patch("urllib.request.build_opener") as op:
            op.return_value.open.return_value = io.BytesIO(
                b'{"entity_id":"sensor.kitchen","state":"21","attributes":{"unit_of_measurement":"C"}}'
            )
            self.assertEqual(b.local("датчик кухня"), "кухня — 21 C")
            req = op.return_value.open.call_args.args[0]
            self.assertEqual(req.get_method(), "GET")
            self.assertEqual(
                req.full_url, "https://example.invalid/api/states/sensor.kitchen"
            )
            self.assertIn("кухня", b.local("датчики"))
            op.return_value.open.assert_called_once()

    def test_media(self):
        with patch(
            "subprocess.check_output",
            side_effect=["org.mpris.MediaPlayer2.demo 123", "", 's "Paused"'],
        ) as bus:
            self.assertIn("Пауза", b.local("Пауза музыки"))
            self.assertEqual(bus.call_args_list[1].args[0][-1], "Pause")

    def test_extensions(self):
        (self.dir / "commands.json").write_text('{"тест":"Отработало"}')
        self.assertEqual(b.ask("Команда тест", True, None)[1], "Отработало")

    def test_backup(self):
        folder = self.dir / "domovoy"
        folder.mkdir()
        db = sqlite3.connect(folder / "notes.db")
        db.execute("create table notes(id integer primary key)")
        db.close()
        (self.dir / "home.json").write_text("private")
        archive = s.backup(self.dir)
        self.assertEqual(archive.stat().st_mode & 0o777, 0o600)
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(z.namelist(), ["domovoy/notes.db"])


if __name__ == "__main__":
    unittest.main()
