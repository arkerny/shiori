"""控件外围圆角辅助。

Qt 的 QSS border-radius 不会裁剪 QTableWidget 的 viewport/表头。这里在
表格上方叠加一个只画四角、鼠标穿透的透明覆盖层，用抗锯齿的圆角路径
把方形表角盖成平滑圆角。
"""

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget

from config.theme import CHROME, COMPONENT_RADIUS


class _CornerOverlay(QWidget):
    """在父控件上绘制四个圆角切角，遮住表格的方形四角。"""

    def __init__(self, parent, radius):
        super().__init__(parent)
        self._radius = radius
        self._color = QColor(CHROME["window"])
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.setFocusPolicy(Qt.NoFocus)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._color)
        r = self._radius
        corners = (
            (0, 0, 1, 1),
            (self.width(), 0, -1, 1),
            (0, self.height(), 1, -1),
            (self.width(), self.height(), -1, -1),
        )
        for x, y, sx, sy in corners:
            painter.save()
            painter.translate(x, y)
            painter.scale(sx, sy)
            path = QPainterPath()
            path.moveTo(0, 0)
            path.lineTo(r + 1, 0)
            path.arcTo(0, 0, 2 * r, 2 * r, 90, 90)
            path.lineTo(0, 0)
            painter.drawPath(path)
            painter.restore()


class _RoundedCornerFilter(QObject):
    def __init__(self, widget, radius):
        super().__init__(widget)
        self._widget = widget
        self._radius = radius
        self._overlay = None
        self._sync()

    def eventFilter(self, obj, event):
        if obj is self._widget:
            event_type = event.type()
            if event_type in (QEvent.Resize, QEvent.Move, QEvent.Show):
                self._sync()
            elif event_type == QEvent.Hide and self._overlay is not None:
                self._overlay.hide()
        return super().eventFilter(obj, event)

    def _ensure_overlay(self):
        if self._overlay is not None:
            return
        parent = self._widget.parentWidget()
        if parent is None:
            return
        self._overlay = _CornerOverlay(parent, self._radius)
        self._overlay.hide()

    def _sync(self):
        self._ensure_overlay()
        overlay = self._overlay
        if overlay is None:
            return
        if not self._widget.isVisible():
            overlay.hide()
            return
        overlay.setGeometry(self._widget.geometry())
        overlay.show()
        overlay.raise_()


def apply_rounded_corners(widget, radius=COMPONENT_RADIUS):
    """给控件（通常为 QTableWidget）外围四角加平滑圆角。"""
    corner_filter = _RoundedCornerFilter(widget, radius)
    widget.installEventFilter(corner_filter)
    return corner_filter
