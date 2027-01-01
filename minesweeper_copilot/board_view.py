"""Read-only live and replay board. Coordinates in frames are zero-based."""

from math import ceil, floor, isfinite

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget


DIGITS = ("#566779", "#2062bc", "#037555", "#b83f45", "#6243ae", "#954426",
          "#006f86", "#253955", "#616875")
CENTER = Qt.AlignmentFlag.AlignCenter


def _value(matrix, row, col):
    """Absent, partial and non-finite data must not look like zero risk."""
    try:
        p = float(matrix[row][col])
    except (TypeError, ValueError, IndexError, KeyError, OverflowError):
        return None
    return p if isfinite(p) and 0 <= p <= 1 else None


def _percent(p):
    if 0 < p < 0.001:
        return "<0.1%"
    if 0.999 < p < 1:
        return ">99.9%"
    return f"{p:.1%}"


def _risk_color(p):
    # Deliberately distinct from the green/red proof markers.
    return QColor.fromHsvF((1 - p) * 0.15, 0.22 + p * 0.22, 0.99)


class BoardView(QWidget):
    """Pan/zoom view only: mouse and keyboard never dispatch game commands."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("棋盘预览")
        self.setMinimumSize(160, 120)
        self._shape = (0, 0)
        self._heatmap = False
        self._drag = None
        self._hover = None
        self._focus = None
        self._zoom = 1.0
        self._pan = QPointF()
        self.set_frame({})

    def sizeHint(self):
        return QSize(650, 390)

    def set_frame(self, frame: dict):
        board = frame.get("board") or []
        if board and (not board[0] or any(len(line) != len(board[0]) for line in board)):
            board = []
        self._board = board
        self._prob = frame.get("probabilities")
        self._confidence = frame.get("confidence")
        self._safe, self._mines, self._conflicts = (
            {tuple(cell) for cell in frame.get(key) or []}
            for key in ("safe", "mines", "conflicts")
        )
        self._rank = {tuple(cell): i for i, cell in enumerate(frame.get("recommended") or [], 1)}
        shape = (len(board), len(board[0]) if board else 0)
        if self._shape != shape:
            self._shape = shape
            self.reset_view()
        self._hover = None
        self.setToolTip("")
        self.update()

    def set_heatmap(self, enabled: bool):
        self._heatmap = enabled
        self.update()

    def reset_view(self):
        self._zoom = 1.0
        self._pan = QPointF()
        self._hover = self._focus = self._drag = None
        self.unsetCursor()
        self.setToolTip("")
        self.update()

    def _viewport(self):
        return QRectF(self.rect()).adjusted(8, 8, -8, -34)

    def _step(self):
        rows, cols = self._shape
        view = self._viewport()
        return self._zoom * min(56, view.width() / max(1, cols), view.height() / max(1, rows))

    def _origin(self):
        rows, cols = self._shape
        step = self._step()
        return self._viewport().center() + self._pan - QPointF(cols * step / 2, rows * step / 2)

    def _clamp(self):
        view = self._viewport()
        rows, cols = self._shape
        dx = max(0, (cols * self._step() - view.width()) / 2)
        dy = max(0, (rows * self._step() - view.height()) / 2)
        self._pan = QPointF(max(-dx, min(dx, self._pan.x())), max(-dy, min(dy, self._pan.y())))

    def _at(self, pos):
        if not self._viewport().contains(pos) or not self._board:
            return None
        offset = (pos - self._origin()) / self._step()
        row, col = floor(offset.y()), floor(offset.x())
        if 0 <= row < self._shape[0] and 0 <= col < self._shape[1]:
            return row, col
        return None

    def focus_cell(self, row, col):
        rows, cols = self._shape
        if not (0 <= row < rows and 0 <= col < cols):
            return
        self._focus = (row, col)
        self._hover = None
        self._zoom = max(self._zoom, 42 * self._zoom / self._step())
        self._pan = QPointF(cols / 2 - col - 0.5, rows / 2 - row - 0.5) * self._step()
        self._clamp()
        self.setToolTip(self.describe_cell(row, col))
        self.update()

    def describe_cell(self, row, col):
        cell = row, col
        v = self._board[row][col]
        parts = [f"R{row + 1} C{col + 1}"]
        if cell in self._conflicts or (cell in self._safe and cell in self._mines):
            parts.append("识别或推理冲突，请核对原图")
        elif v == -2:
            if cell in self._safe:
                parts.append("确定安全：局部约束的所有可行解均无雷")
            elif cell in self._mines:
                parts.append("确定地雷：局部约束的所有可行解均有雷")
            else:
                parts.append("未翻开")
            if cell in self._rank:
                parts.append(f"建议 #{self._rank[cell]}，非确定安全格")
            p = _value(self._prob, row, col)
            parts.append("未计算概率" if p is None else f"估计中雷率 {_percent(p)}")
        elif 0 <= v <= 8:
            parts.append(f"相邻 {v} 颗雷")
        else:
            parts.append({-1: "已插旗", 9: "地雷", 10: "爆炸"}.get(v, "无法识别"))
        confidence = _value(self._confidence, row, col)
        if confidence is not None:
            parts.append(f"识别置信度 {_percent(confidence)}")
        return " · ".join(parts)

    def resizeEvent(self, event):
        self._clamp()
        super().resizeEvent(event)

    def wheelEvent(self, event):
        if not self._board:
            event.ignore()
            return
        anchor = event.position() - self._viewport().center()
        old = self._zoom
        factor = 1.25 ** max(-5, min(5, event.angleDelta().y() / 120))
        self._zoom = min(90 * old / self._step(), max(1, old * factor))
        self._pan = anchor + (self._pan - anchor) * (self._zoom / old)
        self._clamp()
        self._show_hover(event.position())
        self.update()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset_view()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = None
            self.unsetCursor()
            self._show_hover(event.position())

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            self._pan += event.position() - self._drag
            self._drag = event.position()
            self._clamp()
            self.update()
        self._show_hover(event.position())

    def _show_hover(self, pos):
        self._hover = self._at(pos)
        self.setToolTip(self.describe_cell(*self._hover) if self._hover else "")
        self.update()

    def leaveEvent(self, event):
        self._hover = None
        self.setToolTip("")
        self.update()

    def _tile(self, row, col):
        cell = row, col
        v = self._board[row][col]
        if cell in self._conflicts or (cell in self._safe and cell in self._mines):
            return "#713597", "#ffffff", "!"
        if v == -1:
            return "#ffe8cc", "#903e14", "⚑"
        if v in (9, 10):
            return ("#c22435" if v == 10 else "#303f53"), "#ffffff", "✹"
        if 0 <= v <= 8:
            return "#f4f7fa", DIGITS[v], str(v) if v else ""
        if cell in self._safe:
            return "#a4eed8", "#035345", "✓"
        if cell in self._mines:
            return "#ffd2d6", "#9d1729", "×"
        bg, fg = "#bdccdb", "#253955"
        p = _value(self._prob, row, col)
        if self._heatmap and p is not None:
            bg = _risk_color(p)
        if cell in self._rank:
            return "#244fbd", "#ffffff", str(self._rank[cell])
        if self._heatmap and p is not None and self._step() >= 40:
            return bg, fg, _percent(p)
        return bg, fg, ""

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            self._draw(painter)
        finally:
            painter.end()

    def _draw(self, painter):
        view = self._viewport()
        painter.fillRect(self.rect(), QColor("#e3eaf1"))
        painter.setPen(QColor("#455c70"))
        if not self._board:
            painter.drawText(view, CENTER, "等待棋盘识别")
            return
        target = self._hover or self._focus
        caption = (self.describe_cell(*target) if target else
                   "滚轮缩放 · 拖动平移 · 双击复位     ✓ 安全   × 雷   ! 冲突   蓝底数字 推荐")
        metrics = painter.fontMetrics()
        caption = metrics.elidedText(caption, Qt.TextElideMode.ElideRight, self.width() - 16)
        painter.drawText(QRectF(8, self.height() - 32, self.width() - 16, 30), CENTER, caption)
        painter.setClipRect(view)
        rows, cols = self._shape
        origin, step = self._origin(), self._step()
        x, y = origin.x(), origin.y()
        r0 = max(0, floor((view.top() - y) / step))
        r1 = min(rows, ceil((view.bottom() - y) / step))
        c0 = max(0, floor((view.left() - x) / step))
        c1 = min(cols, ceil((view.right() - x) / step))
        font = self.font()
        font.setBold(True)
        font.setPixelSize(max(7, int(step * 0.66)))
        small = self.font()
        small.setPixelSize(max(8, int(step * 0.22)))
        painter.setFont(font)
        gap = 1 if step >= 5 else 0
        for r in range(r0, r1):
            top = round(y + r * step)
            bottom = round(y + (r + 1) * step)
            for c in range(c0, c1):
                left = round(x + c * step)
                right = round(x + (c + 1) * step)
                rect = QRectF(left, top, right - left - gap, bottom - top - gap)
                bg, fg, text = self._tile(r, c)
                painter.fillRect(rect, QColor(bg))
                if 4 <= step < 8 and text and self._board[r][c] == -2:
                    # Tiny overview: preserve marker silhouettes below readable font size.
                    painter.setPen(QColor(fg))
                    if text == "!":
                        painter.drawLine(QPointF(rect.center().x(), rect.top()),
                                         QPointF(rect.center().x(), rect.bottom() - 2))
                        painter.drawPoint(QPointF(rect.center().x(), rect.bottom() - 1))
                    elif text == "×":
                        painter.drawLine(rect.topLeft(), rect.bottomRight())
                        painter.drawLine(rect.topRight(), rect.bottomLeft())
                    elif text == "✓":
                        painter.drawLine(rect.bottomLeft(), rect.topRight())
                    else:
                        painter.drawPoint(rect.center())
                elif text and step >= 8:
                    if len(text) > 1:
                        painter.setFont(small)
                    painter.setPen(QColor(fg))
                    painter.drawText(rect, CENTER, text)
                    if len(text) > 1:
                        painter.setFont(font)
        if target:
            row, col = target
            rect = QRectF(x + col * step, y + row * step, step, step)
            painter.setPen(QPen(QColor("#172e4a"), 2))
            painter.drawRect(rect.adjusted(1, 1, -1, -1))
