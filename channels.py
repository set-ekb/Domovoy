"""Explicitly started read-only channels. No playback, notes or desktop command input."""

from datetime import datetime
import json, re, sys, time
import bridge
import services
import weather
import desktop, monitor

TOOLS = {
    "resources": ("Загрузка памяти, диск и температура станции", desktop.status),
    "schedule": (
        "Количество таймеров, будильников и напоминаний без подписей",
        lambda: monitor.totals(bridge.schedule),
    ),
    "evening": (
        "Погода вечером",
        lambda: weather.answer("погода вечером") + " · Open-Meteo",
    ),
    "clock": (
        "Местное время станции",
        lambda: datetime.now(bridge.zone()).strftime("%H:%M"),
    ),
    "weather": (
        "Погода по локальному прогнозу",
        lambda: weather.answer("погода") + " Источник — Open-Meteo.",
    ),
    "tomorrow": (
        "Погода на завтра",
        lambda: weather.answer("погода завтра") + " Источник — Open-Meteo.",
    ),
}


def rpc(request):
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
        return None
    if "id" not in request:
        return None
    reply = {"jsonrpc": "2.0", "id": request["id"]}
    method = request.get("method")
    params = request.get("params", {})
    if method == "initialize":
        reply["result"] = dict(
            protocolVersion="2025-06-18",
            capabilities={"tools": {}},
            serverInfo={"name": "domovoy", "version": "1.0"},
        )
    elif method == "ping":
        reply["result"] = {}
    elif method == "tools/list":
        reply["result"] = {
            "tools": [
                dict(
                    name=k,
                    description=v[0],
                    inputSchema={
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                    annotations={"readOnlyHint": True},
                )
                for k, v in TOOLS.items()
            ]
        }
    elif method == "tools/call":
        if (
            not isinstance(params, dict)
            or not isinstance(params.get("name"), str)
            or params["name"] not in TOOLS
            or params.get("arguments", {}) != {}
        ):
            reply["error"] = {
                "code": -32602,
                "message": "Unknown tool or invalid arguments",
            }
        else:
            reply["result"] = {
                "content": [{"type": "text", "text": TOOLS[params["name"]][1]()}]
            }
    else:
        reply["error"] = {"code": -32601, "message": "Method not found"}
    return reply


def mcp():
    for line in sys.stdin:
        try:
            result = rpc(json.loads(line))
        except ValueError:
            result = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            }
        if result is not None:
            print(json.dumps(result, ensure_ascii=False), flush=True)


def authorized(message, owner):
    return (
        isinstance(owner, int)
        and owner > 0
        and message.get("chat", {}).get("type") == "private"
        and message.get("chat", {}).get("id") == owner
        and message.get("from", {}).get("id") == owner
    )


def telegram():
    cfg = services.private_json("telegram.json")
    token = cfg["token"]
    owner = cfg["owner"]
    if (
        not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{25,}", token)
        or not isinstance(owner, int)
        or owner <= 0
    ):
        raise ValueError("Проверь telegram.json")

    def call(method, **params):
        answer = services.post(
            "https://api.telegram.org/bot" + token + "/" + method, {}, params, 35
        )
        if not answer.get("ok"):
            raise ValueError
        return answer["result"]

    offset = 0
    started = int(time.time())
    while True:
        try:
            for update in call(
                "getUpdates", offset=offset, allowed_updates=["message"], timeout=25
            ):
                offset = update["update_id"] + 1
                msg = update.get("message", {})
                if not authorized(msg, owner) or msg.get("date", 0) < started:
                    continue
                cmd = msg.get("text", "").strip().removeprefix("/")
                if cmd in TOOLS:
                    call("sendMessage", chat_id=owner, text=TOOLS[cmd][1]())
                elif cmd == "start":
                    call(
                        "sendMessage",
                        chat_id=owner,
                        text=" · ".join("/" + name for name in TOOLS),
                    )
        except (OSError, KeyError, ValueError, TypeError):
            time.sleep(15)


if __name__ == "__main__":
    if sys.argv[1:] == ["mcp"]:
        mcp()
    elif sys.argv[1:] == ["telegram"]:
        telegram()
    else:
        sys.exit("channels.py mcp | telegram")
