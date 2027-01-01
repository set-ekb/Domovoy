"""All checks run against synthetic configuration and mocked audio endpoints."""

from unittest.mock import patch
import json
import tempfile
import unittest
from pathlib import Path

import addons
import bridge
import outputs
import services


class Packs(unittest.TestCase):
    def test_builtin(self):
        with patch.object(addons, "read", return_value={"custom": {}, "disabled": []}):
            self.assertIn("Сводка дня", [p.title for p in addons.items()])
            self.assertRegex(
                bridge.ask("Навык кубик", True, None)[1], r"Выпало [1-6]\."
            )
            self.assertIn(
                "Такого навыка", bridge.ask("Навык неизвестный", True, None)[1]
            )
            self.assertIn("утро", bridge.ask("Мои навыки", True, None)[1])

    def test_invalid(self):
        for step in (
            "выключи компьютер",
            "выполни сценарий утро",
            "команда whoami",
            "замок вход",
            "",
        ):
            with self.assertRaises(ValueError):
                addons.check("Проверка", {"проверка": ["погода", step]})
        with self.assertRaises(ValueError):
            addons.catalog({"disabled": [], "custom": {"Свой": {"утро": ["погода"]}}})
        with self.assertRaises(ValueError):
            addons.unique([("x", 1), ("x", 2)])

    def test_install(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(services, "CONFIG", Path(d)),
        ):
            src = Path(d) / "example.json"
            src.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "title": "Мой дом",
                        "commands": {"проверка": ["погода", "громкость"]},
                    }
                )
            )
            pack = addons.preview(src)
            addons.install(pack)
            self.assertEqual((Path(d) / addons.FILE).stat().st_mode & 0o777, 0o600)
            with (
                patch("weather.answer", return_value="Снег") as weather,
                patch("desktop.volume", return_value="Тихо"),
            ):
                self.assertIn("выключено", addons.handle("навык проверка"))
                weather.assert_not_called()
                addons.set_enabled(pack.title, True)
                self.assertEqual(addons.handle("навык проверка"), "Снег\nТихо")
                weather.assert_called_once()
            addons.remove(pack.title)
            self.assertTrue(src.exists())
            self.assertIn("Такого навыка", addons.handle("навык проверка"))
            with self.assertRaises(ValueError):
                addons.remove("Станция")

    def test_outputs(self):
        events = []
        state = {"source": "bluez_input.test", "sink": "alsa_output.hdmi-stereo"}

        def server(cmd, *args):
            events.append((cmd, *args))
            if cmd == "--format=json":
                return json.dumps(
                    [
                        {
                            "name": "alsa_output.hdmi-stereo",
                            "description": "TV",
                            "volume": {"left": {"value_percent": "40%"}},
                        },
                        {"name": "bluez_output.test", "description": "Гарнитура"},
                    ]
                )
            if cmd.startswith("set-default-"):
                state[cmd.split("-")[-1]] = args[0]
                if cmd == "set-default-sink":
                    state["source"] = "other"
                return ""
            return state[cmd.split("-")[-1]]

        with patch.object(outputs, "pact", side_effect=server):
            self.assertIn("40%", outputs.handle("куда идёт звук"))
            self.assertIn("Гарнитура", bridge.ask("Звук на наушники", True, None)[1])
            self.assertEqual(state["source"], "bluez_input.test")
            self.assertEqual(state["sink"], "bluez_output.test")
            self.assertIn("TV", outputs.handle("звук на телевизор"))
            self.assertIn("отключён", outputs.select("fake"))
            self.assertFalse(any("volume" in e[0] for e in events))

    def test_ambiguous(self):
        with (
            patch.object(
                outputs,
                "outputs",
                return_value=[
                    outputs.Output(str(i), "Динамик", "hdmi", False, 45, False)
                    for i in range(2)
                ],
            ),
            patch.object(outputs, "select") as pick,
        ):
            self.assertIn("несколько", outputs.handle("звук на телевизор"))
            self.assertIn("не подключён", outputs.handle("звук на наушники"))
            pick.assert_not_called()


if __name__ == "__main__":
    unittest.main()
