"""Open-Meteo cache for the panel. Only the user timer makes network requests."""

import json, os, tempfile, time, urllib.parse, urllib.request
import math
from pathlib import Path
from datetime import datetime, timedelta
import re
from typing import NamedTuple
from zoneinfo import ZoneInfo

DIR = (
    Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    / "domovoy-weather"
)
CACHE = DIR / "forecast.json"
CODES = {
    0: "Ясно",
    1: "Малооблачно",
    2: "Облачно",
    3: "Пасмурно",
    45: "Туман",
    48: "Туман с инеем",
    51: "Морось",
    53: "Морось",
    55: "Сильная морось",
    56: "Ледяная морось",
    57: "Ледяная морось",
    61: "Слабый дождь",
    63: "Дождь",
    65: "Сильный дождь",
    66: "Ледяной дождь",
    67: "Ледяной дождь",
    71: "Слабый снег",
    73: "Снег",
    75: "Снегопад",
    77: "Снежная крупа",
    80: "Ливень",
    81: "Ливень",
    82: "Сильный ливень",
    85: "Снегопад",
    86: "Сильный снег",
    95: "Гроза",
    96: "Гроза с градом",
    99: "Гроза с градом",
}


def degrees(n):
    number = math.floor(abs(n) + 0.5)
    return ("−" if n < 0 and number else "") + f"{number}°"


def hh(ts, tz):
    return datetime.fromtimestamp(ts, tz).strftime("%H:%M")


def get():
    params = json.loads((DIR / "city.json").read_text())
    zone = str(ZoneInfo(params["timezone"]))
    query = dict(
        latitude=float(params["latitude"]),
        longitude=float(params["longitude"]),
        timezone=zone,
        current="temperature_2m,apparent_temperature,is_day,weather_code,wind_speed_10m,cloud_cover,snow_depth,relative_humidity_2m",
        hourly="temperature_2m,weather_code,precipitation_probability",
        daily="sunrise,sunset,temperature_2m_min,temperature_2m_max,weather_code",
        forecast_days=7,
        wind_speed_unit="ms",
        timeformat="unixtime",
    )
    with urllib.request.urlopen(
        "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(query),
        timeout=12,
    ) as resp:
        doc = json.loads(resp.read(200000))
    doc.update(city=params["city"], timezone=zone)
    validate(doc)
    if abs(doc["current"]["time"] - time.time()) > 3600:
        raise ValueError("Old weather response")
    with tempfile.NamedTemporaryFile("w", dir=DIR, delete=False) as f:
        json.dump(doc, f, ensure_ascii=False)
    os.replace(f.name, CACHE)


def validate(doc):
    ZoneInfo(doc["timezone"])
    for group, fields, n in [
        (
            "current",
            [
                "time",
                "temperature_2m",
                "weather_code",
                "apparent_temperature",
                "wind_speed_10m",
                "relative_humidity_2m",
            ],
            1,
        ),
        (
            "daily",
            [
                "time",
                "temperature_2m_min",
                "temperature_2m_max",
                "weather_code",
                "sunrise",
                "sunset",
            ],
            7,
        ),
        ("hourly", ["time", "temperature_2m", "weather_code"], 24),
    ]:
        for k in fields:
            v = doc[group][k]
            seq = [v] if group == "current" else v
            if (
                not isinstance(seq, list)
                or len(seq) < n
                or any(
                    not isinstance(num, (float, int)) or not math.isfinite(num)
                    for num in seq
                )
            ):
                raise ValueError(k)
            if group != "current" and len(seq) != len(doc[group]["time"]):
                raise ValueError(k)
            if k in ("time", "sunrise", "sunset") and any(
                not 0 < num < 1e11 for num in seq
            ):
                raise ValueError(k)
    for field in ("cloud_cover", "snow_depth"):
        v = doc["current"].get(field)
        if v is not None and (not isinstance(v, (float, int)) or not math.isfinite(v)):
            raise ValueError(field)
    if not isinstance(doc["city"], str):
        raise ValueError("city")


def read():
    try:
        data = json.loads(CACHE.read_text())
        validate(data)
        return data
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return None


def condition(data, now):
    if not data or not -300 <= now - data["current"]["time"] <= 10800:
        return ("unknown", "none", False, 0)
    c = data["current"]
    d = data["daily"]
    code = c["weather_code"]
    i = max((i for i, t in enumerate(d["time"]) if t <= now), default=0)
    rise, setting = d["sunrise"][i], d["sunset"][i]
    phase = "day" if rise <= now < setting else "night"
    if min(abs(now - rise), abs(now - setting)) < 1500:
        phase = "dusk"
    if code in (71, 73, 75, 77, 85, 86):
        kind = "snow"
    elif code >= 95:
        kind = "storm"
    elif 51 <= code <= 82:
        kind = "rain"
    elif code in (45, 48):
        kind = "fog"
    elif code in (1, 2, 3):
        kind = "cloud"
    else:
        kind = "clear"
    return (
        phase,
        kind,
        (c.get("snow_depth") or 0) >= 0.005,
        min(5, max(0, int(c.get("cloud_cover") or 0) // 20)),
    )


DAYS = ("сегодня", "завтра", "послезавтра")
PERIODS = {"утром": 9, "днём": 14, "вечером": 19, "ночью": 23}


class Forecast(NamedTuple):
    day: int = 0
    period: str = ""


def request(text, previous=None):
    """Return only a day and period, never the user's words."""
    text = text.replace("днем", "днём")
    if text in (
        "погода",
        "какая погода",
        "какая погода на улице",
        "какая сейчас погода",
        "какая погода сейчас",
        "что на улице",
        "сколько градусов",
    ):
        return Forecast()
    explicit = re.fullmatch(
        r"(?:какая (?:будет )?погода|погода|прогноз погоды) (?:на )?(.+)|какая (.+?) (?:будет )?погода",
        text,
    )
    if explicit:
        when = explicit[1] or explicit[2]
        default_day = 0
    elif isinstance(previous, Forecast):
        when = text.removeprefix("а ")
        default_day = previous.day
        if when in ("сейчас", "теперь"):
            return Forecast()
    else:
        return None
    if when in PERIODS:
        return Forecast(default_day, when)
    day, _, period = when.partition(" ")
    if day in DAYS and (not period or period in PERIODS):
        return Forecast(DAYS.index(day), period)
    return None


def answer(text):
    query = request(text)
    if query is not None:
        return forecast(query)


def forecast(query):
    doc = read()
    now = time.time()
    if condition(doc, now)[0] == "unknown":
        return "Свежей погоды пока нет."
    c = doc["current"]
    tz = ZoneInfo(doc["timezone"])
    target = datetime.fromtimestamp(now, tz).date() + timedelta(days=query.day)
    day = DAYS[query.day].capitalize()
    if query.period:
        h = doc["hourly"]
        hour = PERIODS[query.period]
        for i, stamp in enumerate(h["time"]):
            local = datetime.fromtimestamp(stamp, tz)
            if local.date() == target and local.hour == hour:
                if stamp + 3600 <= now:
                    return f"Сегодня {hour}:00 уже прошло. Спросите о погоде на завтра."
                rain = h.get("precipitation_probability")
                chance = ""
                if (
                    isinstance(rain, list)
                    and i < len(rain)
                    and isinstance(rain[i], (int, float))
                    and 0 <= rain[i] <= 100
                ):
                    chance = f" Вероятность осадков {round(rain[i])}%."
                return f"{day} в {hh(stamp, tz)} — {CODES.get(h['weather_code'][i], 'прогноз')}, {degrees(h['temperature_2m'][i])}.{chance}"
        return "На этот час прогноза пока нет."
    if query.day:
        d = doc["daily"]
        for i, stamp in enumerate(d["time"]):
            if datetime.fromtimestamp(stamp, tz).date() == target:
                return f"{day} — {CODES.get(d['weather_code'][i], 'прогноз')}, от {degrees(d['temperature_2m_min'][i])} до {degrees(d['temperature_2m_max'][i])}."
        return f"Нет прогноза на {day.lower()}."
    wind = f"{c['wind_speed_10m']:.1f}".replace(".", ",")
    return f"{doc['city']}, на {hh(c['time'], tz)}. {CODES.get(c['weather_code'], '')}, {degrees(c['temperature_2m'])}, ощущается как {degrees(c['apparent_temperature'])}. Ветер {wind} м/с."


if __name__ == "__main__":
    get()
