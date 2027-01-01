import ctypes as c, espeakng_loader as e, subprocess as sp, os, sys, json, threading
from pathlib import Path

os.chdir(Path(__file__).resolve().parent)
model = None


def speech(t, variant="ru"):
    lib = e.load_library()
    rate = lib.espeak_Initialize(2, 0, os.fsencode(Path(e.get_data_path()).parent), 0)
    if rate <= 0 or lib.espeak_SetVoiceByName(variant.encode()):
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
    speech(sys.stdin.read(), sys.argv[2] if len(sys.argv) > 2 else "ru")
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


def session():
    """One warm model per explicitly enabled session. Pause closes the input device."""
    import select
    import time
    import vosk

    vosk.SetLogLevel(-1)
    model = vosk.Model("vosk-model-small-ru-0.22")
    import speakers

    speaker = None
    recognizers = {}
    mode = "pause"
    serial = 0
    deadline = 0.0
    recorder = None
    pending = b""

    def event(kind, text="", label="", sample=None):
        emit(
            json.dumps(
                dict(id=serial, event=kind, text=text, label=label, sample=sample),
                ensure_ascii=False,
            )
        )

    def release():
        nonlocal recorder
        if recorder:
            recorder.terminate()
            try:
                recorder.wait(timeout=1)
            except sp.TimeoutExpired:
                recorder.kill()
                recorder.wait()
            recorder.stdout.close()
            recorder = None

    try:
        while True:
            fds = [0]
            if recorder:
                fds.append(recorder.stdout)
            timeout = (
                max(0, deadline - time.monotonic())
                if mode in ("hear", "enroll")
                else None
            )
            available = select.select(fds, [], [], timeout)[0]
            if 0 in available:
                data = os.read(0, 8192)
                if not data:
                    return
                pending += data
                if b"\n" not in pending:
                    continue
                *lines, pending = pending.split(b"\n")
                command = json.loads(lines[-1])
                serial, mode = command["id"], command["mode"]
                release()
                if mode == "quit":
                    return
                if mode == "pause":
                    continue
                if mode not in ("hear", "wake", "barge", "enroll"):
                    raise ValueError("unknown mode")
                identify = mode == "enroll" or (
                    mode == "hear" and command.get("identify")
                )
                key = mode, identify
                if key not in recognizers:
                    if mode in ("hear", "enroll"):
                        rec = vosk.KaldiRecognizer(model, 16000)
                        if identify:
                            if speaker is None:
                                speaker = vosk.SpkModel(str(speakers.MODEL))
                            rec.SetSpkModel(speaker)
                        else:
                            rec.SetMaxAlternatives(3)
                    else:
                        keywords = (
                            ["домовой", "[unk]"]
                            if mode == "wake"
                            else ["домовой стоп", "стоп", "[unk]"]
                        )
                        rec = vosk.KaldiRecognizer(
                            model, 16000, json.dumps(keywords, ensure_ascii=False)
                        )
                        rec.SetWords(True)
                    recognizers[key] = rec
                rec = recognizers[key]
                rec.Reset()
                recorder = sp.Popen(
                    [
                        "pw-record",
                        "--raw",
                        "--rate=16000",
                        "--channels=1",
                        "--format=s16",
                        "-",
                    ],
                    stdout=sp.PIPE,
                    bufsize=0,
                )
                deadline = time.monotonic() + 12
                event("listening")
                continue
            if not recorder:
                continue
            if not available or (
                mode in ("hear", "enroll") and time.monotonic() >= deadline
            ):
                result = json.loads(rec.FinalResult())
            else:
                audio = os.read(recorder.stdout.fileno(), 3200)
                if not audio:
                    if recorder.wait() != 0:
                        raise RuntimeError("audio unavailable")
                    result = json.loads(rec.FinalResult())
                elif not rec.AcceptWaveform(audio):
                    continue
                else:
                    result = json.loads(rec.Result())
            text = result.get("text", "").strip()
            if mode == "hear":
                variants = result.get("alternatives", [])
                if variants:
                    best = variants[0]
                    text = best["text"].strip()
                    # Prefer stopping to sending an ambiguous one-word utterance to a cloud service.
                    if len(text.split()) == 1 and any(
                        x["text"] == "стоп"
                        and x["confidence"] >= best["confidence"] - 1.5
                        for x in variants
                    ):
                        text = "стоп"
            if mode not in ("hear", "enroll"):
                valid = ("домовой",) if mode == "wake" else ("домовой стоп", "стоп")
                words = result.get("result", [])
                if (
                    text not in valid
                    or not words
                    or min(w["conf"] for w in words) < 0.8
                ):
                    if recorder.poll() is not None:
                        raise RuntimeError("audio ended")
                    continue
            elif (
                mode == "hear"
                and not text
                and time.monotonic() < deadline
                and recorder.poll() is None
            ):
                continue
            release()
            sample = result.get("spk") if result.get("spk_frames", 0) >= 110 else None
            if mode == "enroll":
                event("result", sample=sample)
            else:
                event("result", text, speakers.identify(sample) if identify else "")
            mode = "pause"
    finally:
        release()


if "--session" in sys.argv:
    session()
