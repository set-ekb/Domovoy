"""A cached, original dusk landscape for the NUC display."""

import random, math
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPainterPath,
    QLinearGradient,
    QRadialGradient,
    QPolygonF,
    QPixmap,
    QIcon,
)
from PySide6.QtWidgets import QWidget
from PySide6.QtSvg import QSvgRenderer

paths = {
    "home": "M2 10L12 2L22 10V20Q22 22 20 22H4Q2 22 2 20Z M7 13V16M12 10V19M17 13V16",
    "mic": "M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0ZM5 11v1a7 7 0 0 0 14 0v-1M12 19v3M9 22h6",
    "send": "M12 20V4M5 11l7-7 7 7",
    "timer": "M3 14a9 9 0 1 0 18 0a9 9 0 1 0-18 0M12 14l3-4M9 2h6M12 2v3M19 7l2-2",
    "notes": "M5 3H19Q21 3 21 5V15L15 21H5Q3 21 3 19V5Q3 3 5 3ZM15 21V15H21M7 8H17M7 12H12",
    "chat": "M21 11a9 9 0 0 1-9 9q-2 0-4-1l-6 2 2-6a9 9 0 1 1 17-4M8 10v3M12 8v7M16 10v3",
    "tune": "M3 7h3m6 0h9M3 17h9m6 0h3M6 7a3 3 0 1 0 6 0a3 3 0 1 0-6 0M12 17a3 3 0 1 0 6 0a3 3 0 1 0-6 0",
    "on": "M3 9H7L12 5V19L7 15H3ZM16 8q4 4 0 8M19 4q8 8 0 16",
    "off": "M3 9H7L12 5V19L7 15H3ZM16 9l6 6M16 15l6-6",
    "bell": "M5 16Q6 15 6 9a6 6 0 0 1 12 0q0 6 2 8H4ZM10 20q2 3 4 0",
    "pause": "M8 5V19M16 5V19",
    "resume": "M6 4L19 12L6 20Z",
    "remove": "M6 6L18 18M6 18L18 6",
    "stop": "M5 5H19V19H5Z",
    "plus": "M12 4V20M4 12H20",
    "back": "M20 12H4M11 5L4 12L11 19",
}


def icon(name, color="#f2ebe2"):
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"><path d="{paths[name]}" stroke="{color}" stroke-linejoin="round" stroke-linecap="round" stroke-width="1.9" fill="none"/></svg>'
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    QSvgRenderer(svg.encode()).render(p)
    p.end()
    return QIcon(pix)


def landscape(w, h):
    out = QPixmap(w, h)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, w, h), 24, 24)
    p.setClipPath(clip)
    p.scale(w / 900, h / 260)
    p.setPen(Qt.NoPen)

    def poly(col, *pts):
        p.setBrush(QColor(col))
        p.drawPolygon(QPolygonF([QPointF(*a) for a in pts]))

    def rect(col, x, y, a, b):
        p.fillRect(QRectF(x, y, a, b), QColor(col))

    def glow(x, y, r, c):
        g = QRadialGradient(x, y, r)
        g.setColorAt(0, QColor(c))
        g.setColorAt(1, QColor("#00ffac58"))
        p.fillRect(QRectF(x - r, y - r, r * 2, r * 2), g)

    sky = QLinearGradient(0, 0, 0, 226)
    for t, c in [
        (0, "#222947"),
        (0.31, "#64547a"),
        (0.57, "#d48079"),
        (0.73, "#ffbb74"),
        (1, "#533e56"),
    ]:
        sky.setColorAt(t, QColor(c))
    p.fillRect(0, 0, 900, 260, sky)
    r = random.Random(523)
    for _ in range(100):
        x, y = r.randrange(900), r.randrange(98)
        d = r.uniform(0.25, 1.3)
        p.setBrush(QColor(255, 242, 207, r.randint(65, 216)))
        p.drawEllipse(QPointF(x, y), d, d)
    glow(668, 64, 95, "#72ffbd85")
    p.setBrush(QColor("#ffebc2"))
    p.drawEllipse(QPointF(668, 64), 19 * h / 260 * 900 / w, 19)
    for i in range(16):
        x = r.randrange(405, 905)
        y = r.randrange(92, 142)
        poly("#22ffd2af", (x, y), (x + 60, y - 3), (x + 110, y + 1), (x - 20, y + 1))
    for x, y, base, color in [
        (322, 130, 260, "#856079"),
        (492, 98, 280, "#775571"),
        (774, 88, 210, "#6c506a"),
        (596, 141, 235, "#604861"),
    ]:
        poly(
            color,
            (x - base, y + 130),
            (x - 44, y + 18),
            (x - 24, y + 16),
            (x, y),
            (x + 31, y + 21),
            (x + 55, y + 30),
            (x + base, y + 120),
        )
        poly(
            "#aa727d",
            (x - base, y + 130),
            (x - 44, y + 18),
            (x - 24, y + 16),
            (x, y),
            (x - 18, y + 33),
            (x - 12, y + 30),
            (x - 33, y + 54),
        )

    def tree(x, y, s, c):
        rect(c, x - s * 0.017, y - s, s * 0.034, s)
        for k in range(5):
            v = y - s + k * s * 0.145
            d = s * (0.078 + k * 0.032)
            poly(
                c,
                (x, v),
                (x + d, v + s * 0.31),
                (x + d * 0.35, v + s * 0.28),
                (x, v + s * 0.35),
                (x - d, v + s * 0.325),
            )

    for n, c in enumerate(["#4d415f", "#352e48", "#232239"]):

        def top(x):
            return 173 + 25 * n + 16 * math.sin(x * 0.011 + n) - max(0, x - 765) * 0.25

        poly(c, (0, 280), *[(x, top(x)) for x in range(0, 921, 10)], (920, 280))
        for x in range(0, 930, 6):
            tree(x, top(x) + 6, r.randint(9, 26 + 9 * n), c)
    for x, y, s in [
        (552, 216, 101),
        (600, 222, 79),
        (806, 211, 125),
        (851, 198, 144),
        (873, 205, 94),
        (465, 225, 77),
    ]:
        tree(x, y, s, "#201f31")
    glow(706, 187, 105, "#99ff9440")
    rect("#32202a", 620, 170, 152, 49)
    poly("#533032", (697, 219), (697, 162), (734, 120), (773, 163), (773, 219))
    rect("#322033", 657, 127, 13, 30)
    poly("#1c1929", (597, 173), (635, 124), (737, 118), (700, 174))
    poly(
        "#161723",
        (684, 177),
        (734, 113),
        (788, 173),
        (777, 175),
        (734, 130),
        (697, 177),
    )
    poly("#ed9555", (600, 173), (679, 173), (697, 176), (601, 176))
    for x, y, a, b in [
        (635, 184, 17, 21),
        (661, 184, 20, 21),
        (729, 150, 11, 12),
        (710, 181, 13, 21),
        (733, 181, 21, 36),
        (760, 181, 8, 21),
    ]:
        glow(x + a / 2, y + b / 2, 28, "#abff8029")
        rect("#ffae4d", x, y, a, b)
        rect("#ffe59b", x + 1, y + 1, a - 2, b * 0.5)
        rect("#8a492e", x + a / 2, y, 1.5, b)
        rect("#8a492e", x, y + b * 0.5, a, 1.5)
    poly(
        "#181825",
        (0, 225),
        (382, 217),
        (574, 225),
        (688, 215),
        (782, 217),
        (900, 199),
        (900, 260),
        (0, 260),
    )
    poly(
        "#7e493a",
        (732, 217),
        (750, 217),
        (729, 228),
        (760, 234),
        (690, 260),
        (648, 260),
        (735, 235),
        (713, 228),
    )
    for x, y, s in [
        (593, 245, 89),
        (558, 266, 68),
        (822, 247, 106),
        (898, 256, 208),
        (865, 255, 100),
    ]:
        tree(x, y, s, "#131420")
    shade = QLinearGradient(0, 0, 620, 0)
    shade.setColorAt(0, QColor("#161728"))
    shade.setColorAt(0.40, QColor("#eb1b1b30"))
    shade.setColorAt(1, QColor("#00151927"))
    p.fillRect(0, 0, 900, 260, shade)
    p.end()
    return out


class Landscape(QWidget):
    cached = None

    def paintEvent(self, event):
        if not self.cached or self.cached.size() != self.size():
            self.cached = landscape(self.width(), self.height())
        p = QPainter(self)
        p.drawPixmap(0, 0, self.cached)
        p.end()
