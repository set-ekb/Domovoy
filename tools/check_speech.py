"""Compare two local Russian recognizers on the same generated speech. No devices."""

import json
import os
import subprocess as sp

import ear
import synth


COMMANDS = (
    "который час",
    "что на экране",
    "какая погода завтра",
    "открой медиатеку",
    "поставь таймер на пять минут",
    "запомни ключи лежат на полке",
    "добавь громкости",
    "стоп",
)


def sample(text):
    rate, pcm = next(synth.alexander(text))
    raw = sp.check_output(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "s16le",
            "-ar",
            str(rate),
            "-i",
            "-",
            "-ar",
            str(ear.RATE),
            "-f",
            "s16le",
            "-",
        ],
        input=pcm,
    )
    return bytes(8000) + raw + bytes(48000)


def compare():
    if not ear.available() or synth.FAST not in synth.voices():
        raise SystemExit("Установите Zipformer и RHVoice по инструкции docs/speech.md")
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    import vosk

    vosk.SetLogLevel(-1)
    baseline = vosk.KaldiRecognizer(vosk.Model("vosk-model-small-ru-0.22"), ear.RATE)
    neural = ear.Decoder()
    scores = [0, 0]
    print("Фраза | Vosk | Zipformer")
    for phrase in COMMANDS:
        pcm = sample(phrase)
        baseline.Reset()
        baseline.AcceptWaveform(pcm)
        first = json.loads(baseline.FinalResult())["text"]
        vad = ear.Utterance()
        vad.feed(pcm)
        second = neural.decode(vad.audio())
        print(phrase, first, second, sep=" | ")
        scores[0] += first == phrase
        scores[1] += second == phrase
    print(
        f"Совпадения из {len(COMMANDS)} фраз — Vosk {scores[0]}, Zipformer {scores[1]}"
    )


if __name__ == "__main__":
    compare()
