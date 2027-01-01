"""Bounded health checks and reversible restoration of user-selected notes."""

import shutil
import sqlite3
import subprocess as sp
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path
import memory
import services


def check():
    checks = [
        ("Поиск по смыслу", memory.MODEL.is_file()),
        ("Модель речи", Path("vosk-model-small-ru-0.22/am/final.mdl").is_file()),
        ("Запись", shutil.which("pw-record")),
        ("Озвучка", shutil.which("pw-play")),
        ("Gemini", services.gemini_settings()),
        ("Умный дом", (services.CONFIG / "home.json").is_file()),
    ]
    try:
        states = sp.run(
            [
                "systemctl",
                "--user",
                "is-active",
                "domovoy",
                "domovoy-schedule",
                "domovoy-weather.timer",
            ],
            text=True,
            capture_output=True,
            timeout=4,
        ).stdout.splitlines()
    except (OSError, sp.SubprocessError):
        states = []
    for i, title in enumerate(["Заметки", "Расписание", "Погода"]):
        checks.append((title, i < len(states) and states[i] == "active"))
    return (
        "Доступно — "
        + ", ".join(n for n, v in checks if v)
        + ".\nНет подключения — "
        + (", ".join(n for n, v in checks if not v) or "всё подключено")
        + "."
    )


def restore(state, archive):
    """Merge missing notes only. Existing rows, system files and schedules are untouched."""
    with tempfile.TemporaryDirectory(dir=state) as tmp:
        local = Path(tmp) / "in.db"
        with zipfile.ZipFile(archive) as z:
            items = [i for i in z.infolist() if i.filename == "domovoy/notes.db"]
            if len(items) != 1 or not 0 < items[0].file_size <= 16 * 1024 * 1024:
                raise ValueError("Нет базы заметок")
            local.write_bytes(z.read(items[0]))
        with closing(
            sqlite3.connect(local.as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as db:
            db.execute("pragma trusted_schema=off")
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 16384)
            if db.execute(
                "select type from sqlite_schema where name='notes'"
            ).fetchone() != ("table",):
                raise ValueError("Нет таблицы")
            if db.execute("pragma quick_check").fetchone() != ("ok",):
                raise ValueError("Ошибка целостности")
            rows = db.execute(
                "select created,body from notes order by id limit 50001"
            ).fetchall()
            if len(rows) > 50000 or not all(
                isinstance(t, str)
                and len(t) <= 48
                and isinstance(b, str)
                and 0 < len(b) <= 2000
                for t, b in rows
            ):
                raise ValueError("Ошибка формата")
        services.backup(state)
        with (
            closing(
                sqlite3.connect(
                    (state / "domovoy/notes.db").as_uri() + "?mode=rw", uri=True
                )
            ) as db,
            db,
        ):
            db.execute("begin immediate")
            existing = set(db.execute("select created,body from notes"))
            missing = [x for x in dict.fromkeys(rows) if x not in existing]
            db.executemany("insert into notes(created,body) values (?,?)", missing)
            return len(missing)
