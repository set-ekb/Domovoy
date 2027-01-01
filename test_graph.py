"""Local fixtures for the on-demand Graphify workflow. No services or model."""

import contextlib
import io
import json
from pathlib import Path
import subprocess as sp
import tempfile
import unittest
from unittest.mock import patch
from tools import graph as g


class GraphTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.out = self.root / "graphify-out" / "graph.json"
        self.git("init", "-q")
        (self.root / "app.py").write_text("def clock(): pass")
        (self.root / "private.py").write_text("local = 1")
        (self.root / "notes.db").write_bytes(b"private")
        (self.root / "link.py").symlink_to("private.py")
        (self.root / "remote.html").write_text(
            "<html>\n<script>\nfunction remote() {}\n</script>"
        )
        self.git("add", "--", "app.py", "notes.db", "link.py", "remote.html")
        changes = patch.multiple(
            g,
            ROOT=self.root,
            GRAPH=self.out,
            CACHE=self.root / ".graphify-cache",
            CLI=self.root / "app.py",
        )
        changes.start()
        self.addCleanup(changes.stop)

    def git(self, *args):
        sp.run(["git", *args], cwd=self.root, check=True)

    def test_only_tracked_code(self):
        files = g.sources(self.root)
        self.assertEqual(set(files), {"app.py", "remote.html"})
        self.assertEqual(files["remote.html"].splitlines()[2], b"function remote() {}")
        (self.root / "app.py").unlink()
        self.assertNotIn("app.py", g.sources(self.root))

    def test_rebuild_on_change(self):
        def write(files, key):
            data = {
                "graph": {"domovoy_sources": key},
                "nodes": [{"community": 2}],
                "links": [{}],
            }
            self.out.parent.mkdir(exist_ok=True)
            self.out.write_text(json.dumps(data))
            return data

        with (
            patch.object(g, "build", side_effect=write) as build,
            patch.object(g.os, "nice"),
            patch.object(g.os, "umask"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(g.main(["build"]), 0)
            self.assertEqual(g.main(["build"]), 0)
            self.assertEqual(build.call_count, 1)
            (self.root / "app.py").write_text("def clock(): return 1")
            self.assertEqual(g.main(["status"]), 1)
            self.assertEqual(g.main(["build"]), 0)
            self.assertEqual(build.call_count, 2)
            self.out.write_text("broken")
            self.assertEqual(g.main(["build"]), 0)
            self.assertEqual(build.call_count, 3)

    def test_failed_rebuild_keeps_previous_graph(self):
        files = g.sources(self.root)
        self.out.parent.mkdir()
        self.out.write_bytes(b"previous")
        g.CACHE.mkdir()
        with patch.object(
            g.sp, "run", side_effect=sp.CalledProcessError(1, "graphify")
        ):
            with self.assertRaises(sp.CalledProcessError):
                g.build(files, g.digest(files))
        self.assertEqual(self.out.read_bytes(), b"previous")
        self.assertEqual(list(g.CACHE.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
