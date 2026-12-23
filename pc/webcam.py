"""The PC app: a small dark window with the iPhone's live picture.

Run it with:  py pc\\webcam.py
"""

import argparse
import ctypes
import sys
from pathlib import Path

import numpy as np
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtMultimedia import QVideoFrame, QVideoFrameFormat
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from receiver import Receiver, now_us

ICON = Path(__file__).parent / "assets" / "icon.ico"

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


class Window(QWidget):
    def __init__(self, receiver: Receiver):
        super().__init__()
        self.receiver = receiver
        self.shown = 0
        self.window_delays: list[int] = []
        self.setWindowTitle("iPhone Webcam")
        self.setWindowIcon(QIcon(str(ICON)))
        self.setStyleSheet(STYLE)
        self.resize(960, 680)
        self.setMinimumSize(560, 440)

        self.status = QLabel(objectName="status")
        self.preview_button = QPushButton("Hide preview")
        self.preview_button.clicked.connect(self.toggle_preview)
        top = QHBoxLayout()
        top.addWidget(self.status)
        top.addStretch()
        top.addWidget(self.preview_button)

        self.video = QVideoWidget()
        self.video.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.empty = QLabel(objectName="empty", alignment=Qt.AlignmentFlag.AlignCenter, wordWrap=True)
        holder = QFrame()
        self.stack = QStackedLayout(holder)
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.video)
        self.preview_on = True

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
        layout.addWidget(holder, stretch=1)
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

    def show_picture(self):
        picture = self.receiver.take_picture()
        if picture is None or not self.preview_on or self.isMinimized():
            return
        self.video.videoSink().setVideoFrame(to_qt(picture.frame))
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

    def closeEvent(self, event):
        self.picture_timer.stop()
        self.text_timer.stop()
        self.receiver.stop()
        super().closeEvent(event)


def main() -> int:
    parser = argparse.ArgumentParser(description="Show the iPhone's camera in a window.")
    parser.add_argument("--no-gpu", action="store_true", help="decode on the processor")
    args = parser.parse_args()

    if sys.platform == "win32":
        # Gives the taskbar button this app's icon instead of Python's.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("jakub-adam.iphone-usb-webcam")
    app = QApplication(sys.argv[:1])
    receiver = Receiver(use_gpu=not args.no_gpu)
    window = Window(receiver)
    receiver.start()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
