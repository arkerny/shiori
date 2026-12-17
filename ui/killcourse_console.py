"""KillCourse 运行日志窗口。

用 QProcess 在当前进程内启动 KillCourse，实时把终端输出显示到窗口；
关闭窗口或点击「结束选课」会终止 KillCourse 进程。
"""

import os
import re
import subprocess
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFontDatabase, QTextCursor
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QVBoxLayout)

from config.theme import CHROME, COMPONENT_RADIUS

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_URL_RE = re.compile(r"https?://[^\s\"'<>]+")


class KillCourseConsole(QDialog):
    """KillCourse 实时日志窗口；关闭窗口即结束 KillCourse。"""

    closed = Signal()

    def __init__(self, parent, directory, executable, start_label=""):
        super().__init__(parent)
        self.setWindowTitle("KillCourse 运行日志")
        self.setModal(False)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.resize(780, 540)
        self._directory = Path(directory)
        self._executable = Path(executable)
        self._start_label = start_label or "立即开始（当前时间）"
        self._process = None
        self._url = ""
        self._scan_buffer = ""
        self._stopping = False
        self._closed_emitted = False
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.timeout.connect(self._scroll_to_bottom)
        self._build_ui()
        self._start_process()

    # ---- UI ----

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        top = QHBoxLayout()
        self.status_label = QLabel("正在启动…")
        self.status_label.setStyleSheet(
            f"color:{CHROME['text']}; font-weight:600;")
        self.open_button = QPushButton("打开配置页面")
        self.open_button.setCursor(Qt.PointingHandCursor)
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self._open_url)
        top.addWidget(self.status_label)
        top.addStretch()
        top.addWidget(self.open_button)
        layout.addLayout(top)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(10000)
        self.log_view.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        font.setPointSize(11)
        self.log_view.setFont(font)
        self.log_view.setStyleSheet(
            f"QPlainTextEdit {{ background:{CHROME['text']};"
            f" color:#E8ECF2; border:1px solid {CHROME['separator']};"
            f" border-radius:{COMPONENT_RADIUS}px; padding:8px;"
            f" selection-background-color:{CHROME['select_bg']};"
            f" selection-color:{CHROME['select_fg']}; }}")
        layout.addWidget(self.log_view, 1)

        bottom = QHBoxLayout()
        hint = QLabel(
            "关闭窗口或点击「结束选课」将终止 KillCourse。"
            "日志中的访问地址含令牌，请勿分享。")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{CHROME['muted']};")
        self.end_button = QPushButton("结束选课")
        self.end_button.setCursor(Qt.PointingHandCursor)
        self.end_button.setFixedHeight(28)
        self.end_button.setStyleSheet(
            f"QPushButton {{ background:qlineargradient(x1:0, y1:0,"
            f" x2:0, y2:1, stop:0 {CHROME['launch_hover']},"
            f" stop:1 {CHROME['launch_bg']});"
            f" color:#FFFFFF; border:1px solid {CHROME['launch_dark']};"
            f" border-radius:{COMPONENT_RADIUS}px; padding:4px 18px;"
            f" font-size:12px; font-weight:700; }}"
            f"QPushButton:hover {{ background:{CHROME['launch_hover']}; }}"
            f"QPushButton:pressed {{ background:{CHROME['launch_dark']}; }}"
            f"QPushButton:disabled {{ background:{CHROME['separator']};"
            f" color:{CHROME['muted']};"
            f" border-color:{CHROME['gridline']}; }}")
        self.end_button.clicked.connect(self._end_selection)
        bottom.addWidget(hint, 1)
        bottom.addWidget(self.end_button)
        layout.addLayout(bottom)

        self._append(
            f"KillCourse 启动\n"
            f"程序：{self._executable}\n"
            f"目录：{self._directory}\n"
            f"开始时间：{self._start_label}\n"
            f"{'-' * 64}\n")

    # ---- QProcess ----

    def _start_process(self):
        process = QProcess(self)
        self._process = process
        process.setProgram(str(self._executable))
        process.setWorkingDirectory(str(self._directory))
        process.setProcessChannelMode(QProcess.MergedChannels)
        # KillCourse 启动后会等待回车；用空设备让它直接继续
        process.setStandardInputFile(QProcess.nullDevice())
        process.started.connect(self._on_started)
        process.readyReadStandardOutput.connect(self._read_output)
        process.finished.connect(self._on_finished)
        process.errorOccurred.connect(self._on_error)
        if os.name == "nt" and hasattr(
                process, "setCreateProcessArgumentsModifier"):
            def hide_console(args):
                args.flags = args.flags | subprocess.CREATE_NO_WINDOW
            process.setCreateProcessArgumentsModifier(hide_console)
        process.start()

    def _on_started(self):
        self.status_label.setText("运行中…")

    def _read_output(self):
        if self._process is None:
            return
        raw = bytes(self._process.readAllStandardOutput())
        text = raw.decode("utf-8", errors="replace")
        text = _ANSI_RE.sub("", text)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        self._append(text)
        self._scan_buffer = (self._scan_buffer + text)[-4000:]
        matches = _URL_RE.findall(self._scan_buffer)
        if matches:
            # KillCourse 会先打印带 token 的配置页，再打印不带 token 的
            # 提示地址；优先使用带 token 的地址，否则打开的是未授权页。
            token_urls = [url for url in matches if "token=" in url]
            self._set_url(token_urls[-1] if token_urls else matches[-1])

    def _append(self, text):
        if not text:
            return
        cursor = self.log_view.textCursor()
        cursor.movePosition(QTextCursor.End)
        self.log_view.setTextCursor(cursor)
        self.log_view.insertPlainText(text)
        self.log_view.moveCursor(QTextCursor.End)
        self._scroll_timer.start(0)

    def _scroll_to_bottom(self):
        bar = self.log_view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _set_url(self, url):
        if not url or url == self._url:
            return
        # 不要把已获取的带 token 地址降级为不带 token 的提示地址
        if "token=" not in url and "token=" in self._url:
            return
        self._url = url
        self.open_button.setEnabled(True)

    def _open_url(self):
        if self._url:
            QDesktopServices.openUrl(QUrl(self._url))

    # ---- 进程状态 / 结束 ----

    def _on_finished(self, code, _status):
        self._append(f"\n[KillCourse 已退出，退出码 {code}]\n")
        self.status_label.setText(f"已结束（退出码 {code}）")
        self.end_button.setEnabled(False)

    def _on_error(self, error):
        if self._stopping:
            return
        names = {
            QProcess.FailedToStart: "启动失败：无法启动可执行文件",
            QProcess.Crashed: "进程异常退出",
            QProcess.Timedout: "进程启动超时",
            QProcess.WriteError: "写入进程失败",
            QProcess.ReadError: "读取进程失败",
            QProcess.UnknownError: "未知进程错误",
        }
        message = names.get(error, f"进程错误（{error}）")
        self._append(f"\n[{message}]\n")
        self.status_label.setText(message)
        if error == QProcess.FailedToStart:
            self.end_button.setEnabled(False)

    def _stop_process(self):
        self._stopping = True
        process = self._process
        if process is None:
            return
        try:
            if process.state() != QProcess.NotRunning:
                self.status_label.setText("正在结束 KillCourse…")
                process.terminate()
                if not process.waitForFinished(1500):
                    process.kill()
                    process.waitForFinished(1000)
        except RuntimeError:
            pass

    def _end_selection(self):
        self._stop_process()
        self.close()

    def stop_and_close(self):
        """由主窗口关闭时调用：结束进程并关闭窗口。"""
        self.close()

    def closeEvent(self, event):
        self._stop_process()
        if not self._closed_emitted:
            self._closed_emitted = True
            self.closed.emit()
        super().closeEvent(event)
