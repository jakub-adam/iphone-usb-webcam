"""The PC app: a small dark window with the iPhone's live picture.

Run it with:  py pc\\webcam.py
"""

import argparse
import ctypes
import sys
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, QSizeF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtMultimedia import QVideoFrame, QVideoFrameFormat
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedLayout,
    QSystemTrayIcon,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from filters import GALLERY, Sticker, example
from microphone import CABLE_PAGE
from receiver import Receiver, now_us

ICON = Path(__file__).parent / "assets" / "icon.ico"
APP_ID = "jakub-adam.iphone-usb-webcam"

STYLE = """
QWidget { background: #0b0d12; color: #e9edf5; font-family: "Segoe UI"; font-size: 14px; }
#status { font-size: 15px; font-weight: 600; padding: 7px 14px; border-radius: 15px;
          background: #14203a; color: #8cb4ff; }
#status[connected="true"] { background: #0047ab; color: white; }
#empty { background: #12151c; color: #a4adbd; font-size: 17px; }
#number { font-size: 22px; font-weight: 600; }
#caption { color: #a4adbd; font-size: 13px; }
QPushButton { background: #1a2130; border: 1px solid #2c3950; border-radius: 8px; padding: 7px 14px; }
QPushButton:hover { background: #22304a; }
QPushButton:focus { border-color: #8cb4ff; }
QPushButton:checked { background: #0047ab; border-color: #0047ab; color: white; }
QPushButton:checked:focus { border-color: #8cb4ff; }
QPushButton:disabled { color: #6d7688; }
QPushButton:checked:disabled { background: #14203a; border-color: #2c3950; }
QToolButton { background: #12151c; border: 1px solid transparent; border-radius: 8px; padding: 6px 2px; font-size: 12px; }
QToolButton:hover { background: #22304a; }
QToolButton:focus { border-color: #8cb4ff; }
QToolButton:checked { background: #0047ab; color: white; }
QScrollArea { border: none; }
QProgressBar { background: #1a2130; border: none; border-radius: 4px; }
QProgressBar::chunk { background: #8cb4ff; border-radius: 4px; }
QScrollBar:vertical { background: transparent; width: 10px; }
QScrollBar::handle:vertical { background: #2c3950; border-radius: 4px; min-height: 40px; margin: 0 1px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QSlider::groove:horizontal { height: 4px; border-radius: 2px; background: #2c3950; }
QSlider::handle:horizontal { width: 18px; margin: -7px 0; border-radius: 9px; background: #8cb4ff; }
QSlider::handle:horizontal:focus { background: white; }
QSlider::handle:horizontal:disabled { background: #2c3950; }
"""

HEAT = {"nominal": "Normal", "fair": "Warm", "serious": "Hot", "critical": "Too hot"}


def to_qt(frame) -> QVideoFrame:
    """Copies a decoded NV12 picture into a frame that Qt can draw."""
    layout = QVideoFrameFormat(QSize(frame.width, frame.height), QVideoFrameFormat.PixelFormat.Format_NV12)
    layout.setColorSpace(QVideoFrameFormat.ColorSpace.ColorSpace_BT709)
    layout.setColorTransfer(QVideoFrameFormat.ColorTransfer.ColorTransfer_BT709)
    layout.setColorRange(QVideoFrameFormat.ColorRange.ColorRange_Video)
    picture = QVideoFrame(layout)
    if not picture.map(QVideoFrame.MapMode.WriteOnly):
        return picture
    try:
        for index, plane in enumerate(frame.planes):
            rows = plane.height
            source = np.frombuffer(plane, np.uint8).reshape(-1, plane.line_size)
            stride = picture.bytesPerLine(index)
            target = np.frombuffer(picture.bits(index), np.uint8).reshape(-1, stride)
            width = min(frame.width, stride, plane.line_size)
            target[:rows, :width] = source[:rows, :width]
    finally:
        picture.unmap()
    return picture


class Number(QWidget):
    """A value with a small caption under it."""

    def __init__(self, caption: str):
        super().__init__()
        self._value = QLabel("-", objectName="number")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._value)
        layout.addWidget(QLabel(caption, objectName="caption"))

    def show_value(self, text: str):
        self._value.setText(text)


def point_in_picture(place: QPointF, view: QSize, picture: QSize) -> tuple[float, float] | None:
    """Where in the picture a click landed, from 0 to 1. None if it hit the bars around it."""
    if picture.isEmpty():
        return None
    shown = QSizeF(picture).scaled(QSizeF(view), Qt.AspectRatioMode.KeepAspectRatio)
    x = (place.x() - (view.width() - shown.width()) / 2) / shown.width()
    y = (place.y() - (view.height() - shown.height()) / 2) / shown.height()
    return (x, y) if 0 <= x <= 1 and 0 <= y <= 1 else None


class FocusRing(QWidget):
    """A ring that shows for a moment where the camera was told to focus.

    It's a small window of its own, because Windows draws the video over normal widgets.
    """

    SIZE = 64

    def __init__(self, parent: QWidget):
        super().__init__(
            parent,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.resize(self.SIZE, self.SIZE)
        self.timer = QTimer(self, singleShot=True, interval=900)
        self.timer.timeout.connect(self.hide)

    def show_at(self, place):
        self.move(place.x() - self.SIZE // 2, place.y() - self.SIZE // 2)
        self.show()
        self.timer.start()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#8cb4ff"), 2.5))
        painter.drawEllipse(QRectF(self.rect()).adjusted(3, 3, -3, -3))


class VideoView(QVideoWidget):
    """The live picture. Says where it was clicked."""

    picture_clicked = Signal(float, float)

    def __init__(self):
        super().__init__()
        self.picture_size = QSize()
        self.ring = FocusRing(self)
        self.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if point := point_in_picture(event.position(), self.size(), self.picture_size):
            self.ring.show_at(event.globalPosition().toPoint())
            self.picture_clicked.emit(*point)


class CameraControls(QWidget):
    """Buttons and a slider for the camera. The phone has the last word on what is set."""

    CHOICES = {
        "lens": (("wide", "Main"), ("ultrawide", "Ultra wide")),
        "resolution": (("720p", "720p"), ("1080p", "1080p"), ("4k", "4K")),
    }
    SWITCHES = (
        ("stabilise", "Stabilise", "Smooths out shaking. The picture gets a little closer."),
        ("portrait", "Portrait", "Upright video, for when the phone stands on its short side."),
        ("flip", "Flip", "Turns the picture upside down, for when the phone hangs the other way round."),
        ("mirror", "Mirror", "Swaps left and right, like a mirror."),
    )
    ANSWER_TIME = 0.8  # seconds the phone gets before its settings replace what was clicked

    def __init__(self, receiver: Receiver):
        super().__init__()
        self.receiver = receiver
        self.changed_at = 0.0
        self.choices: dict[tuple[str, str], QPushButton] = {}
        self.switches: dict[str, QPushButton] = {}

        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        for name, options in self.CHOICES.items():
            group = QButtonGroup(self)
            for value, title in options:
                button = QPushButton(title, checkable=True)
                button.clicked.connect(lambda _, name=name, value=value: self.change(name, value))
                group.addButton(button)
                buttons.addWidget(button)
                self.choices[name, value] = button
            buttons.addSpacing(14)
        buttons.addStretch()
        for name, title, tip in self.SWITCHES:
            button = QPushButton(title, checkable=True, toolTip=tip)
            button.clicked.connect(lambda checked, name=name: self.change(name, checked))
            buttons.addWidget(button)
            self.switches[name] = button

        self.brightness = QSlider(Qt.Orientation.Horizontal, minimum=-30, maximum=30, pageStep=5)
        self.brightness.setAccessibleName("Brightness")
        self.brightness.setMinimumHeight(24)  # room for the whole handle
        self.brightness.valueChanged.connect(self.change_brightness)
        self.brightness_value = QLabel("0.0", alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.brightness_value.setFixedWidth(40)
        reset = QPushButton("Reset", toolTip="Back to automatic brightness")
        reset.clicked.connect(lambda: self.brightness.setValue(0))
        focus = QPushButton("Auto focus", toolTip="Click the picture to focus on something. This goes back to automatic.")
        focus.clicked.connect(lambda: self.receiver.focus())
        light = QHBoxLayout()
        light.setSpacing(12)
        light.addWidget(QLabel("Brightness"))
        light.addWidget(self.brightness, stretch=1)
        light.addWidget(self.brightness_value)
        light.addWidget(reset)
        light.addSpacing(14)
        light.addWidget(focus)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addLayout(buttons)
        layout.addLayout(light)
        self.refresh()

    def change(self, name: str, value):
        self.changed_at = time.monotonic()
        self.receiver.change(**{name: value})

    def change_brightness(self, tenths: int):
        self.show_brightness(tenths)
        self.change("brightness", tenths / 10)

    def show_brightness(self, tenths: int):
        self.brightness_value.setText(f"{tenths / 10:+.1f}" if tenths else "0.0")

    def refresh(self):
        settings = self.receiver.settings
        self.setEnabled(settings is not None)
        waiting = time.monotonic() - self.changed_at < self.ANSWER_TIME
        if settings is None or waiting or self.brightness.isSliderDown():
            return
        for (name, value), button in self.choices.items():
            if settings.get(name) == value:
                button.setChecked(True)
        for name, button in self.switches.items():
            button.setChecked(bool(settings.get(name)))
        tenths = round(settings.get("brightness", 0) * 10)
        self.brightness.blockSignals(True)
        self.brightness.setValue(tenths)
        self.brightness.blockSignals(False)
        self.show_brightness(tenths)


class MicrophoneControls(QWidget):
    """Switches the iPhone's microphone and shows whether it hears something."""

    LEVEL_EVERY = 60  # milliseconds

    def __init__(self, receiver: Receiver):
        super().__init__()
        self.receiver = receiver
        self.changed_at = 0.0
        self.switch = QPushButton("Microphone", checkable=True, toolTip="Uses the iPhone as a microphone too.")
        self.clear = QPushButton("Clear voice", checkable=True, toolTip="The iPhone takes noise and echo out of your voice.")
        self.switch.clicked.connect(lambda on: self.change("microphone", on))
        self.clear.clicked.connect(lambda on: self.change("clearVoice", on))
        self.level = QProgressBar(maximum=100, textVisible=False)
        self.level.setAccessibleName("Microphone level")
        self.level.setFixedSize(140, 8)
        self.text = QLabel(objectName="caption", openExternalLinks=True)
        self.text.setTextFormat(Qt.TextFormat.RichText)
        self.text.setWordWrap(True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.switch)
        layout.addWidget(self.clear)
        layout.addSpacing(8)
        layout.addWidget(self.level)
        layout.addSpacing(8)
        layout.addWidget(self.text, stretch=1)
        self.timer = QTimer(self, interval=self.LEVEL_EVERY)
        self.timer.timeout.connect(self.show_level)
        self.refresh()

    def change(self, name: str, on: bool):
        self.changed_at = time.monotonic()
        self.receiver.change(**{name: on})

    def show_level(self):
        # In decibels, like ears hear it: from -60 (silence) to 0 (as loud as it goes).
        peak = self.receiver.microphone.buffer.level if self.receiver.microphone.is_live else 0
        self.level.setValue(round(max(0, 100 + 100 / 60 * 20 * np.log10(peak))) if peak > 0 else 0)

    def refresh(self):
        settings = self.receiver.settings or {}
        knows_it = "microphone" in settings
        on = bool(settings.get("microphone"))
        self.switch.setEnabled(knows_it)
        self.clear.setEnabled(on)
        if time.monotonic() - self.changed_at >= CameraControls.ANSWER_TIME:
            self.switch.setChecked(on)
            self.clear.setChecked(on and bool(settings.get("clearVoice")))
        self.level.setVisible(on)
        if on != self.timer.isActive():
            self.timer.start() if on else self.timer.stop()
        self.text.setText(self._message(bool(settings), knows_it, on))

    def _message(self, connected: bool, knows_it: bool, on: bool) -> str:
        microphone = self.receiver.microphone
        if connected and not knows_it:
            return "The microphone needs the newer USB Webcam app on the iPhone."
        if not on:
            return ""
        if problem := self.receiver.stats.phone.get("microphoneProblem"):
            return problem
        if not microphone.is_live:
            return "Waiting for the iPhone's microphone. Look at the phone in case it asks for permission."
        if microphone.problem:
            link = f' <a style="color: #8cb4ff" href="{CABLE_PAGE}">Get it here</a>' if not microphone.is_installed else ""
            return microphone.problem + link
        delay = f" Delay {microphone.delay_ms:.0f} ms." if microphone.delay_ms is not None else ""
        return f"Pick <b>CABLE Output</b> as the microphone in OBS or Discord.{delay}"


class FilterGallery(QWidget):
    """All filters with a picture of each. They run on the PC, the phone knows nothing of them."""

    COLUMNS = 3
    ICON = 52
    changed = Signal()

    def __init__(self, receiver: Receiver):
        super().__init__()
        self.filters = receiver.filters
        self.buttons: dict[str, QToolButton] = {}
        self.group = QButtonGroup(self)
        self.none = QPushButton("No filter", checkable=True, checked=True)
        self.none.clicked.connect(lambda: self.choose(None))
        self.group.addButton(self.none)

        inside = QWidget()
        sections = QVBoxLayout(inside)
        sections.setContentsMargins(0, 0, 6, 0)
        sections.setSpacing(6)
        for title, items in GALLERY.items():
            sections.addWidget(QLabel(title, objectName="caption"))
            grid = QGridLayout()
            grid.setSpacing(4)
            for index, (name, item) in enumerate(items.items()):
                button = QToolButton(text=name, checkable=True, toolButtonStyle=Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
                button.setIcon(self._picture(item))
                button.setIconSize(QSize(self.ICON, self.ICON))
                button.setFixedSize(88, 88)
                button.setToolTip(name)
                button.clicked.connect(lambda _, name=name: self.choose(name))
                self.group.addButton(button)
                grid.addWidget(button, index // self.COLUMNS, index % self.COLUMNS)
                self.buttons[name] = button
            grid.setColumnStretch(self.COLUMNS, 1)
            sections.addLayout(grid)
            sections.addSpacing(6)
        sections.addStretch()
        scroll = QScrollArea(widgetResizable=True, horizontalScrollBarPolicy=Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(inside)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(self.none)
        layout.addWidget(scroll)
        self.setFixedWidth(self.COLUMNS * 92 + 14)

    @staticmethod
    def _picture(item) -> QIcon:
        if isinstance(item, Sticker):
            return QIcon(str(item.picture))
        pixels = example(item)
        height, width = pixels.shape[:2]
        image = QImage(pixels.data, width, height, width * 4, QImage.Format.Format_RGBA8888)
        return QIcon(QPixmap.fromImage(image))

    def choose(self, name: str | None):
        self.filters.choose(name)
        self.changed.emit()

    def refresh(self):
        """The video switches a filter off by itself if it doesn't work."""
        self.buttons.get(self.filters.chosen, self.none).setChecked(True)


class Window(QWidget):
    closed = Signal()

    def __init__(self, receiver: Receiver):
        super().__init__()
        self.hide_when_minimised = False
        self.receiver = receiver
        self.shown = 0
        self.window_delays: list[int] = []
        self.setWindowTitle("iPhone Webcam")
        self.setWindowIcon(QIcon(str(ICON)))
        self.setStyleSheet(STYLE)
        self.resize(960, 770)
        self.setMinimumSize(780, 540)

        self.status = QLabel(objectName="status")
        self.preview_button = QPushButton("Hide preview")
        self.preview_button.clicked.connect(self.toggle_preview)
        top = QHBoxLayout()
        self.in_use = QLabel("Camera in use", objectName="caption")
        self.in_use.setToolTip("Another program, such as OBS, is showing the iPhone's picture right now.")
        top.addWidget(self.status)
        top.addSpacing(10)
        top.addWidget(self.in_use)
        self.filter_button = QPushButton("Filters", checkable=True)
        self.filter_button.clicked.connect(self.toggle_filters)
        top.addStretch()
        top.addWidget(self.filter_button)
        top.addWidget(self.preview_button)

        self.video = VideoView()
        self.video.picture_clicked.connect(receiver.focus)
        self.empty = QLabel(objectName="empty", alignment=Qt.AlignmentFlag.AlignCenter, wordWrap=True)
        holder = QFrame()
        self.stack = QStackedLayout(holder)
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.video)
        self.preview_on = True
        self.gallery: FilterGallery | None = None  # made when it's opened for the first time
        self.middle = QHBoxLayout()
        self.middle.setSpacing(14)
        self.middle.addWidget(holder, stretch=1)

        self.numbers = {
            "fps": Number("fps"),
            "lost": Number("dropped"),
            "delay": Number("delay"),
            "rate": Number("Mbps"),
            "heat": Number("phone heat"),
            "battery": Number("battery"),
        }
        bottom = QHBoxLayout()
        for number in self.numbers.values():
            bottom.addWidget(number)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(14)
        layout.addLayout(top)
        layout.addLayout(self.middle, stretch=1)
        self.controls = CameraControls(receiver)
        layout.addWidget(self.controls)
        self.microphone = MicrophoneControls(receiver)
        layout.addWidget(self.microphone)
        layout.addLayout(bottom)

        # Looks for a new picture every few milliseconds, so none waits long.
        self.picture_timer = QTimer(self, timerType=Qt.TimerType.PreciseTimer, interval=4)
        self.picture_timer.timeout.connect(self.show_picture)
        self.picture_timer.start()
        self.text_timer = QTimer(self, interval=500)
        self.text_timer.timeout.connect(self.show_text)
        self.text_timer.start()
        self.show_text()

    def toggle_preview(self):
        self.preview_on = not self.preview_on
        self.preview_button.setText("Hide preview" if self.preview_on else "Show preview")
        self.show_text()

    def toggle_filters(self, on: bool):
        if self.gallery is None:
            self.gallery = FilterGallery(self.receiver)
            self.gallery.changed.connect(self.show_text)
            self.middle.addWidget(self.gallery)
        self.gallery.setVisible(on)

    def show_picture(self):
        picture = self.receiver.take_picture()
        if picture is None or not self.preview_on or self.isMinimized() or not self.isVisible():
            return
        self.video.videoSink().setVideoFrame(to_qt(picture.frame))
        self.video.picture_size = QSize(picture.frame.width, picture.frame.height)
        self.shown += 1
        if picture.captured_at is not None:
            self.window_delays.append(now_us() - picture.captured_at)
        if self.stack.currentWidget() is not self.video:
            self.stack.setCurrentWidget(self.video)

    def show_text(self):
        connected = self.receiver.is_connected
        stats = self.receiver.stats
        self.status.setText("iPhone connected" if connected else "Not connected")
        if self.status.property("connected") != connected:
            self.status.setProperty("connected", connected)
            self.status.style().polish(self.status)

        self.in_use.setVisible(self.receiver.camera.is_watched)

        if not connected:
            self.empty.setText(self.receiver.message)
            self.stack.setCurrentWidget(self.empty)
        elif not self.preview_on:
            self.empty.setText("Preview is off")
            self.stack.setCurrentWidget(self.empty)
        elif stats.phone.get("problem"):
            self.empty.setText(stats.phone["problem"])
            if stats.fps == 0:
                self.stack.setCurrentWidget(self.empty)

        self.controls.refresh()
        self.microphone.refresh()
        # Always says which one is on, so nobody joins a call as a clown by accident.
        chosen = self.receiver.filters.chosen
        self.filter_button.setText(f"Filter: {chosen}" if chosen else "Filters")
        if self.gallery is not None:
            self.gallery.refresh()

        # Up to the moment the picture is handed to the window.
        delays, self.window_delays = self.window_delays, []
        delay = sum(delays) / len(delays) / 1000 if delays else stats.delay_ms
        phone = stats.phone
        has_video = stats.received > 0
        battery = phone.get("battery")
        self.numbers["fps"].show_value(f"{stats.fps:.0f}" if has_video else "-")
        self.numbers["lost"].show_value(f"{stats.lost_percent:.2f}%" if has_video else "-")
        self.numbers["delay"].show_value(f"{delay:.0f} ms" if delay is not None else "-")
        self.numbers["rate"].show_value(f"{stats.megabits:.0f}" if has_video else "-")
        self.numbers["heat"].show_value(HEAT.get(phone.get("heat"), "-"))
        self.numbers["battery"].show_value(f"{battery}%" if battery is not None else "-")

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized() and self.hide_when_minimised:
            QTimer.singleShot(0, self.hide)  # after Windows is done minimising

    def open(self):
        """Brings the window back, wherever it is."""
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        self.picture_timer.stop()
        self.text_timer.stop()
        self.receiver.stop()
        super().closeEvent(event)
        self.closed.emit()


class TrayIcon(QSystemTrayIcon):
    """The icon next to the clock. The window hides there when it's minimised."""

    def __init__(self, window: Window):
        super().__init__(window.windowIcon(), window)
        self.setToolTip("iPhone Webcam")
        self.menu = QMenu()
        self.menu.addAction("Open", window.open)
        self.menu.addAction("Quit", window.close)
        self.setContextMenu(self.menu)
        self.activated.connect(
            lambda reason: window.open() if reason == QSystemTrayIcon.ActivationReason.Trigger else None
        )


def open_running_app(name: str = APP_ID) -> bool:
    """Asks an app that already runs to show its window. False if there is none."""
    if sys.platform == "win32":
        # Windows only lets the program that was just started pass on the right to come to the front.
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    socket = QLocalSocket()
    socket.connectToServer(name)
    return socket.waitForConnected(500)


def listen_for_second_start(window: Window, name: str = APP_ID) -> QLocalServer:
    server = QLocalServer(window)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)

    def answer():
        while connection := server.nextPendingConnection():
            connection.deleteLater()
        window.open()

    server.newConnection.connect(answer)
    server.listen(name)
    return server


def main() -> int:
    parser = argparse.ArgumentParser(description="Show the iPhone's camera in a window.")
    parser.add_argument("--no-gpu", action="store_true", help="decode on the processor")
    args = parser.parse_args()

    if sys.platform == "win32":
        # Gives the taskbar button this app's icon instead of Python's.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    app = QApplication(sys.argv[:1])
    if open_running_app():
        return 0
    app.setQuitOnLastWindowClosed(False)  # hiding the window must not end the app
    receiver = Receiver(use_gpu=not args.no_gpu)
    window = Window(receiver)
    window.closed.connect(app.quit)
    listen_for_second_start(window)
    if QSystemTrayIcon.isSystemTrayAvailable():
        TrayIcon(window).show()
        window.hide_when_minimised = True
    receiver.start()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
