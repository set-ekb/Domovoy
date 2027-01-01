"""Bounded PCM look-back for Vosk. No disk, network or Qt."""

import re

RATE = 16000
BYTES = RATE * 2
SHORT = "домовой"
LONG = "привет домовой"


def energy(pcm):
    if not pcm:
        return 0
    samples = memoryview(pcm).cast("h")
    return sum(x * x for x in samples) / len(samples)


def name(value):
    value = str(value).lower().strip().replace("ё", "е")
    if not re.fullmatch("[а-я]{4,18}", value) or value in {
        "стоп",
        "хватит",
        "отмена",
        "привет",
        "домой",
        "выключи",
        "включи",
    }:
        raise ValueError("Выбери одно русское слово из 4–18 букв.")
    return value


class Gate:
    """Word timestamps are relative to a fresh grammar recognizer."""

    def __init__(self, mode, strict, keyword=SHORT):
        self.mode = mode
        keyword = name(keyword)
        self.phrase = ("привет " if strict else "") + keyword
        self.pcm = bytearray()
        self.start = 0
        self.words = [self.phrase, "домой", "[unk]"]
        if strict and keyword == SHORT:
            self.words.extend(["привет дорогой", "привет домой"])
        if mode == "barge":
            self.words.append("стоп")

    def feed(self, audio):
        self.pcm.extend(audio)
        extra = len(self.pcm) - BYTES * 4
        if extra > 0:
            self.start += extra
            del self.pcm[:extra]

    def offset(self, t):
        return round(t * RATE) * 2 - self.start

    def match(self, result):
        words = result.get("result", [])
        if not words:
            return None
        first = words[0]
        prefix = self.phrase.split()
        bare_stop = self.mode == "barge" and first["word"] == "стоп"
        if bare_stop:
            prefix = ["стоп"]
        if [w["word"] for w in words[: len(prefix)]] != prefix:
            return None
        last = words[len(prefix) - 1]
        if any(w["conf"] < 0.80 for w in words[: len(prefix)]):
            return None
        min_length = 0.30 if len(prefix[-1]) >= 6 else 0.20
        if not bare_stop and last["end"] - last["start"] < min_length:
            return None
        begin = self.offset(first["start"])
        end = self.offset(last["end"])
        if not 0 <= begin < end <= len(self.pcm):
            return None
        strength = energy(self.pcm[begin:end])
        # Reject the name in the middle of continuous speech.
        before = self.pcm[
            max(0, begin - int(0.5 * BYTES)) : max(0, begin - int(0.06 * BYTES))
        ]
        if strength < 80**2 or energy(before) > 0.12 * strength:
            return None
        if bare_stop:
            return ("стоп", b"") if len(words) == 1 else None
        if (
            self.mode == "barge"
            and len(words) == len(prefix) + 1
            and words[-1]["word"] == "стоп"
            and words[-1]["conf"] >= 0.85
        ):
            rest = self.pcm[self.offset(words[-1]["end"] + 0.08) :]
            if energy(rest) < 0.02 * strength:
                return ("стоп", b"")
        # Keep a short overlap for the first consonant after the name.
        rest = self.pcm[end + int(0.06 * BYTES) :]
        if energy(rest) < max(70**2, 0.012 * strength):
            return SHORT, b""
        # A rolled final consonant can sound like a separate word. Otherwise
        # keep a short overlap for the first consonant of the command.
        offset = 0.015 if prefix[-1].endswith("р") else -0.045
        tail = self.pcm[max(0, end + int(offset * BYTES)) :]
        return SHORT, bytes(int(0.16 * BYTES)) + bytes(tail)


if __name__ == "__main__":
    # Dictionary lookup only. Does not touch the audio device.
    import sys
    from pathlib import Path
    import vosk

    vosk.SetLogLevel(-1)
    model = vosk.Model(
        str(Path(__file__).resolve().parent / "vosk-model-small-ru-0.22")
    )
    raise SystemExit(0 if model.vosk_model_find_word(name(sys.argv[1])) >= 0 else 3)
