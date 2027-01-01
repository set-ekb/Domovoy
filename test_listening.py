"""End-to-end speech test using generated samples, with no physical mic or speakers."""

import json, os, select, subprocess as sp, tempfile
from pathlib import Path


def test_session():
    base = Path(__file__).resolve().parent
    voice = [str(base / ".venv/bin/python"), str(base / "voice.py")]
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        sound = directory / "sample"
        fake = directory / "pw-record"
        fake.write_text('#!/bin/sh\ncat "$(dirname "$0")/sample"\nexec sleep 25\n')
        fake.chmod(0o700)
        env = dict(
            os.environ, XDG_CONFIG_HOME=tmp, PATH=tmp + os.pathsep + os.environ["PATH"]
        )
        proc = sp.Popen(
            voice + ["--session"], env=env, stdin=sp.PIPE, stdout=sp.PIPE, bufsize=0
        )

        def receive():
            assert select.select([proc.stdout], [], [], 45)[0], "timeout"
            return json.loads(proc.stdout.readline())

        def command(idx, mode, identify=False):
            proc.stdin.write(
                (json.dumps(dict(id=idx, mode=mode, identify=identify)) + "\n").encode()
            )

        try:
            cases = [("wake", "домовой"), ("hear", "который час"), ("barge", "стоп")]
            if (base / ".vectors/vosk-model-spk-0.4").is_dir():
                cases.append(
                    (
                        "enroll",
                        "За окном сегодня хорошая погода и я хочу поговорить с Домовым",
                    )
                )
            for idx, (mode, text) in enumerate(cases):
                speech = sp.check_output(
                    voice + ["--speech", "ru"], input=text.encode()
                )
                sample = sp.check_output(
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
                    input=speech,
                )
                sound.write_bytes(bytes(8000) + sample + bytes(72000))
                command(idx, mode)
                assert receive()["event"] == "listening"
                result = receive()
                if mode == "enroll":
                    assert len(result["sample"]) == 128
                    assert not result["text"]
                    print("Speaker template PASS", flush=True)
                    (directory / "domovoy").mkdir()
                    cfg = directory / "domovoy/speakers.json"
                    cfg.write_text(json.dumps({"Test": result["sample"]}))
                    cfg.chmod(0o600)
                    command(8, "hear", True)
                    assert receive()["event"] == "listening"
                    match = receive()
                    assert match["label"] == "Test" and match["sample"] is None
                    print("Synthetic speaker match PASS", flush=True)
                    continue
                print(mode, result, flush=True)
                assert result["text"] == text
            sound.write_bytes(bytes(96000))
            command(9, "wake")
            assert receive()["event"] == "listening"
            assert not select.select([proc.stdout], [], [], 1)[0]
            command(10, "pause")
        finally:
            proc.stdin.close()
            proc.wait(timeout=6)
            assert proc.returncode == 0


if __name__ == "__main__":
    test_session()
