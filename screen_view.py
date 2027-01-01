"""Local preview. Only an explicit click can forward the selected pixels."""

from PySide6.QtCore import Qt, QBuffer, QIODevice, QRect
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QRubberBand,
    QHBoxLayout,
    QVBoxLayout,
)
import vision


class Frame(QLabel):
    def __init__(self, source):
        super().__init__()
        self.source = source
        self.band = QRubberBand(QRubberBand.Rectangle, self)
        self.origin = None
        self.setCursor(Qt.CrossCursor)
        self.setToolTip("Выдели нужную область мышью")
        self.select(source.rect())

    def select(self, rect):
        self.area = rect.intersected(self.source.rect())
        image = self.source.copy(self.area).scaled(
            710, 365, Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        self.setPixmap(QPixmap.fromImage(image))
        self.setFixedSize(image.size())
        self.setAccessibleName(
            f"Выбрано {self.area.width()} на {self.area.height()} пикселей"
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.origin = event.position().toPoint()
            self.band.setGeometry(QRect(self.origin, self.origin))
            self.band.show()

    def mouseMoveEvent(self, event):
        if self.origin is not None:
            self.band.setGeometry(
                QRect(self.origin, event.position().toPoint())
                .normalized()
                .intersected(self.rect())
            )

    def mouseReleaseEvent(self, event):
        if self.origin is None or event.button() != Qt.LeftButton:
            return
        self.mouseMoveEvent(event)
        self.origin = None
        rect = self.band.geometry()
        self.band.hide()
        if min(rect.width(), rect.height()) < 8:
            return
        sx, sy = self.area.width() / self.width(), self.area.height() / self.height()
        self.select(
            QRect(
                self.area.x() + round(rect.x() * sx),
                self.area.y() + round(rect.y() * sy),
                round(rect.width() * sx),
                round(rect.height() * sy),
            )
        )

    def png(self):
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        if not self.source.copy(self.area).save(buf, "PNG"):
            raise OSError()
        return bytes(buf.data())


class Preview(QDialog):
    def __init__(self, parent, data, text, provider, cloud):
        super().__init__(parent)
        self.setWindowTitle("Домовой · снимок экрана")
        self.setObjectName("screenshot")
        image = QImage.fromData(data, "PNG")
        if image.isNull():
            raise ValueError("Снимок недоступен")
        self.frame = Frame(image)
        self.result_frame = None
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(18, 18, 18, 18)
        self.setFixedWidth(750)
        title = QLabel("Снимок экрана   ·   Выдели область мышью")
        title.setStyleSheet("color:#ffb781;font-size:22px;font-weight:700")
        layout.addWidget(title)
        layout.addWidget(self.frame, 1, Qt.AlignCenter)
        regions = QHBoxLayout()
        layout.addLayout(regions)

        def add(row, name, fn):
            btn = QPushButton(name)
            btn.setAutoDefault(False)
            btn.clicked.connect(lambda _=False: fn())
            row.addWidget(btn)
            return btn

        half = image.width() // 2
        add(regions, "Весь экран", lambda: self.frame.select(image.rect()))
        add(
            regions,
            "Слева",
            lambda: self.frame.select(QRect(0, 0, half, image.height())),
        )
        add(
            regions,
            "Справа",
            lambda: self.frame.select(
                QRect(half, 0, image.width() - half, image.height())
            ),
        )
        self.input = QLineEdit(text)
        self.input.setMaxLength(600)
        self.input.setAccessibleName("Вопрос о снимке")
        self.input.setPlaceholderText(vision.DEFAULT)
        self.input.setVisible(cloud)
        layout.addWidget(self.input)
        self.status = QLabel(
            (
                f"{provider} получит только видимую область и вопрос после нажатия кнопки. Скрой личные данные."
                if cloud
                else "Облако выключено. Можно сохранить снимок на компьютере."
            )
        )
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color:#cbd2de;font-size:16px")
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        cancel = add(controls, "Закрыть", self.reject)
        self.save_button = add(controls, "Сохранить PNG", self.save)
        self.send = add(controls, f"Спросить {provider}", self.confirm)
        self.send.setObjectName("primary")
        self.send.setEnabled(cloud)
        self.send.setVisible(cloud)
        cancel.setFocus()

    def confirm(self):
        if not self.send.isEnabled():
            return
        try:
            self.result_frame = (
                self.input.text().strip() or vision.DEFAULT,
                self.frame.png(),
            )
        except OSError:
            self.status.setText("Не удалось подготовить снимок.")
            return
        self.accept()

    def save(self):
        try:
            path = vision.save(self.frame.png())
            self.status.setText(f"Сохранено на этом компьютере — {path}")
        except OSError:
            self.status.setText(
                "Не удалось сохранить снимок. Проверь папку для снимков."
            )
