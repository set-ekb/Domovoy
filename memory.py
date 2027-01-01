"""Offline retrieval. The dictionary contains public words, never personal notes."""

from contextlib import closing
from functools import lru_cache
import gzip
import hashlib
import math
import os
from pathlib import Path
import re
import sqlite3
import struct
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parent / ".vectors"
MODEL = ROOT / "words.sqlite"
DIGEST = "f07270833d78523edc5781538d67038e95b43975e4a7ae757c693b687f9cbfca"


def prepare(archive, target=MODEL):
    """Repack Navec news 1B 250K without unquantizing all the vectors in RAM."""
    with archive.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != DIGEST:
            raise ValueError("Неожиданный файл модели Navec")
    with (
        tarfile.open(archive, "r:") as pack,
        tempfile.TemporaryDirectory(dir=target.parent) as temp,
    ):
        with gzip.GzipFile(fileobj=pack.extractfile("vocab.bin")) as vocab:
            (size,) = struct.unpack("<I", vocab.read(4))
            vocab.read(4 * size)
            words = vocab.read().decode("utf-8").splitlines()
        pq = pack.extractfile("pq.bin")
        n, dim, groups, centers = struct.unpack("<4I", pq.read(16))
        if (n, dim, groups, centers) != (size, 300, 100, 256) or len(words) != size:
            raise ValueError("Неверный словарь")
        out = Path(temp) / "model.db"
        with closing(sqlite3.connect(out)) as db:
            db.execute("PRAGMA cache_size=-12000")
            db.execute(
                "CREATE TABLE words(word TEXT PRIMARY KEY, idx BLOB NOT NULL) WITHOUT ROWID"
            )
            db.executemany(
                "INSERT INTO words VALUES(?,?)",
                ((word, pq.read(groups)) for word in words),
            )
            codes = pq.read()
            if len(codes) != dim * centers * 4:
                raise ValueError("Неверный размер словаря")
            db.execute("CREATE TABLE centroids(data BLOB)")
            db.execute("INSERT INTO centroids VALUES(?)", (codes,))
            db.commit()
        os.replace(out, target)


STOP = set(
    "как и к о по на над что для или нам мне в из мы у за до во это был там ты про расскажи найти где лежат лежит находится находятся мой моя мои мое наш наши который меня пожалуйста напомни".split()
)


def tokens(text):
    words = re.findall(r"[а-яa-z0-9]+", text.casefold().replace("ё", "е"))
    return list(
        dict.fromkeys(
            w for w in words if w not in STOP and (len(w) >= 2 or w.isdigit())
        )
    )


def normal(v):
    length = math.sqrt(sum(x * x for x in v))
    return tuple(x / length for x in v) if length else ()


def dictionary(db):
    codes = db.execute("SELECT data FROM centroids").fetchone()[0]

    @lru_cache(maxsize=384)
    def vector(word):
        row = db.execute("SELECT idx FROM words WHERE word=?", (word,)).fetchone()
        if not row:
            return ()
        return normal(
            [
                x
                for i, c in enumerate(row[0])
                for x in struct.unpack_from("<3f", codes, (i * 256 + c) * 12)
            ]
        )

    return vector


def matching(query, rows, vector):
    words = tokens(query)[:10]
    if not words:
        return []
    targets = [vector(t) for t in words]
    best = []
    for key, body in rows:
        parts = tokens(body)[:64]
        if not parts:
            continue
        scores = []
        for t, q in zip(words, targets):
            if t in parts:
                score = 1.0
            elif len(t) >= 5 and any(
                len(w) >= 5
                and w[: max(4, max(len(w), len(t)) - 2)]
                == t[: max(4, max(len(w), len(t)) - 2)]
                for w in parts
            ):
                score = 0.89
            elif q:
                score = max(
                    (
                        sum(a * b for a, b in zip(q, vec))
                        for w in parts
                        if (vec := vector(w))
                    ),
                    default=0,
                )
            else:
                score = 0
            scores.append(score)
        rank = sum(scores) / len(scores)
        if rank >= 0.54 and max(scores) >= 0.60:
            best.append((rank, key, body))
    return sorted(best, reverse=True)[:3]


def recall(notes, query):
    if not query or not notes.is_file():
        return "В памяти ничего похожего не нашёл."
    try:
        with closing(
            sqlite3.connect(notes.as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as db:
            rows = db.execute("SELECT id,body FROM notes ORDER BY id DESC").fetchall()
        if not rows:
            return "В памяти пока пусто."
        if MODEL.is_file():
            with closing(
                sqlite3.connect(MODEL.as_uri() + "?mode=ro", uri=True, timeout=1)
            ) as model:
                found = matching(query, rows, dictionary(model))
        else:
            found = matching(query, rows, lambda w: ())
    except (sqlite3.Error, OSError, ValueError, TypeError, struct.error):
        return "Локальный поиск временно недоступен."
    if not found:
        return "В памяти ничего похожего не нашёл."
    return "Похожие заметки.\n" + "\n".join(
        f"№{key} · {body}" for _, key, body in found
    )


if __name__ == "__main__":
    prepare(ROOT / "news.tar")
