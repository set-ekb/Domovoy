import ctypes as c, espeakng_loader as e, subprocess as sp, os, sys, json, threading
from pathlib import Path

os.chdir(Path(__file__).resolve().parent)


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
    # Open the pipe before loading Vosk. Drain it immediately, even on a cold start.
    import queue

    chunks = queue.Queue(maxsize=102)
    with sp.Popen(
        ["pw-record", "--raw", "--rate=16000", "--channels=1", "--format=s16", "-"],
        stdout=sp.PIPE,
    ) as p:

        def collect():
            try:
                for _ in range(100):
                    chunk = p.stdout.read(3200)
                    if not chunk:
                        break
                    chunks.put(chunk)
            finally:
                chunks.put(b"")

        reader = threading.Thread(target=collect, daemon=True)
        timer = threading.Timer(10, p.terminate)
        timer.start()
        reader.start()
        try:
            first = chunks.get(timeout=11)
            if not first:
                raise RuntimeError("Нет входного звука")
            emit("Слушаю…")
            import vosk

            vosk.SetLogLevel(-1)
            rec = vosk.KaldiRecognizer(vosk.Model("vosk-model-small-ru-0.22"), 16000)
            chunk = first
            while chunk:
                if rec.AcceptWaveform(chunk):
                    text = json.loads(rec.Result())["text"]
                    if text:
                        return text
                chunk = chunks.get(timeout=11)
            return json.loads(rec.FinalResult())["text"]
        finally:
            timer.cancel()
            if p.poll() is None:
                p.terminate()
            reader.join(1)


def emit(msg):
    print(msg, flush=True)


if "--listen" in sys.argv:
    print(json.dumps({"text": listen()}, ensure_ascii=False), flush=True)


def session():
    """One warm model per explicitly enabled session. Pause closes the input device."""
    import select
    import time
    import ear

    neural = ear.Decoder() if "--neural" in sys.argv else None
    model = None
    utterance = None
    import speakers
    import wake

    speaker = None
    recognizers = {}
    mode = "pause"
    serial = 0
    deadline = 0.0
    recorder = None
    pending = b""
    carry = b""
    gate = None

    def keywords():
        nonlocal gate
        keyword = wake.name(command.get("keyword", wake.SHORT))
        if keyword != wake.SHORT and model.vosk_model_find_word(keyword) < 0:
            raise ValueError("Нет имени в словаре Vosk")
        gate = wake.Gate(mode, command.get("strict", False), keyword)
        engine = vosk.KaldiRecognizer(
            model, 16000, json.dumps(gate.words, ensure_ascii=False)
        )
        engine.SetWords(True)
        return engine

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
            if recorder and not carry:
                fds.append(recorder.stdout)
            timeout = (
                max(0, deadline - time.monotonic())
                if mode in ("hear", "enroll", "probe") or carry
                else None
            )
            available = select.select(fds, [], [], timeout)[0]
            if carry and not available:
                release()
                carry = b""
                continue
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
                if not carry or mode != "hear":
                    release()
                    carry = b""
                gate = None
                utterance = None
                if mode == "quit":
                    return
                if mode in ("pause", "warm"):
                    continue
                if mode not in ("hear", "wake", "barge", "enroll", "probe"):
                    raise ValueError("unknown mode")
                identify = mode == "enroll" or (
                    mode == "hear" and command.get("identify")
                )
                key = mode, identify
                if neural and mode == "hear" and not identify:
                    utterance = ear.Utterance()
                if utterance is None and model is None:
                    import vosk

                    vosk.SetLogLevel(-1)
                    model = vosk.Model("vosk-model-small-ru-0.22")
                if utterance:
                    rec = None
                elif mode in ("wake", "barge", "probe"):
                    rec = keywords()
                else:
                    if key not in recognizers:
                        rec = vosk.KaldiRecognizer(model, 16000)
                        if identify:
                            if speaker is None:
                                speaker = vosk.SpkModel(str(speakers.MODEL))
                            rec.SetSpkModel(speaker)
                        else:
                            rec.SetMaxAlternatives(3)
                        recognizers[key] = rec
                    rec = recognizers[key]
                    rec.Reset()
                if carry:
                    if utterance:
                        complete = utterance.feed(carry)
                    else:
                        rec.AcceptWaveform(carry)
                        complete = False
                    carry = b""
                    deadline = time.monotonic() + (0 if complete else 12)
                    event("listening")
                    continue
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
                deadline = time.monotonic() + (30 if mode == "probe" else 12)
                event("listening")
                continue
            if not recorder:
                continue
            if utterance:
                if available and time.monotonic() < deadline:
                    audio = os.read(recorder.stdout.fileno(), 3200)
                    if audio and not utterance.feed(audio):
                        continue
                    if not audio and recorder.wait() != 0:
                        raise RuntimeError("audio unavailable")
                release()
                pcm = utterance.audio()
                utterance = None
                event("decoding")
                text = neural.decode(pcm) if pcm else ""
                pcm = b""
                mode = "pause"
                event("result", text)
                continue
            if mode == "probe" and (not available or time.monotonic() >= deadline):
                release()
                gate = None
                mode = "pause"
                event("result")
                continue
            if not available or (
                mode in ("hear", "enroll") and time.monotonic() >= deadline
            ):
                result = json.loads(rec.FinalResult())
            else:
                audio = os.read(recorder.stdout.fileno(), 3200)
                if gate:
                    gate.feed(audio)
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
            if gate is not None:
                detected = gate.match(result)
                if mode == "probe":
                    if not audio:
                        raise RuntimeError("audio ended")
                    if detected:
                        event("hit")
                    detected = None
                if not detected:
                    if recorder.poll() is not None:
                        raise RuntimeError("audio ended")
                    rec = keywords()
                    continue
                text, carry = detected
                gate = None
                if carry:
                    deadline = time.monotonic() + 2
            elif (
                mode == "hear"
                and not text
                and time.monotonic() < deadline
                and recorder.poll() is None
            ):
                continue
            if not carry:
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
