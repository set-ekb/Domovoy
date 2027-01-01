"""Local desktop commands and subject-specific, read-only Omarchy documentation."""

import json
from pathlib import Path
import re
import shutil
import subprocess as sp

SKILLS = Path("/usr/share/omarchy/default/agents/skills")
TOPICS = [
    (
        "omarchy-contribute",
        "разработка Omarchy",
        r"contribut|баг.репорт|сообщить об ошибке|пул.реквест|внести вклад",
    ),
    (
        "omarchy-diagnose-crash",
        "диагностика сбоев",
        r"crash|сбо[ийя]|вылет|упал[ао]?\b|падает|краш",
    ),
    (
        "omarchy-make-app",
        "создание приложений",
        r"make.app|(?:созда|писа|дела|разработ).{0,28}приложен",
    ),
    (
        "omarchy-make-game",
        "создание игр",
        r"make.game|game vibes|(?:созда|писа|дела|разработ).{0,28}игр",
    ),
    ("omarchy-make-plugin", "плагины", r"плагин|plugin"),
    (
        "omarchy-make-theme",
        "создание тем",
        r"make.theme|(?:созда|писа|дела|разработ).{0,28}тем[уы]",
    ),
]
GUIDES = [
    ("capture", r"скриншот|снимок экрана|запис[аь].{0,5}экран|ocr"),
    ("hooks", r"хук|hook|событи[ея] системы"),
    (
        "hyprland",
        r"hyprland|хипрл|монитор|окн[оа]|клавиш|раскладк|мыш[ьи]|тачпад|гипрл|масштаб",
    ),
    ("shell", r"панел|блокировк|виджет|заставк|док-панел"),
    ("theming", r"обо[ие]|тем[уаы]\b|шрифт|иконк"),
    ("apps", r"установ|приложен|программ|браузер"),
    (
        "system",
        r"звук|громкост|блюту[сз]|bluetooth|wi.?fi|вайфай|обнов|язык|питани|часовой пояс|сеть|аудио",
    ),
]
SECTIONS = [
    (r"монитор|масштаб", "Display/Monitors"),
    (r"раскладк|мыш|тачпад", "Keyboard, Mouse"),
    (r"обнов", "Updates"),
    (r"блюту|bluetooth|звук|аудио|wi.?fi|вайфай", "Network, Bluetooth"),
    (r"часовой|язык", "Language"),
    (r"блокировк|заставк", "Idle and Lock"),
    (r"установ", "Installing"),
    (r"шрифт", "Fonts"),
    (r"запис", "Screen Recording"),
]
POWER = {
    "выключи компьютер": "shutdown",
    "перезагрузи компьютер": "reboot",
    "выключи мини пк": "shutdown",
    "перезагрузи мини пк": "reboot",
}
POWER_LABELS = {"shutdown": "Выключить", "reboot": "Перезагрузить"}
LAUNCH = {
    "открой браузер": "browser",
    "открой терминал": "terminal",
    "открой файлы": "files",
    "открой файловый менеджер": "files",
    "открой руководство омарчи": "manual",
}
SINK = "@DEFAULT_AUDIO_SINK@"


def normalize(text):
    return (
        re.sub(r"^домовой[ ,.!]+", "", text.lower().strip())
        .strip(" .?!")
        .replace("ё", "е")
    )


def reference(text):
    s = normalize(text)
    for folder, _, pattern in TOPICS:
        if folder in s or re.search(pattern, s):
            path = SKILLS / folder / "SKILL.md"
            break
    else:
        guide = next((name for name, p in GUIDES if re.search(p, s)), None)
        if not (
            re.search(r"omarchy|омарч|hyprland", s)
            or (guide and re.match(r"как |где |почему |объясни |подскажи ", s))
        ):
            return ""
        path = SKILLS / "omarchy" / (guide + ".md" if guide else "SKILL.md")
    try:
        doc = path.read_text()
    except (OSError, ValueError):
        return ""
    for pattern, heading in SECTIONS:
        if re.search(pattern, s) and "## " + heading in doc:
            doc = doc[doc.index("## " + heading) :]
            break
    return f"{path.parent.name}/{path.name}\n" + doc[:4800]


def skills():
    names = [
        label
        for folder, label in [("omarchy", "система"), *((f, n) for f, n, _ in TOPICS)]
        if (SKILLS / folder / "SKILL.md").is_file()
    ]
    return (
        f"Справка Omarchy ({len(names)}) — " + ", ".join(names) + "."
        if names
        else "Справка Omarchy не установлена."
    )


def status():
    mem = {
        k: int(v.split()[0])
        for k, v in (
            line.split(":", 1)
            for line in Path("/proc/meminfo").read_text().splitlines()
        )
    }
    facts = [
        f"Свободно {mem['MemAvailable'] / 2**20:.1f} из {mem['MemTotal'] / 2**20:.1f} ГБ памяти и {shutil.disk_usage(Path.home()).free / 2**30:.1f} ГБ на диске."
    ]
    for name in Path("/sys/class/hwmon").glob("hwmon*/name"):
        if name.read_text().strip() == "coretemp":
            values = [
                int(p.read_text()) / 1000 for p in name.parent.glob("temp*_input")
            ]
            if values:
                facts.append(f"Самое горячее ядро — {max(values):.0f} °C.")
            break
    limit = Path("/sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq")
    if limit.is_file():
        facts.append(f"Лимит частоты — {int(limit.read_text()) / 1e6:.2f} ГГц.")
    return re.sub(r"(?<=\d)\.(?=\d)", ",", " ".join(facts))


def run(*args):
    return sp.check_output(list(args), timeout=4, text=True, stderr=sp.DEVNULL).strip()


def dispatch(*args):
    sp.Popen(
        list(args),
        stdin=sp.DEVNULL,
        stdout=sp.DEVNULL,
        stderr=sp.DEVNULL,
        start_new_session=True,
    )


def power(action):
    if action not in POWER_LABELS:
        raise ValueError("Неизвестное действие")
    dispatch("omarchy", "system", action)


def spoken_number(text):
    units = "ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать".split()
    tens = "двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split()
    words = text.split()
    if len(words) == 1 and words[0] in units + ["сто"]:
        number = 100 if words[0] == "сто" else units.index(words[0])
    elif (
        len(words) in (1, 2)
        and words[0] in tens
        and (len(words) == 1 or words[1] in units[1:10])
    ):
        number = (
            20
            + 10 * tens.index(words[0])
            + (units.index(words[1]) if len(words) == 2 else 0)
        )
    else:
        return None
    return number


def volume(s):
    change = {
        "громче": "5%+",
        "добавь громкости": "5%+",
        "сделай погромче": "5%+",
        "тише": "5%-",
        "убавь громкость": "5%-",
        "сделай потише": "5%-",
    }
    level = re.fullmatch(
        r"(?:поставь |установи )?громкость (?:на )?(\d{1,3})(?:%| процент(?:ов|а)?)?", s
    )
    spoken = re.fullmatch(
        r"(?:поставь |установи )?громкость (?:на )?([а-я ]+?)(?: процент(?:ов|а)?)?", s
    )
    if spoken:
        number = spoken_number(spoken[1])
        if number is None:
            return "Назови громкость от нуля до ста."
        return volume(f"громкость {number}")
    if level and int(level[1]) > 100:
        return "Доступна громкость от 0 до 100 процентов."
    if level or s in change:
        run(
            "wpctl",
            "set-volume",
            "--limit",
            "1.0",
            SINK,
            level[1] + "%" if level else change[s],
        )
    elif s in ("выключи звук", "включи звук"):
        run("wpctl", "set-mute", SINK, "1" if s == "выключи звук" else "0")
    elif s not in ("громкость", "какая громкость", "какая сейчас громкость"):
        return None
    raw = run("wpctl", "get-volume", SINK)
    value = float(raw.split()[1].replace(",", "."))
    return f"Громкость {round(value * 100)}%." + (
        " Звук выключен." if "MUTED" in raw else ""
    )


def layout(lang):
    def keyboard():
        return next(
            k
            for k in json.loads(run("hyprctl", "devices", "-j"))["keyboards"]
            if k.get("main")
        )

    choices = keyboard()["layout"].split(",")
    if lang not in choices:
        return "Такой раскладки нет в настройках клавиатуры."
    run("hyprctl", "switchxkblayout", "all", str(choices.index(lang)))
    return "Раскладка — " + keyboard()["active_keymap"] + "."


def handle(s):
    if s in POWER:
        return "Для этого нужно подтверждение на экране."
    if s in ("навыки системы", "навыки омарчи", "навыки omarchy"):
        return skills()
    try:
        if s in (
            "статус системы",
            "состояние системы",
            "температура процессора",
            "сколько свободной памяти",
            "состояние компьютера",
        ):
            return status()
        pages = {
            "открой ютуб": "https://www.youtube.com/",
            "открой youtube": "https://www.youtube.com/",
            "открой яндекс музыку": "https://music.yandex.ru/",
        }
        if s in pages:
            dispatch("omarchy", "launch", "browser", pages[s])
            return "Передал ссылку браузеру."
        if s in LAUNCH:
            dispatch("omarchy", "launch", LAUNCH[s])
            return "Запрос на запуск отправлен."
        if s == "переключи аудиовыход":
            run("omarchy", "audio", "output", "switch")
            return "Переключил аудиовыход."
        m = re.fullmatch(
            r"(?:(?:переключи|смени|поставь|включи) (?:на )?)?(?:русск|английск)(?:ую|ая) раскладк[ау]",
            s,
        )
        if m or re.fullmatch(
            r"(?:переключи|смени|поставь) раскладку на (?:русскую|английскую)", s
        ):
            return layout("ru" if "русск" in s else "us")
        return volume(s)
    except (
        sp.SubprocessError,
        OSError,
        ValueError,
        KeyError,
        IndexError,
        StopIteration,
    ):
        return "Не удалось проверить результат. Проверь подключение к сеансу Omarchy."
