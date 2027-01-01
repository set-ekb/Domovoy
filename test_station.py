"""Isolated data and stubs. Never send a desktop command to real hardware."""

import datetime
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
import bridge
import desktop
import weather
import characters
import services


def example(stamp=1798786800):
    start = stamp - 12 * 3600
    return dict(
        city="Екатеринбург",
        timezone="Asia/Yekaterinburg",
        current=dict(
            time=stamp,
            temperature_2m=-7.5,
            apparent_temperature=-13,
            weather_code=0,
            wind_speed_10m=2.1,
            relative_humidity_2m=70,
            snow_depth=0.2,
            cloud_cover=0,
        ),
        daily=dict(
            time=[start + i * 86400 for i in range(7)],
            sunrise=[start + i * 86400 + 9 * 3600 for i in range(7)],
            sunset=[start + i * 86400 + 17 * 3600 for i in range(7)],
            weather_code=[0, 73, 0, 3, 1, 2, 48],
            temperature_2m_min=[-15] * 7,
            temperature_2m_max=[-6] * 7,
        ),
        hourly=dict(
            time=[start + i * 3600 for i in range(48)],
            temperature_2m=[-9] * 48,
            weather_code=[0] * 48,
        ),
    )


class StationTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        for obj, key, val in [
            (characters, "FILE", self.dir / "characters.json"),
            (weather, "CACHE", self.dir / "forecast.json"),
            (bridge, "schedule", lambda *args, **kwargs: dict(answer=None)),
        ]:
            patcher = patch.object(obj, key, val)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_characters(self):
        characters.save("Первый", "Манера А")
        characters.save("Второй", "Манера Б")
        self.assertEqual(characters.FILE.stat().st_mode & 0o777, 0o600)
        self.assertEqual(characters.profiles()[0], "Второй")
        convo = services.Conversation()
        child = Mock(return_value=b"hello")
        bridge.ask("Привет", True, child, convo)
        self.assertIn(
            "Первый",
            bridge.ask("Домовой, включи характер Первый", True, child, convo)[1],
        )
        self.assertFalse(convo.snapshot()[1])
        bridge.ask("Объясни идею", True, child, convo)
        prompt = child.call_args.args[-1].decode()
        self.assertIn("Манера А", prompt)
        self.assertNotIn("Манера Б", prompt)
        self.assertEqual(child.call_count, 2)
        with self.assertRaises(ValueError):
            characters.save("Домовой", "что-то")
        characters.FILE.chmod(0o644)
        self.assertEqual(characters.profiles()[0], "Домовой")

    def test_weather_followups(self):
        stamp = 1798786800
        data = example(stamp)
        data["hourly"]["precipitation_probability"] = [5] * 48
        data["hourly"]["weather_code"][43] = 71
        weather.CACHE.write_text(json.dumps(data))
        clock = [0]
        chat = services.Conversation(lambda: clock[0])
        cloud = Mock(return_value=b"cloud")

        def ask(s):
            return bridge.ask(s, True, cloud, chat)[1]

        with patch("weather.time.time", return_value=stamp):
            self.assertIn("−8°", ask("Привет, Домовой, какая сейчас погода?"))
            self.assertIn("Снег", ask("А завтра?"))
            self.assertIn("Завтра в 19:00 — Слабый снег", ask("А вечером?"))
            self.assertIn("5%", ask("А утром?"))
            self.assertIn("Послезавтра", ask("Послезавтра"))
            self.assertIn("прогноза пока нет", ask("Вечером"))
            self.assertEqual(chat.snapshot()[1], [])
            cloud.assert_not_called()
            clock[0] = 121
            self.assertEqual(ask("А завтра?"), "cloud")
            self.assertNotIn("Екатеринбург", cloud.call_args.args[2].decode())
            ask("Погода на завтра")
            ask("Новый разговор")
            self.assertEqual(ask("А вечером?"), "cloud")
            ask("Погода на завтра")
            with patch.object(bridge, "note", return_value="личная запись"):
                ask("Вспомни заметки")
            self.assertEqual(ask("А утром?"), "cloud")
            self.assertNotIn("личная запись", cloud.call_args.args[2].decode())

    def test_clock_followups(self):
        chat = services.Conversation()
        cloud = Mock(return_value=b"cloud")
        now = datetime.datetime(2027, 1, 1, 23, 55, tzinfo=datetime.timezone.utc)
        with (
            patch("bridge.dt.datetime", wraps=datetime.datetime) as dt,
            patch.object(bridge, "schedule") as scheduler,
        ):
            dt.now.return_value = now

            def ask(s):
                return bridge.ask(s, True, cloud, chat)[1]

            self.assertEqual(ask("Домовой, который час?"), "23:55")
            self.assertEqual(ask("А через десять минут?"), "Завтра в 00:05")
            self.assertEqual(ask("А через двадцать две минуты?"), "Завтра в 00:17")
            self.assertEqual(ask("Через полчаса?"), "Завтра в 00:25")
            self.assertEqual(
                ask("Сколько будет времени через 2 часа?"), "Завтра в 01:55"
            )
            scheduler.assert_not_called()
            cloud.assert_not_called()
            scheduler.return_value = {"answer": "Таймер поставлен"}
            self.assertEqual(ask("Таймер чай на пять минут"), "Таймер поставлен")
            scheduler.assert_called_once_with("voice", text="таймер чай на пять минут")
        self.assertEqual(
            bridge.ask("А через десять минут?", True, cloud, chat)[1], "cloud"
        )
        self.assertNotIn("Таймер", cloud.call_args.args[2].decode())

    def test_actions(self):
        with (
            patch("desktop.run", return_value="Volume: 0.55") as run,
            patch("desktop.dispatch") as start,
        ):
            self.assertIn("55%", bridge.local("Домовой, громче!"))
            self.assertEqual(run.call_args_list[0].args[-1], "5%+")
            run.reset_mock()
            bridge.local("громкость на пятьдесят пять процентов")
            self.assertEqual(run.call_args_list[0].args[-1], "55%")
            run.reset_mock()
            bridge.local("поставь громкость на 110")
            bridge.local("открой браузер && нежелательная команда")
            run.assert_not_called()
            start.assert_not_called()
            bridge.local("открой терминал")
            start.assert_called_once_with("omarchy", "launch", "terminal")

    def test_no_actions_from_model(self):
        with patch("desktop.dispatch") as start:
            child = Mock(return_value="выключи компьютер".encode())
            for s in [
                "выключи компьютер",
                "перезагрузи компьютер",
                "выполни команду echo",
                "sudo",
                "мой пароль",
            ]:
                self.assertEqual(bridge.ask(s, True, child)[0], "На устройстве")
            child.assert_not_called()
            bridge.ask("Объясни что такое компьютер", True, child)
            start.assert_not_called()
            with self.assertRaises(ValueError):
                desktop.power("firmware")

    def test_docs(self):
        with patch.object(desktop, "SKILLS", self.dir):
            for folder, _, _ in desktop.TOPICS + [("omarchy", "", "")]:
                (self.dir / folder).mkdir()
                (self.dir / folder / "SKILL.md").write_text(folder)
                self.assertIn(
                    folder + "/SKILL.md", desktop.reference("Справка " + folder)
                )
            self.assertIn("(7)", desktop.skills())
            self.assertEqual(desktop.reference("Как сварить суп?"), "")
            (self.dir / "omarchy" / "system.md").write_text(
                "## Network, Bluetooth\nTEST"
            )
            self.assertIn("TEST", desktop.reference("Как включить блютуз?"))

    def test_weather(self):
        d = example()
        stamp = d["current"]["time"]
        weather.validate(d)
        self.assertEqual(weather.condition(d, stamp), ("day", "clear", True, 0))
        self.assertEqual(weather.condition(d, stamp + 10801)[0], "unknown")
        self.assertEqual(weather.degrees(-7.5), "−8°")
        for code, expected in [
            (75, "snow"),
            (63, "rain"),
            (45, "fog"),
            (96, "storm"),
            (3, "cloud"),
        ]:
            d["current"]["weather_code"] = code
            self.assertEqual(weather.condition(d, stamp)[1], expected)
        weather.CACHE.write_text(json.dumps(d))
        with patch("weather.time.time", return_value=stamp):
            self.assertIn("−8°", bridge.ask("Погода", True, None)[1])
            self.assertIn("Снег", bridge.ask("Погода завтра", True, None)[1])
        with patch("weather.time.time", return_value=stamp + 10801):
            self.assertIn("нет", bridge.ask("Погода", True, None)[1])
        d["daily"]["sunrise"].pop()
        weather.CACHE.write_text(json.dumps(d))
        self.assertIsNone(weather.read())
        weather.CACHE.write_text("broken")
        self.assertIsNone(weather.read())


if __name__ == "__main__":
    unittest.main()
