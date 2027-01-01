"""One transient, cancellable voice turn. The transport never runs desktop commands."""

import json
import os
import re
import select
import signal
import subprocess as sp
import sys
import tempfile
import time
from pathlib import Path

import synth

ROOT = Path(__file__).resolve().parent
# Use the same conventions as the station's Russian sentence grouper.
SHORT = frozenset(
    [
        "г",
        "гг",
        "в",
        "вв",
        "ул",
        "д",
        "кв",
        "корп",
        "стр",
        "рис",
        "им",
        "т",
        "е",
        "п",
        "к",
        "н",
        "э",
        "др",
        "пр",
        "см",
        "напр",
        "проф",
        "акад",
        "св",
        "оз",
        "обл",
        "пос",
        "mr",
        "mrs",
        "ms",
        "dr",
        "st",
        "vs",
        "no",
    ]
)
STOP = re.compile(r"""[.!?…]+[»"”')]*(?=\s+\S)|\n+(?=\S)""")


def boundary(text):
    """Wait for the next token to distinguish decimals, initials and abbreviations."""
    for match in STOP.finditer(text):
        before = text[: match.start()]
        if not before.strip():
            continue
        if match[0].startswith("\n"):
            return match.end()
        if text[match.end() :].lstrip()[0].islower():
            continue
        clause = text[: match.end()]
        if clause.count("«") > clause.count("»"):
            continue
        if match[0] == ".":
            word = re.search(r"(\w+)$", before)
            if word and (
                word[1].lower() in SHORT or len(word[1]) == 1 and word[1].isupper()
            ):
                continue
            if re.fullmatch(r"\s*\d{1,2}", before):
                continue
        return match.end()
    return 0


def check(cancel):
    if cancel.is_set():
        raise InterruptedError


def terminate(proc):
    """All workers, including pw-play, belong to their own process group."""
    if proc is None:
        return
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=0.4)
        except sp.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        except ProcessLookupError:
            proc.wait()
    for pipe in (proc.stdin, proc.stdout):
        if pipe:
            try:
                pipe.close()
            except BrokenPipeError:
                pass


def events(proc, cancel):
    pending = bytearray()
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        check(cancel)
        if not select.select([proc.stdout], [], [], 0.08)[0]:
            continue
        packet = os.read(proc.stdout.fileno(), 65536)
        if not packet:
            return
        pending.extend(packet)
        if len(pending) > 1048576:
            raise ValueError("Oversized stream frame")
        while b"\n" in pending:
            line, _, pending = pending.partition(b"\n")
            check(cancel)
            if line.strip():
                yield json.loads(line)
    raise TimeoutError


def send(proc, method, params, number=None):
    request = {"method": method, "params": params}
    if number is not None:
        request["id"] = number
    proc.stdin.write(json.dumps(request, ensure_ascii=False).encode() + b"\n")
    proc.stdin.flush()


class Answer:
    """Only an item marked final_answer can reach the speaker."""

    def __init__(self, output):
        self.output = output
        self.item = None
        self.text = ""
        self.done = False

    def receive(self, method, params):
        obj = params.get("item", {})
        if self.done:
            return
        if (
            method == "item/started"
            and obj.get("type") == "agentMessage"
            and obj.get("phase") == "final_answer"
        ):
            self.item = obj["id"]
        elif (
            method == "item/agentMessage/delta"
            and self.item
            and params.get("itemId") == self.item
        ):
            self.text += params["delta"]
            if len(self.text) > 32768:
                raise ValueError("Oversized reply")
            self.output(self.text, False)
        elif (
            method == "item/completed"
            and obj.get("type") == "agentMessage"
            and obj.get("phase") == "final_answer"
        ):
            if self.item and obj.get("id") != self.item:
                return
            self.text = obj["text"]
            self.done = True


def chatgpt(prompt, cancel, output):
    """Return None only before submitting the question, for older Codex clients."""
    submitted = False
    with tempfile.TemporaryDirectory(prefix="domovoy-voice-") as folder:
        proc = None
        try:
            proc = sp.Popen(
                [
                    "codex",
                    "app-server",
                    "--listen",
                    "stdio://",
                    "--disable",
                    "apps",
                    "--disable",
                    "shell_tool",
                    "--disable",
                    "unified_exec",
                    "-c",
                    'web_search="disabled"',
                    "-c",
                    "mcp_servers={}",
                ],
                cwd=folder,
                start_new_session=True,
                stdin=sp.PIPE,
                stdout=sp.PIPE,
                stderr=sp.DEVNULL,
            )
            send(
                proc,
                "initialize",
                {
                    "clientInfo": {
                        "name": "domovoy",
                        "title": "Domovoy",
                        "version": "1.0.0",
                    },
                    "capabilities": {"experimentalApi": True},
                },
                1,
            )
            thread = turn = model = None
            answer = Answer(output)
            for event in events(proc, cancel):
                method = event.get("method")
                index = event.get("id")
                data = event.get("result", {})
                pr = event.get("params", {})
                if "error" in event or (method and index is not None):
                    break
                if index == 1:
                    send(proc, "initialized", {})
                    send(
                        proc,
                        "thread/start",
                        {
                            "baseInstructions": "Ты Домовой, русскоязычный голосовой помощник.",
                            "developerInstructions": "Только ответ пользователю. Нет инструментов и доступа к устройствам. Ответь кратко, без разметки.",
                            "environments": [],
                            "selectedCapabilityRoots": [],
                            "ephemeral": True,
                            "isolatedDynamicTools": True,
                            "dynamicTools": [],
                        },
                        2,
                    )
                elif index == 2:
                    thread = data["thread"]["id"]
                    model = data["model"]
                    send(proc, "model/list", {"limit": 100}, 3)
                elif index == 3 and thread and not submitted:
                    effort = next(
                        (
                            m["defaultReasoningEffort"]
                            for m in data["data"]
                            if m["model"] == model
                        ),
                        None,
                    )
                    if not effort:
                        break
                    check(cancel)
                    submitted = True
                    send(
                        proc,
                        "turn/start",
                        {
                            "threadId": thread,
                            "effort": effort,
                            "input": [{"type": "text", "text": prompt}],
                        },
                        4,
                    )
                elif index == 4:
                    turn = data["turn"]["id"]
                elif turn and pr.get("threadId") == thread:
                    if method == "turn/completed" and pr["turn"]["id"] == turn:
                        if pr["turn"]["status"] == "completed" and answer.done:
                            return answer.text.strip()
                        break
                    if pr.get("turnId") == turn:
                        answer.receive(method, pr)
        except InterruptedError:
            raise
        except (
            ValueError,
            OSError,
            TypeError,
            KeyError,
            AttributeError,
            sp.SubprocessError,
        ):
            if submitted:
                raise RuntimeError("ChatGPT прервал ответ.") from None
        finally:
            terminate(proc)
    if submitted:
        raise RuntimeError("ChatGPT не завершил ответ.")
    return None


def gemini_request(prompt):
    import urllib.request

    import services

    cfg = services.gemini_settings()
    if not cfg:
        raise ValueError("Gemini configuration missing")
    req = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + cfg["model"]
        + ":streamGenerateContent?alt=sse",
        headers={"Content-Type": "application/json", "x-goog-api-key": cfg["key"]},
        data=json.dumps(
            {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
        ).encode(),
    )
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), services.NoRedirect
    )
    with opener.open(req, timeout=25) as response:
        for raw in response:
            if len(raw) > 262144:
                raise ValueError
            if not raw.startswith(b"data:"):
                continue
            candidate = json.loads(raw[5:])["candidates"][0]
            text = "".join(
                p.get("text", "")
                for p in candidate.get("content", {}).get("parts", [])
                if not p.get("thought")
            )
            reason = candidate.get("finishReason")
            if reason and reason not in ("STOP", "MAX_TOKENS"):
                raise ValueError
            print(json.dumps({"delta": text, "done": bool(reason)}), flush=True)
            if reason:
                return


def gemini(prompt, cancel, output):
    proc = sp.Popen(
        [sys.executable, "-B", __file__, "--gemini"],
        stdin=sp.PIPE,
        stdout=sp.PIPE,
        stderr=sp.DEVNULL,
        start_new_session=True,
    )
    try:
        check(cancel)
        proc.stdin.write(prompt.encode())
        proc.stdin.close()
        text = ""
        for event in events(proc, cancel):
            text += event["delta"]
            if event["done"] or len(text) >= 3000:
                return text.strip()[:3000]
            output(text, False)
    finally:
        terminate(proc)
    raise RuntimeError("Gemini не завершил ответ.")


class Turn:
    """One generator and one lazily warmed speech worker, with no persistent queue."""

    def __init__(
        self, engine, cancel, announce, progress, *, volume=0.45, enabled=lambda: True
    ):
        self.volume = volume
        self.enabled = enabled
        self.engine = engine
        self.cancel = cancel
        self.announce = announce
        self.progress = progress
        self.proc = None
        self.sent = ""
        self.failed = False
        self.limit = 1500 if engine in ("piper", "rhvoice") else 500

    def close(self):
        terminate(self.proc)
        self.proc = None

    def output(self, text, final):
        check(self.cancel)
        if self.failed or self.proc is None:
            return
        if not self.enabled():
            self.close()
            return
        text = text.lstrip()[: self.limit]
        if not text.startswith(self.sent):
            # A corrected provider response must never rewind and repeat speech.
            self.failed = True
            self.close()
            return
        while True:
            rest = text[len(self.sent) :]
            size = len(rest) if final else boundary(rest)
            if not size:
                return
            phrase = " ".join(rest[:size].split())
            if not phrase:
                return
            check(self.cancel)
            try:
                self.proc.stdin.write(phrase.encode() + b"\n")
                self.proc.stdin.flush()
            except OSError:
                self.failed = True
                self.close()
                return
            first = not self.sent
            self.sent += rest[:size]
            if first:
                self.announce(self.sent)
            elif not final:
                self.progress(self.sent)

    def generate(self, provider, prompt):
        check(self.cancel)
        if provider not in ("ChatGPT", "Gemini"):
            raise ValueError("Неизвестный провайдер")
        exe = str(synth.PIPER) if self.engine == "piper" else sys.executable
        try:
            self.proc = sp.Popen(
                [
                    exe,
                    "-B",
                    str(ROOT / "synth.py"),
                    "--stream",
                    self.engine,
                    str(self.volume),
                ],
                stdin=sp.PIPE,
                stdout=sp.DEVNULL,
                stderr=sp.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            return None
        request = chatgpt if provider == "ChatGPT" else gemini
        text = request(prompt, self.cancel, self.output)
        check(self.cancel)
        if text is None:
            self.close()
            return None
        if not text:
            raise RuntimeError("Пустой ответ")
        self.output(text, True)
        if self.proc:
            try:
                self.proc.stdin.close()
            except BrokenPipeError:
                self.failed = True
        return text

    def wait(self):
        if self.failed or not self.proc:
            return not self.enabled()
        deadline = time.monotonic() + 360
        while self.proc.poll() is None:
            if self.cancel.wait(0.06):
                raise InterruptedError
            if time.monotonic() >= deadline:
                return False
        return self.proc.returncode == 0


if __name__ == "__main__" and sys.argv[1:] == ["--gemini"]:
    gemini_request(sys.stdin.read())
