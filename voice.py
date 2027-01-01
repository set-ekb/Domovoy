import ctypes as c, espeakng_loader as e, subprocess as sp, os, sys, json, threading
from pathlib import Path

os.chdir(Path(__file__).resolve().parent)
model = None


def speech(t):
    lib = e.load_library()
    rate = lib.espeak_Initialize(2, 0, os.fsencode(Path(e.get_data_path()).parent), 0)
    if rate <= 0 or lib.espeak_SetVoiceByName(b"ru"):
        raise RuntimeError("Синтез недоступен")
    chunks = []

    @c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_int, c.c_void_p)
    def callback(ptr, n, events):
        if ptr and n:
            chunks.append(c.string_at(ptr, n * 2))
        return 0

    lib.espeak_SetSynthCallback(callback)
    b = t.encode()
    lib.espeak_Synth(b, len(b) + 1, 0, 1, 0, 1, None, None)
    sys.stdout.buffer.write(b"".join(chunks))


if "--speech" in sys.argv:
    speech(sys.stdin.read())
    sys.exit()


def listen():
    global model
    import vosk

    vosk.SetLogLevel(-1)
    if not model:
        model = vosk.Model("vosk-model-small-ru-0.22")
    rec = vosk.KaldiRecognizer(model, 16000)
    with sp.Popen(
        ["pw-record", "--raw", "--rate=16000", "--channels=1", "--format=s16", "-"],
        stdout=sp.PIPE,
    ) as p:
        timer = threading.Timer(10, p.terminate)
        timer.start()
        try:
            emit("Слушаю…")
            for _ in range(90):
                b = p.stdout.read(3200)
                if not b:
                    break
                if rec.AcceptWaveform(b):
                    text = json.loads(rec.Result())["text"]
                    if text:
                        return text
            return json.loads(rec.FinalResult())["text"]
        finally:
            timer.cancel()
            if p.poll() is None:
                p.terminate()


def emit(msg):
    print(msg, flush=True)


if "--listen" in sys.argv:
    print(json.dumps({"text": listen()}, ensure_ascii=False), flush=True)
