"""Private local extracts. Never part of the prompt, notes database or backup."""

from contextlib import closing
from datetime import datetime, timezone
import os
import re
import sqlite3
import stat

import memory

LIMIT = 100
PRIVATE = re.compile(
    r"\b(?:парол\w*|секрет\w*|токен\w*|код подтверждения|пин[ -]?код|api[ _-]?key|password|token|bearer|sudo)\b"
    r"|https?://|@|(?:\d[ -]?){6,}|[A-Za-z0-9_-]{24,}",
    re.I,
)
SAVE = {
    "запомни разговор",
    "запомни наш разговор",
    "сохрани разговор",
    "сохрани конспект",
}
SHOW = {
    "о чем мы говорили",
    "что мы обсуждали",
    "последние разговоры",
    "покажи конспекты",
    "вспомни разговор",
}


def database(state, create=False):
    path = state / "domovoy" / "recaps.db"
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_mode & 0o077
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
    ):
        raise PermissionError
    return sqlite3.connect(
        path.as_uri() + "?mode=" + ("rw" if create else "ro"), uri=True, timeout=1
    )


def extract(turn):
    question = " ".join(turn["question"].split())
    answer = " ".join(turn["answer"].split())
    if not question or not answer or PRIVATE.search(question + " " + answer):
        return ""
    sentence = re.split(r"(?<=[.!?])\s+", answer, maxsplit=1)[0]

    def shorten(s, n):
        return s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + "…"

    return shorten(question, 130) + " — " + shorten(sentence, 210)


def save(state, turns):
    rows = [
        (datetime.now(timezone.utc).isoformat(), body)
        for t in turns
        if (body := extract(t))
    ]
    if not rows:
        return 0
    with closing(database(state, True)) as db, db:
        db.execute("PRAGMA secure_delete=ON")
        db.execute(
            "CREATE TABLE IF NOT EXISTS recaps(id INTEGER PRIMARY KEY, stamp TEXT NOT NULL, body TEXT UNIQUE NOT NULL)"
        )
        db.executemany("INSERT OR REPLACE INTO recaps(stamp,body) VALUES (?,?)", rows)
        db.execute(
            "DELETE FROM recaps WHERE id NOT IN (SELECT id FROM recaps ORDER BY id DESC LIMIT ?)",
            (LIMIT,),
        )
    return len(rows)


def clear(state):
    if not (state / "domovoy/recaps.db").exists():
        return
    with closing(database(state, True)) as db, db:
        db.execute("PRAGMA secure_delete=ON")
        db.execute("DELETE FROM recaps")


def read(state, zone, query="", count=3):
    try:
        with closing(database(state)) as db:
            rows = db.execute(
                "SELECT id,stamp,body FROM recaps ORDER BY id DESC LIMIT ?", (LIMIT,)
            ).fetchall()
    except FileNotFoundError:
        rows = []
    if not rows:
        return "Сохранённых разговоров пока нет."
    if query:
        pairs = [(key, body) for key, _, body in rows]
        if memory.MODEL.is_file():
            with closing(
                sqlite3.connect(memory.MODEL.as_uri() + "?mode=ro", uri=True, timeout=1)
            ) as model:
                hits = memory.matching(query, pairs, memory.dictionary(model))
        else:
            hits = memory.matching(query, pairs, lambda _: ())
        by_id = {row[0]: row for row in rows}
        rows = [by_id[key] for _, key, _ in hits]
        if not rows:
            return "Похожих разговоров не нашёл."
    return "\n".join(
        f"{datetime.fromisoformat(stamp).astimezone(zone):%d.%m.%Y} · {body}"
        for _, stamp, body in rows[:count]
    )


def command(s, state, zone, conversation, version):
    s = s.replace("ё", "е")
    query = re.fullmatch(
        r"(?:вспомни разговор|что мы обсуждали|о чем мы говорили|найди в разговорах)(?: (?:о|об|про|на тему))? (.+)",
        s,
    )
    try:
        if s in SAVE:
            check, turns = conversation.snapshot() if conversation else (None, [])
            if check != version or not turns:
                return "Нет свежих ответов модели для конспекта."
            n = save(state, turns)
            return (
                f"Сохранил реплик с ответами — {n}."
                if n
                else "Нет подходящих реплик для сохранения."
            )
        if s in SHOW or query:
            return read(state, zone(), query[1] if query else "")
        if s in {"удали конспекты", "очисти конспекты", "забудь все разговоры"}:
            return "Для удаления открой «Заметки» и нажми «Стереть конспекты»."
    except (OSError, sqlite3.Error, ValueError):
        return "Локальная память разговоров недоступна."
