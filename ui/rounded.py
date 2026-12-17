"""控件外围圆角裁剪辅助。

Qt 的 QSS border-radius 只画圆角边框，不会裁剪子控件（表格的 viewport、
表头、滚动条仍会画成直角）。这里用圆角 QRegion 作为控件 mask，把整个
QTableWidget（含子控件）裁成圆角。
"""

from PySide6.QtCore import QEvent, QObject, QRectF
from PySide6.QtGui import QPainterPath, QRegion

from config.theme import COMPONENT_RADIUS


class _RoundedCornerFilter(QObject):
    def __init__(self, widget, radius):
        super().__init__(widget)
        self._widget = widget
        self._radius = radius

    def eventFilter(self, obj, event):
        if obj is self._widget and event.type() in (QEvent.Resize, QEvent.Show):
            self._apply()
        return super().eventFilter(obj, event)

    def _apply(self):
        rect = self._widget.rect()
        if rect.isEmpty():
            return
        path = QPainterPath()
        path.addRoundedRect(QRectF(rect), self._radius, self._radius)
        self._widget.setMask(QRegion(path.toFillPolygon().toPolygon()))


def apply_rounded_corners(widget, radius=COMPONENT_RADIUS):
    """让控件（通常为 QTableWidget）四角按统一圆角裁剪。"""
    corner_filter = _RoundedCornerFilter(widget, radius)
    widget.installEventFilter(corner_filter)
    corner_filter._apply()
    return corner_filter
