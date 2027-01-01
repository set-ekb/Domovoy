"""Opt-in local voice labels. Never use a match for authentication or permissions."""

import json, math, os, re, tempfile
from pathlib import Path

MODEL = Path(__file__).resolve().parent / ".vectors/vosk-model-spk-0.4"
FILE = (
    Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    / "domovoy/speakers.json"
)


def valid(v):
    return (
        isinstance(v, list)
        and len(v) == 128
        and all(
            isinstance(x, (int, float)) and math.isfinite(x) and abs(x) < 1e5 for x in v
        )
        and sum(x * x for x in v) > 0
    )


def load():
    try:
        if (
            FILE.is_symlink()
            or FILE.stat().st_mode & 0o077
            or FILE.stat().st_size > 65536
        ):
            return {}
        data = json.loads(FILE.read_text())
        if not isinstance(data, dict):
            return {}
        return {
            k: v
            for k, v in data.items()
            if re.fullmatch(r"[\w -]{1,24}", k) and valid(v)
        }
    except (OSError, ValueError, TypeError):
        return {}


def store(name, vector):
    saved = load()
    if vector is None:
        saved.pop(name, None)
    else:
        if (
            not re.fullmatch(r"[\w -]{1,24}", name)
            or not valid(vector)
            or len(saved) >= 12
            or name in saved
        ):
            raise ValueError(
                "Нужны новое имя, качественный образец и не более 12 профилей."
            )
        saved[name] = vector
    FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=FILE.parent, delete=False) as f:
        json.dump(saved, f, ensure_ascii=False)
    os.replace(f.name, FILE)


def identify(sample):
    if not valid(sample):
        return ""
    norm = math.sqrt(sum(x * x for x in sample))
    scores = sorted(
        [
            (
                sum(x * y for x, y in zip(sample, v))
                / norm
                / math.sqrt(sum(x * x for x in v)),
                name,
            )
            for name, v in load().items()
        ],
        reverse=True,
    )
    if (
        scores
        and scores[0][0] >= 0.65
        and (len(scores) == 1 or scores[0][0] - scores[1][0] > 0.12)
    ):
        return scores[0][1]
    return ""
