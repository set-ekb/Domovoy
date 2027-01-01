"""Local keyword tests with generated Russian phrases and an isolated audio input."""

from array import array
import json
import os
from pathlib import Path
import select
import subprocess as sp
import tempfile
import time
from functools import lru_cache

VOICE = [".venv/bin/python", "voice.py"]


@lru_cache(maxsize=16)
def phrase(text, variant="ru"):
    raw = sp.check_output(VOICE + ["--speech", variant], input=text.encode())
    pcm = sp.check_output(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "s16le",
            "-ar",
            "22050",
            "-i",
            "-",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "-",
        ],
        input=raw,
    )
    return bytes(8000) + pcm + bytes(61000)


def with_background(sample):
    tv = phrase("сегодня в выпуске новостей прогноз погоды на завтра", "ru+f3")
    voice = array("h", sample)
    for i, x in enumerate(array("h", tv)[: len(voice)]):
        voice[i] = int(voice[i] * 0.92 + x * 0.08)
    return voice.tobytes()


def simulate(neural=False, keyword="домовой"):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        fake = root / "pw-record"
        fake.write_text('#!/bin/sh\ncd "$(dirname "$0")"\ncat sample\nexec sleep 120\n')
        fake.chmod(0o700)
        proc = sp.Popen(
            VOICE + ["--session"] + (["--neural"] if neural else []),
            env=dict(
                os.environ,
                PATH=directory + os.pathsep + os.environ["PATH"],
                XDG_CONFIG_HOME=directory,
            ),
            stdin=sp.PIPE,
            stdout=sp.PIPE,
            bufsize=0,
        )
        serial = 0

        def get():
            assert select.select([proc.stdout], [], [], 55 if neural else 30)[0], (
                "no recognition result"
            )
            obj = json.loads(proc.stdout.readline())
            assert obj["id"] == serial, obj
            return obj

        def command(mode, strict):
            nonlocal serial
            serial += 1
            proc.stdin.write(
                (
                    json.dumps(
                        dict(id=serial, mode=mode, strict=strict, keyword=keyword)
                    )
                    + "\n"
                ).encode()
            )
            assert get()["event"] == "listening"

        try:
            cases = [
                ("wake", False, ["домовой который час"]),
                ("wake", False, ["домовой, который час"]),
                ("barge", False, ["домовой который час"]),
                (
                    "wake",
                    True,
                    [
                        "домой",
                        "домовой",
                        "сегодня в выпуске новостей",
                        "привет домовой который час",
                    ],
                ),
                ("wake", False, ["на экране появился домовой", "домовой который час"]),
            ]
            cases.append(("barge", True, ["привет домовой который час"]))
            if keyword != "домовой":
                cases = [
                    ("wake", False, [f"{keyword} который час"]),
                    ("wake", True, [f"привет {keyword} который час"]),
                    ("barge", False, [f"{keyword} который час"]),
                ]
            for mode, strict, samples in cases:
                audio = b"".join(phrase(s) for s in samples)
                if mode == "barge" and strict:
                    audio = with_background(audio)
                (root / "sample").write_bytes(audio)
                start = time.monotonic()
                command(mode, strict)
                result = get()
                assert result["text"] == "домовой", result
                # If a command needed a second recording the input would now be silent.
                (root / "sample").rename(root / "used")
                (root / "sample").write_bytes(bytes(32000))
                command("hear", strict)
                if neural:
                    assert get()["event"] == "decoding"
                heard = get()["text"]
                print(
                    mode,
                    strict,
                    samples,
                    heard,
                    round(time.monotonic() - start, 1),
                    flush=True,
                )
                assert heard == "который час", heard
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)


if __name__ == "__main__":
    import sys

    simulate(
        "--neural" in sys.argv, "компьютер" if "--custom" in sys.argv else "домовой"
    )
