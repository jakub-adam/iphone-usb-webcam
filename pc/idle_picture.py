"""Makes the picture that the Windows cameras show while the iPhone isn't connected.

    py idle_picture.py OUTPUT [--image YOUR_PICTURE]
"""

import argparse
import sys
from pathlib import Path

import av
import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter

WIDTH, HEIGHT = 1920, 1080


def draw_default() -> QImage:
    image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB32)
    image.fill(QColor("#0b0d12"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    icon = QImage(str(Path(__file__).parent / "assets" / "icon.ico"))
    painter.drawImage(QRectF(WIDTH / 2 - 100, 330, 200, 200), icon)
    for text, top, size, weight, colour in (
        ("NOT CONNECTED", 590, 64, QFont.Weight.DemiBold, "#e9edf5"),
        ("Open USB Webcam on the iPhone and iPhone Webcam on the PC", 700, 30, QFont.Weight.Normal, "#a4adbd"),
    ):
        font = QFont("Segoe UI")
        font.setPixelSize(size)
        font.setWeight(weight)
        painter.setFont(font)
        painter.setPen(QColor(colour))
        painter.drawText(QRectF(0, top, WIDTH, size * 1.5), Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return image


def fit(path: str) -> QImage:
    """Your own picture, as large as it fits on black."""
    own = QImage(path)
    if own.isNull():
        raise SystemExit(f"Can't read {path}")
    own = own.scaled(WIDTH, HEIGHT, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.black)
    painter = QPainter(image)
    painter.drawImage((WIDTH - own.width()) // 2, (HEIGHT - own.height()) // 2, own)
    painter.end()
    return image


def to_nv12(image: QImage) -> bytes:
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(HEIGHT, image.bytesPerLine() // 4, 4)[:, :WIDTH]
    frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(pixels), format="bgra")
    frame = frame.reformat(format="nv12", dst_colorspace="ITU709", dst_color_range="MPEG")
    return frame.to_ndarray().tobytes()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--image", help="your own picture instead of the standard one")
    args = parser.parse_args()
    _app = QGuiApplication(sys.argv[:1])
    args.output.write_bytes(to_nv12(fit(args.image) if args.image else draw_default()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
