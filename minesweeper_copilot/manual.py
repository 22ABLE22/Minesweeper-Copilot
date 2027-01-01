"""在静态浏览器客户区上框选棋盘，坐标转换使用实际截图尺寸。"""
from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QDialog, QLabel, QRubberBand, QVBoxLayout
from PIL.ImageQt import ImageQt
from PySide6.QtGui import QPixmap

from . import windowing
from .engine import capture


class Selection(QLabel):
    def __init__(self, dialog, image):
        super().__init__(dialog)
        self.setPixmap(QPixmap.fromImage(ImageQt(image)).scaled(
            dialog.screen().availableSize()*0.8, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        self.setFixedSize(self.pixmap().size())
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.band = QRubberBand(QRubberBand.Shape.Rectangle, self)
        self.start = None

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.start = e.position().toPoint()
            self.band.setGeometry(QRect(self.start, self.start))
            self.band.show()

    def mouseMoveEvent(self, e):
        if self.start is not None:
            self.band.setGeometry(QRect(self.start, e.position().toPoint()).normalized() & self.rect())

    def mouseReleaseEvent(self, e):
        self.mouseMoveEvent(e)
        self.start = None
        if min(self.band.width(), self.band.height()) > 12:
            self.window().accept()


def manual(hwnd, values):
    from .tools.calibrate import detect_grid
    from .engine import preview_grid
    area = windowing.target_rect(hwnd)
    windowing.require_target(area, hwnd)
    image = capture(area)
    windowing.require_target(area, hwnd)
    dialog = QDialog()
    dialog.setWindowTitle("拖选棋盘内边缘 · 松开预览 · Esc 取消")
    label = Selection(dialog, image)
    QVBoxLayout(dialog).addWidget(label)
    if not dialog.exec():
        return None
    x, y, w, h = area
    box = label.band.geometry()
    left, top = round(box.x()*w/label.width()), round(box.y()*h/label.height())
    width, height = round(box.width()*w/label.width()), round(box.height()*h/label.height())
    guess = detect_grid(image, (left, top, width, height))
    rows, cols = guess[:2] if guess else (values["ROWS"], values["COLS"])
    return preview_grid(image.crop((left, top, left+width, top+height)),
                        [x+left, y+top, width, height], rows, cols)
