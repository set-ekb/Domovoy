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

    def test_music_gain(self):
        from unittest.mock import Mock
        q = library.Queue(None, self.root)
        q.output = Mock()
        q.set_volume(40)
        q.duck(True)
        q.duck(True)
        q.output.setVolume.assert_called_with(0.1)
        q.set_volume(80)
        q.output.setVolume.assert_called_with(0.2)
        q.duck(False)
        q.output.setVolume.assert_called_with(0.8)
        q.set_volume(0)
        q.duck(True)
        q.duck(False)
        q.output.setVolume.assert_called_with(0)

    def test_phone(self):
        events = []
        srv, url = remote.serve(
            "127.0.0.1", lambda: dict(weather="ясно", time="12:00"), events.append
        )
        self.addCleanup(remote.close, srv)
        u = urllib.parse.urlsplit(url)

        def fetch(path, verb="GET", key=u.fragment, origin="http://" + u.netloc, phone="a"*32):
            c = http.client.HTTPConnection(u.netloc, timeout=3)
            c.request(verb, path, headers={"X-Domovoy": key, "Origin": origin, "X-Phone":phone})
            r = c.getresponse()
            result = (r.status, r.read())
            c.close()
            return result

        self.assertNotIn(u.fragment.encode(), fetch("/")[1])
        self.assertEqual(fetch("/info", key="no")[0], 403)
        self.assertEqual(fetch("/pair", "POST", key="bad")[0], 403)
        self.assertEqual(fetch("/pair", "POST", origin="http://other.test")[0], 403)
        self.assertEqual(fetch("/pair", "POST", phone="")[0], 403)
        self.assertIsNone(srv.pairing.challenge())
        code=json.loads(fetch("/pair","POST")[1])["code"]
        self.assertRegex(code,r"^\d{6}$")
        self.assertEqual(fetch("/info")[0],403)
        self.assertEqual(fetch("/play","POST")[0],403)
        shown=srv.pairing.challenge()
        self.assertEqual(shown[1],code)
        self.assertTrue(srv.pairing.decide(shown, True))
        self.assertEqual(fetch("/info",phone="b"*32)[0],403)
        self.assertEqual(fetch("/pair","POST",phone="b"*32)[0],403)
        self.assertTrue(json.loads(fetch("/pair","POST")[1])["ready"])
        self.assertEqual(fetch("/notes")[0], 403)
        self.assertEqual(fetch("/power", "POST")[0], 403)
        self.assertEqual(fetch("/next", "POST", origin="http://other.test")[0], 403)
        self.assertEqual(srv.status(), "Подключение разрешено")
        self.assertEqual(fetch("/ping", "POST", key="bad")[0], 403)
        self.assertEqual(fetch("/ping", "POST", origin="http://other.test")[0], 403)
        self.assertEqual(fetch("/ping")[0], 403)
        self.assertEqual(srv.status(), "Подключение разрешено")
        self.assertEqual(fetch("/info")[0], 200)
        self.assertEqual(srv.status(), "Телефон на связи")
        self.assertEqual(fetch("/ping", "POST")[0], 204)
        self.assertIn("получен", srv.status())
        self.assertFalse(events)
        with patch.object(remote.time, "monotonic", return_value=srv.last_seen + 25):
            self.assertIn("Открой", srv.status())
        self.assertEqual(fetch("/next", "POST")[0], 204)
        self.assertEqual(events, ["Next"])
        self.assertEqual(json.loads(fetch("/info")[1])["weather"], "ясно")


class PhoneQueue(unittest.TestCase):
    def setUp(self):
        self.files = [
            Path("/private/Запись дома.flac"),
            Path("/private/Море.mp3"),
        ]
        self.events = []

    def connect(self, titles=False, lifetime=900):
        self.playlist = remote.Playlist(self.files, self.events.append, titles)
        srv, url = remote.serve(
            "127.0.0.1", lambda: {"time": "12:00"}, self.events.append,
            lifetime=lifetime, playlist=self.playlist,
        )
        self.addCleanup(remote.close, srv)
        self.url = urllib.parse.urlsplit(url)
        if lifetime:
            self.assertEqual(self.fetch("/queue")[0],403)
            self.assertEqual(self.fetch("/pair","POST")[0],200)
            self.assertTrue(srv.pairing.decide(srv.pairing.challenge(),True))

    def fetch(self, path, method="GET", *, valid=True, local=True):
        c = http.client.HTTPConnection(self.url.netloc, timeout=3)
        try:
            c.request(method, path, headers={
                "X-Domovoy": self.url.fragment if valid else "",
                "X-Phone":"b"*32,
                "Origin": "http://" + self.url.netloc if local else "http://other.test",
            })
            answer = c.getresponse()
            return answer.status, answer.read()
        finally:
            c.close()

    def test_expire_and_deny(self):
        with patch.object(remote.time,"monotonic",return_value=5) as clock:
            p=remote.Pairing(300)
            self.assertIsNotNone(p.request("a"*32))
            shown=p.challenge()
            self.assertIsNone(p.request("b"*32))
            clock.return_value=100
            self.assertIsNone(p.challenge())
            self.assertIsNone(p.request("a"*32))
            self.assertIsNotNone(p.request("b"*32))
            self.assertFalse(p.decide(shown,True))
            self.assertTrue(p.decide(p.challenge(),False))
            self.assertIsNone(p.request("b"*32))
            self.assertFalse(p.allows("b"*32))
            self.assertIsNotNone(p.request("c"*32))
            self.assertTrue(p.decide(p.challenge(),True))
            clock.return_value=301
            self.assertFalse(p.allows("c"*32))

    def test_private(self):
        self.connect()
        self.assertEqual(self.fetch("/queue", valid=False)[0], 403)
        self.assertEqual(json.loads(self.fetch("/queue")[1]), ["Запись 1", "Запись 2"])
        self.assertEqual(json.loads(self.fetch("/info")[1])["media"]["index"], -1)
        for path in ("/track/-1", "/track/2", "/track/01", "/track/500",
                     "/track/0?q=1", "/track/0/", "/track/test.mp3", "/track/"):
            self.assertEqual(self.fetch(path, "POST")[0], 403)
        self.assertEqual(self.fetch("/track/1", "POST", valid=False)[0], 403)
        self.assertEqual(self.fetch("/track/1", "POST", local=False)[0], 403)
        self.assertEqual(self.fetch("/track/1")[0], 403)
        self.assertEqual(self.events, [])
        self.assertEqual(self.fetch("/track/1", "POST")[0], 204)
        self.assertEqual(self.fetch("/stop", "POST")[0], 204)
        self.assertEqual(self.events, [1, "Stop"])

    def test_opt_in(self):
        from unittest.mock import Mock

        self.connect(True)
        self.assertEqual(json.loads(self.fetch("/queue")[1]), ["Запись дома", "Море"])
        q = Mock(index=1)
        q.player.playbackState.return_value.name = "PausedState"
        q.player.position.return_value = 12345
        q.player.duration.return_value = 62222
        self.playlist.refresh(q)
        self.assertEqual(json.loads(self.fetch("/info")[1])["media"], {
            "index": 1, "state": "paused", "position": 12, "duration": 62,
        })

    def test_expired(self):
        self.connect(True, lifetime=0)
        self.assertEqual(self.fetch("/queue")[0], 403)
        self.assertEqual(self.fetch("/track/0", "POST")[0], 403)
        self.assertEqual(self.events, [])

    def test_empty(self):
        self.files.clear()
        self.connect()
        self.assertEqual(json.loads(self.fetch("/queue")[1]), [])
        self.assertEqual(self.fetch("/track/0", "POST")[0], 403)
        self.assertEqual(self.events, [])


if __name__ == "__main__":
    unittest.main()
