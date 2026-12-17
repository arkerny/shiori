"""KillCourse 抢课时间选择对话框。

抢课时间不写入 Shiori 的 config.json，而是在每次导出配置或点按
「选课发射」时单独确认。
"""

from PySide6.QtCore import QDateTime
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel,
                               QRadioButton, QVBoxLayout, QDateTimeEdit)


class KillCourseTimeDialog(QDialog):
    """选择 KillCourse 的开始时间：立即开始或指定北京时间。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KillCourse 抢课时间")
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        intro = QLabel(
            "KillCourse 会在这个时间开始处理 config.json 中的选课 / 退课。\n"
            "建议在选课开放前 1-2 分钟启动。")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.radio_now = QRadioButton("立即开始（使用当前时间）")
        self.radio_now.setChecked(True)
        layout.addWidget(self.radio_now)

        self.radio_custom = QRadioButton("指定时间（北京时间）")
        layout.addWidget(self.radio_custom)

        self.edit_time = QDateTimeEdit()
        self.edit_time.setCalendarPopup(True)
        self.edit_time.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.edit_time.setDateTime(QDateTime.currentDateTime().addSecs(120))
        self.edit_time.setEnabled(False)
        layout.addWidget(self.edit_time)

        note = QLabel("指定时间早于当前时间时，KillCourse 会立即开始。")
        note.setWordWrap(True)
        layout.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok |
                                   QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("继续")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.radio_now.toggled.connect(self._sync_mode)

    def _sync_mode(self):
        self.edit_time.setEnabled(self.radio_custom.isChecked())

    def start_time_text(self):
        """立即开始返回空串（导出时取当前时间）；指定时间返回标准格式。"""
        if self.radio_now.isChecked():
            return ""
        return self.edit_time.dateTime().toString("yyyy-MM-dd HH:mm:ss")
