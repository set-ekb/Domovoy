"""Optional offline Russian speech. Playback is always explicit, PCM stays in memory."""

import io, json, os, re, subprocess as sp, sys, wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / ".speech"
PIPER = DATA / "piper/bin/python"
MODEL = DATA / "vits-piper-ru_RU-dmitri-medium/ru_RU-dmitri-medium.onnx"
RH = DATA / "rhvoice/usr"
NATURAL = "Дмитрий · Piper"
FAST = "Александр · RHVoice"


def voices():
    out = {}
    if PIPER.is_file() and MODEL.is_file() and Path(str(MODEL) + ".json").is_file():
        out[NATURAL] = "piper"
    if (RH / "bin/RHVoice-test").is_file() and (
        RH / "share/RHVoice/voices/aleksandr-hq/voice.info"
    ).is_file():
        out[FAST] = "rhvoice"
    return out


def form(n, one, few, many):
    if 11 <= n % 100 <= 14:
        return many
    return one if n % 10 == 1 else few if n % 10 in (2, 3, 4) else many


def normal(text):
    def temperature(m):
        minus = "минус " if m[1] else ""
        return minus + m[2] + " " + form(int(m[2]), "градус", "градуса", "градусов")

    def wind(m):
        n = m[1]
        unit = "метра" if "," in n else form(int(n), "метр", "метра", "метров")
        return f"{n} {unit} в секунду"

    text = re.sub(r"(?<![\d.,])([−-]?)(\d{1,3})°(?:[CС]\b)?", temperature, text)
    text = re.sub(r"(?<![\d.,])(\d{1,3}(?:,\d+)?)\s*м/с\b", wind, text)
    text = re.sub(
        r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)",
        lambda m: (
            f"{int(m[1])} ровно"
            if m[2] == "00"
            else f"{int(m[1])} ноль {int(m[2])}"
            if m[2][0] == "0"
            else f"{int(m[1])} {m[2]}"
        ),
        text,
    )
    return " ".join(text.split())


def parts(text):
    if len(text) <= 90:
        return [text]
    # Text is never exposed through argv. Older installations may lack the helper.
    binary = ROOT / "scheduler/target/release/domovoy-schedule"
    try:
        result = json.loads(
            sp.check_output(
                [str(binary), "--split-speech"],
                input=text.encode(),
                timeout=3,
                stderr=sp.DEVNULL,
                env={"LANG": "C.UTF-8"},
            )
        )
        if (
            isinstance(result, list)
            and all(isinstance(p, str) for p in result)
            and " ".join(" ".join(result).split()) == " ".join(text.split())
        ):
            return result
    except (ValueError, OSError, sp.SubprocessError):
        pass
    return [text]


def piper(text):
    yield from piper_stream(parts(text))


def piper_stream(sentences):
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["OMP_NUM_THREADS"] = "1"
    import onnxruntime as ort
    from piper_tts import PiperVoice, PiperConfig, SynthesisConfig

    ort.disable_telemetry_events()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
    voice = PiperVoice(
        session=ort.InferenceSession(
            str(MODEL), sess_options=opts, providers=["CPUExecutionProvider"]
        ),
        config=PiperConfig.from_dict(
            json.loads(Path(str(MODEL) + ".json").read_bytes())
        ),
    )
    config = SynthesisConfig(
        length_scale=1.08, noise_scale=0.45, noise_w_scale=0.5, volume=0.82
    )
    for part in sentences:
        for chunk in voice.synthesize(normal(part), syn_config=config):
            yield chunk.sample_rate, chunk.audio_int16_bytes


def alexander(text):
    for part in parts(text):
        yield from rh_chunk(part)


def rh_chunk(text):
    env = dict(
        os.environ,
        RHVOICE_DATA_PATH=str(RH / "share/RHVoice"),
        LD_LIBRARY_PATH=str(RH / "lib"),
    )
    data = sp.check_output(
        [
            str(RH / "bin/RHVoice-test"),
            "-p",
            "Aleksandr-hq",
            "-r",
            "-16",
            "-o",
            "/dev/stdout",
        ],
        env=env,
        input=normal(text).encode(),
        timeout=40,
    )
    with wave.open(io.BytesIO(data)) as stream:
        if stream.getnchannels() != 1 or stream.getsampwidth() != 2:
            raise ValueError("RHVoice sample format")
        yield stream.getframerate(), stream.readframes(stream.getframerate() * 90)


def play(rate, pcm, volume=0.45):
    sp.run(
        [
            "pw-play",
            "--raw",
            f"--rate={rate}",
            "--channels=1",
            "--format=s16",
            f"--volume={volume}",
            "-",
        ],
        input=pcm,
        check=True,
        timeout=95,
    )


def streamed(engine, lines):
    if engine == "piper":
        yield from piper_stream(lines)
        return
    for line in lines:
        if engine == "rhvoice":
            yield from rh_chunk(line)
        else:
            pcm = sp.check_output(
                [
                    str(ROOT / ".venv/bin/python"),
                    "-B",
                    str(ROOT / "voice.py"),
                    "--speech",
                    engine,
                ],
                input=normal(line).encode(),
                timeout=15,
                stderr=sp.DEVNULL,
            )
            yield 22050, pcm


def run(args):
    if len(args) not in (2, 3):
        raise SystemExit(2)
    mode, engine = args[:2]
    volume = float(args[2]) if len(args) == 3 else 0.45
    if not 0 < volume <= 0.45:
        raise SystemExit(2)
    if mode == "--stream" and engine in ("piper", "rhvoice", "ru", "ru+m3", "ru+f3"):
        chunks = streamed(engine, (line.strip() for line in sys.stdin if line.strip()))
    elif mode in ("--play", "--pcm") and engine in ("rhvoice", "piper"):
        text = sys.stdin.read(1500)
        chunks = piper(text) if engine == "piper" else alexander(text)
    else:
        raise SystemExit(2)
    # Generate the next sentence while playing the previous one.
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=1) as pool:
        previous = None
        found = False
        for rate, data in chunks:
            if not data:
                continue
            found = True
            if args[0] == "--pcm":
                sys.stdout.buffer.write(data)
                continue
            if previous:
                previous.result()
            previous = pool.submit(play, rate, data, volume)
        if previous:
            previous.result()
        if not found:
            raise ValueError("Синтезатор вернул тишину")


if __name__ == "__main__":
    run(sys.argv[1:])
