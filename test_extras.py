import tempfile, sqlite3, unittest, zipfile, http.client, urllib.parse, json
from pathlib import Path
from unittest.mock import patch
import maintenance, services, remote, library


class Extras(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def test_restore(self):
        notes = self.root / "domovoy"
        notes.mkdir()
        with sqlite3.connect(notes / "notes.db") as db:
            db.execute(
                "create table notes(id integer primary key, created text,body text)"
            )
            db.execute("insert into notes values(1,'2026-11','старая')")
        archive = services.backup(self.root)
        with db:
            db.execute("update notes set body='новая'")
        self.assertEqual(maintenance.restore(self.root, archive), 1)
        self.assertEqual(maintenance.restore(self.root, archive), 0)
        self.assertEqual(
            db.execute("select body from notes order by id").fetchall(),
            [("новая",), ("старая",)],
        )
        db.close()
        with zipfile.ZipFile(self.root / "bad.zip", "w") as z:
            z.writestr("../notes.db", "bad")
        with self.assertRaises(ValueError):
            maintenance.restore(self.root, self.root / "bad.zip")
        self.assertFalse((self.root / "notes.db").exists())

    def test_queue(self):
        track = self.root / "тест.wav"
        track.touch()
        q = library.Queue(None, self.root)
        q.include([track, track, self.root / "other.mp3"])
        self.assertEqual(library.Queue(None, self.root).files, [track])
        self.assertEqual(q.path.stat().st_mode & 0o777, 0o600)
        with patch.object(q, "play") as play:
            q.control("Play")
            play.assert_called_once_with(0)
        q.clear()
        self.assertTrue(track.exists())

    def test_phone(self):
        events = []
        srv, url = remote.serve(
            "127.0.0.1", lambda: dict(weather="ясно", time="12:00"), events.append
        )
        self.addCleanup(remote.close, srv)
        u = urllib.parse.urlsplit(url)

        def fetch(path, verb="GET", key=u.fragment, origin="http://" + u.netloc):
            c = http.client.HTTPConnection(u.netloc, timeout=3)
            c.request(verb, path, headers={"X-Domovoy": key, "Origin": origin})
            r = c.getresponse()
            result = (r.status, r.read())
            c.close()
            return result

        self.assertNotIn(u.fragment.encode(), fetch("/")[1])
        self.assertEqual(fetch("/info", key="no")[0], 403)
        self.assertEqual(fetch("/notes")[0], 403)
        self.assertEqual(fetch("/power", "POST")[0], 403)
        self.assertEqual(fetch("/next", "POST", origin="http://other.test")[0], 403)
        self.assertEqual(fetch("/next", "POST")[0], 204)
        self.assertEqual(events, ["Next"])
        self.assertEqual(json.loads(fetch("/info")[1])["weather"], "ясно")


if __name__ == "__main__":
    unittest.main()
