#!/usr/bin/env python3
"""Local Graphify index for tracked Domovoy code, refreshed on the next lookup."""

import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / ".graphify-venv/bin/graphify"
GRAPH = ROOT / "graphify-out/graph.json"
CACHE = ROOT / ".graphify-cache"
VERSION = "0.9.138"
# Temporary extensions let the AST parsers read extensionless programs and inline JS.
ALIASES = {
    "domovoy": "domovoy.py",
    "cloud": "cloud.sh",
    "scheduler/build": "scheduler/build.sh",
    "remote.html": "remote.html.js",
}
COMMANDS = "def callers callees tests importers outline chain query path explain cycles god-nodes".split()
ENV = dict(
    PATH=os.environ["PATH"],
    HOME=os.path.expanduser("~"),
    LANG="C.UTF-8",
    PYTHONDONTWRITEBYTECODE="1",
    GRAPHIFY_QUERY_LOG_DISABLE="1",
    OMP_NUM_THREADS="1",
    OPENBLAS_NUM_THREADS="1",
    GRAPHIFY_MAX_WORKERS="1",
)


def sources(root):
    names = (
        sp.check_output(["git", "ls-files", "--cached", "-z"], cwd=root)
        .decode()
        .split("\0")
    )
    selected = {}
    for name in sorted(set(names)):
        if name not in ALIASES and Path(name).suffix not in (
            ".py",
            ".rs",
            ".js",
            ".ts",
            ".sh",
        ):
            continue
        path = root / name
        if not path.is_file() or path.resolve() != path:
            continue
        data = path.read_bytes()
        if name == "remote.html":
            # Preserve original line numbers for the remote's inline script.
            block = re.search(rb"<script>(.*?)</script>", data, re.S | re.I)
            if not block:
                raise ValueError("Не найден скрипт remote.html")
            data = b"\n" * data[: block.start(1)].count(b"\n") + block[1]
        selected[name] = data
    return selected


def digest(files):
    key = hashlib.sha256(VERSION.encode())
    for name, data in sorted(files.items()):
        key.update(name.encode() + b"\0" + hashlib.sha256(data).digest())
    return key.hexdigest()


def current(key):
    try:
        d = json.loads(GRAPH.read_bytes())
        if d["graph"]["domovoy_sources"] == key and d["nodes"] and d["links"]:
            return d
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def build(files, key):
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        stage = Path(tmp)
        for name, data in files.items():
            dest = stage / ALIASES.get(name, name)
            if dest.exists():
                raise ValueError(f"Совпадают пути для анализа: {name}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        sp.run(
            [
                CLI,
                "extract",
                ".",
                "--code-only",
                "--max-workers",
                "1",
                "--no-gitignore",
            ],
            cwd=stage,
            env=ENV,
            check=True,
            stdout=sys.stderr,
        )
        graph = stage / "graphify-out/graph.json"
        mapping = {v: k for k, v in ALIASES.items()}

        def translate(obj):
            for field in ("source_file", "label", "norm_label"):
                if obj.get(field) in mapping:
                    obj[field] = mapping[obj[field]]
            return obj

        data = json.loads(graph.read_bytes(), object_hook=translate)
        if data["graph"]["graphify_version"] != VERSION:
            raise ValueError("Проверь версию Graphify")
        covered = {n.get("source_file") for n in data["nodes"]}
        missing = set(files) - covered
        if missing or not data["links"]:
            raise ValueError(f"Неполный граф. Проверь файлы {sorted(missing)}")
        if digest(sources(ROOT)) != key:
            raise ValueError("Код изменился во время сборки. Повтори запрос.")
        data["graph"]["domovoy_sources"] = key
        graph.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        GRAPH.parent.mkdir(mode=0o700, exist_ok=True)
        os.replace(graph, GRAPH)
        return data


def export_html():
    """Use the optional, checksum-verified local copy of Graphify's renderer."""
    sp.run([CLI, "export", "html", "--graph", GRAPH], cwd=ROOT, env=ENV, check=True)
    out = GRAPH.with_name("graph.html")
    lib = CACHE / "vis-network-9.1.6.min.js"
    if lib.exists():
        js = lib.read_bytes()
        sri = "sha384-" + base64.b64encode(hashlib.sha384(js).digest()).decode()
        html = out.read_text()
        tag = re.search(
            r'<script src="https://unpkg.com/vis-network@9\.1\.6/standalone/umd/vis-network\.min\.js"\s+integrity="([^"]+)"[^>]*></script>',
            html,
        )
        if not tag or tag[1] != sri or b"</script" in js.lower():
            raise ValueError("Локальная библиотека не прошла проверку целостности.")
        out.write_text(
            html[: tag.start()]
            + "<script>\n"
            + js.decode()
            + "\n</script>"
            + html[tag.end() :]
        )
    else:
        print(
            "Для открытия карты браузер загрузит vis-network с unpkg.com.",
            file=sys.stderr,
        )
    print(out)
    return 0


def main(args):
    op = args[0] if args else "status"
    if op not in [*COMMANDS, "status", "build", "refresh", "html"]:
        print(
            "Использование: python tools/graph.py [status|build|refresh|html|"
            + "|".join(COMMANDS)
            + "]"
        )
        return 0 if op in ("-h", "--help") else 2
    os.umask(0o077)
    os.nice(10)
    files = sources(ROOT)
    d = current(digest(files))
    if op == "status" and d is None:
        print("Граф отсутствует или устарел. Следующий запрос обновит его.")
        return 1
    if op != "status" and not CLI.exists():
        raise ValueError("Установи Graphify по инструкции docs/graphify.md")
    if op == "refresh" or not d:
        CACHE.mkdir(mode=0o700, exist_ok=True)
        with (CACHE / "update.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            files = sources(ROOT)
            key = digest(files)
            d = (current(key) if op != "refresh" else None) or build(files, key)
    if op in ("build", "refresh", "status"):
        print(
            f"Graphify {VERSION} · файлов {len(files)} · узлов {len(d['nodes'])} · связей {len(d['links'])} · групп {len({n.get('community') for n in d['nodes']})}"
        )
        return 0
    if op == "html":
        return export_html()
    elif op == "query":
        if not any(x.split("=")[0] == "--depth" for x in args):
            args += ["--depth", "1"]
        if not any(x.split("=")[0] == "--budget" for x in args):
            args += ["--budget", "350"]
    return sp.run([CLI, *args, "--graph", GRAPH], env=ENV, cwd=ROOT).returncode


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, sp.CalledProcessError, ValueError) as err:
        sys.exit(str(err))
