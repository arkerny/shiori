"""细滚动条 + 自动淡出。

Qt 的 QSS 只能改滚动条外观，不能做“闲置隐藏”。这里给所有
QAbstractScrollArea 换上 FadeScrollBar：滚动/悬停时淡入，闲置后淡出。
滚动条本身仍占 6px，避免内容随出现/消失跳动。
"""

from PySide6.QtCore import (QEasingCurve, QEvent, QObject, QPropertyAnimation,
                            Qt, QTimer)
from PySide6.QtWidgets import (QAbstractScrollArea, QGraphicsOpacityEffect,
                               QScrollBar)


class FadeScrollBar(QScrollBar):
    """闲置透明、滚动或悬停时显示的滚动条。"""

    FADE_IN_MS = 120
    FADE_OUT_MS = 220
    IDLE_MS = 900

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)
        self._anim = QPropertyAnimation(self._effect, b"opacity", self)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._maybe_hide)
        self.valueChanged.connect(self._on_value_changed)
        self.sliderPressed.connect(self._on_slider_pressed)
        self.sliderReleased.connect(self._schedule_hide)
        self.actionTriggered.connect(self._on_action)

    # ---- 显隐 ----

    def _animate(self, target, duration):
        self._anim.stop()
        self._anim.setDuration(duration)
        self._anim.setStartValue(self._effect.opacity())
        self._anim.setEndValue(target)
        self._anim.start()

    def _show(self):
        self._hide_timer.stop()
        if self._effect.opacity() < 0.99:
            self._animate(1.0, self.FADE_IN_MS)

    def _maybe_hide(self):
        if self.underMouse() or self.isSliderDown():
            return
        self._animate(0.0, self.FADE_OUT_MS)

    def _schedule_hide(self, delay=None):
        if self.underMouse() or self.isSliderDown():
            return
        self._hide_timer.start(self.IDLE_MS if delay is None else delay)

    # ---- 信号 / 事件 ----

    def _on_value_changed(self, _value):
        self._show()
        self._schedule_hide()

    def _on_slider_pressed(self):
        self._hide_timer.stop()
        self._show()

    def _on_action(self, _action):
        self._show()
        self._schedule_hide()

    def enterEvent(self, event):
        self._hide_timer.stop()
        self._show()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._schedule_hide(350)
        super().leaveEvent(event)

    def hideEvent(self, event):
        self._hide_timer.stop()
        self._anim.stop()
        super().hideEvent(event)


def _ensure_fade_bars(area):
    if not isinstance(area.verticalScrollBar(), FadeScrollBar):
        area.setVerticalScrollBar(FadeScrollBar(Qt.Vertical, area))
    if not isinstance(area.horizontalScrollBar(), FadeScrollBar):
        area.setHorizontalScrollBar(FadeScrollBar(Qt.Horizontal, area))


class _ScrollAreaFilter(QObject):
    def eventFilter(self, obj, event):
        if (event.type() in (QEvent.Polish, QEvent.Show)
                and isinstance(obj, QAbstractScrollArea)):
            _ensure_fade_bars(obj)
        return False


def install_fade_scrollbars(app):
    """给应用内所有滚动区域启用细滚动条 + 自动隐藏。"""
    if getattr(app, "_shiori_scrollbar_filter", None) is None:
        scroll_filter = _ScrollAreaFilter(app)
        app.installEventFilter(scroll_filter)
        app._shiori_scrollbar_filter = scroll_filter
