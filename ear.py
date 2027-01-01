"""Optional Russian Zipformer. Buffers bounded audio in memory, never opens a device."""

from pathlib import Path
import os, threading, re
from collections import deque
from wake import energy

ROOT = Path(__file__).resolve().parent
DIR = ROOT / ".speech/sherpa-onnx-small-zipformer-ru-2024-09-18"
FILES = ("encoder.int8.onnx", "decoder.onnx", "joiner.int8.onnx", "tokens.txt")
RATE = 16000


def available():
    return all((DIR / name).is_file() for name in FILES) and all(
        any((ROOT / ".venv/lib").glob("python*/site-packages/" + module))
        for module in ("sherpa_onnx", "webrtcvad.py", "numpy")
    )


class Decoder:
    def __init__(self):
        self.backend = None
        self.ready = threading.Event()
        threading.Thread(target=self.load, daemon=True).start()

    def load(self):
        try:
            os.environ["OPENBLAS_NUM_THREADS"] = "1"
            os.environ["OMP_NUM_THREADS"] = "1"
            import sherpa_onnx

            self.backend = sherpa_onnx.OfflineRecognizer.from_transducer(
                *(str(DIR / f) for f in FILES), num_threads=2
            )
        except Exception:
            self.backend = None
        finally:
            self.ready.set()

    def decode(self, pcm):
        if not self.ready.wait(40) or not self.backend:
            raise RuntimeError("Не удалось загрузить Zipformer")
        import numpy as np

        y = np.frombuffer(pcm, dtype="<i2").astype("float32")
        if not y.size:
            return ""
        peak = float(np.max(np.abs(y)))
        if peak < 90:
            return ""
        # Modest gain for quiet headsets. Never clip a loud input.
        y *= min(3.0, 24000 / peak) / 32768
        # Give short commands some trailing silence without keeping the
        # microphone open or letting background speech enter the buffer.
        if y.size < RATE * 1.4:
            y = np.pad(y, (0, RATE * 350 // 1000))
        stream = self.backend.create_stream()
        stream.accept_waveform(RATE, y)
        self.backend.decode_stream(stream)
        text = stream.result.text.strip().lower()
        return re.sub(r"\s+", " ", text)


class Utterance:
    """20 ms voice detection with pre-roll and a pause for breathing."""

    SIZE = 640

    def __init__(self):
        import webrtcvad

        self.vad = webrtcvad.Vad(2)
        self.levels = deque(maxlen=5)
        self.reference = 0
        self.pcm = bytearray()
        self.offset = self.spoken = self.quiet = 0
        self.first = None

    def feed(self, buf):
        self.pcm.extend(buf[: max(0, RATE * 2 * 12 - len(self.pcm))])
        while self.offset + self.SIZE <= len(self.pcm):
            frame = bytes(self.pcm[self.offset : self.offset + self.SIZE])
            self.offset += self.SIZE
            # VAD treats distant voices as speech. Track energy over 100 ms so a
            # single click cannot set the level for an entire sentence.
            self.levels.append(energy(frame))
            level = sum(self.levels) / self.levels.maxlen
            voiced = self.vad.is_speech(frame, RATE)
            if voiced:
                self.reference = max(level, self.reference * 0.992)
            if voiced and level >= self.reference * 0.017:
                if self.first is None:
                    self.first = self.offset - self.SIZE
                self.spoken += 1
                self.quiet = 0
            elif self.first is not None:
                self.quiet += 1
                if self.quiet >= 40:
                    if self.spoken >= 8:
                        return True
                    self.first = None
                    self.quiet = self.spoken = self.reference = 0
        return len(self.pcm) >= RATE * 2 * 12

    def audio(self):
        if self.first is None or self.spoken < 8:
            return b""
        start = max(0, self.first - self.SIZE * 16)
        end = self.offset - max(0, self.quiet - 5) * self.SIZE
        return bytes(self.pcm[start:end])
