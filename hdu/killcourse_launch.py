"""定位并后台启动 KillCourse（Windows / macOS / Linux）。

选课发射需要把 Shiori 生成的 config.json 覆写到 KillCourse 目录，然后
启动同目录下的 KillCourse 可执行文件。KillCourse 是控制台程序，直接
从 GUI 启动时没有终端可看访问令牌，因此这里把 stdout/stderr 写入日志，
由 UI 读取其中的访问地址。
"""

import logging
import os
import re
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

_BASE_NAMES = ("HDU-KillCourse", "hdu-killcourse", "KillCourse", "killcourse")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_URL_RE = re.compile(r"https?://[^\s\"'<>]+")


class KillCourseLaunchError(Exception):
    """找不到 KillCourse 可执行文件或启动失败。"""


def _is_executable(path):
    if not path.is_file():
        return False
    if os.name == "nt":
        return path.suffix.lower() == ".exe"
    return os.access(path, os.X_OK)


def find_executable(directory):
    """在目录中查找 KillCourse 可执行文件；找不到时抛异常。"""
    directory = Path(directory).expanduser()
    if not directory.exists():
        raise KillCourseLaunchError(f"KillCourse 目录不存在：{directory}")
    if not directory.is_dir():
        raise KillCourseLaunchError(f"KillCourse 路径不是目录：{directory}")

    # 1) 常见可执行文件名（Windows 带 .exe）
    for base in _BASE_NAMES:
        name = base + ".exe" if os.name == "nt" else base
        candidate = directory / name
        if _is_executable(candidate):
            return candidate

    # 2) 大小写不敏感地找文件名含 killcourse 的可执行文件
    named = []
    executables = []
    for entry in directory.iterdir():
        if not _is_executable(entry):
            continue
        executables.append(entry)
        if "killcourse" in entry.name.lower():
            named.append(entry)
    if named:
        return sorted(named, key=lambda path: path.name.lower())[0]

    # 3) 兜底：目录里只有一个可执行文件（用户可能重命名过）
    if len(executables) == 1:
        return executables[0]

    if executables:
        names = "、".join(path.name for path in executables)
        raise KillCourseLaunchError(
            f"无法确定 KillCourse 可执行文件；目录中有：{names}")
    raise KillCourseLaunchError(
        "未找到 KillCourse 可执行文件（HDU-KillCourse / KillCourse 等）")


def launch(directory, log_path):
    """后台启动 KillCourse，返回 (Popen, 可执行文件, 日志路径)。

    POSIX 使用 start_new_session 脱离终端；Windows 使用 DETACHED_PROCESS。
    关闭 Shiori 后 KillCourse 仍会继续运行。
    """
    directory = Path(directory).expanduser()
    exe = find_executable(directory)
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = open(log_path, "wb")
    try:  # 日志含访问令牌，仅本人可读
        os.chmod(log_path, 0o600)
    except OSError:
        pass
    kwargs = {
        "cwd": str(directory),
        "stdin": subprocess.DEVNULL,
        "stdout": log_file,
        "stderr": subprocess.STDOUT,
    }
    if os.name == "nt":
        kwargs["creationflags"] = (subprocess.DETACHED_PROCESS
                                   | subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen([str(exe)], **kwargs)
    except OSError as e:
        raise KillCourseLaunchError(f"启动 KillCourse 失败：{e}") from e
    finally:
        if not log_file.closed:
            log_file.close()

    logger.info("KillCourse 已启动：%s（工作目录 %s）", exe, directory)
    return proc, exe, log_path


def read_url(log_path):
    """从 KillCourse 启动日志中读取最后一个访问地址。"""
    try:
        text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    text = _ANSI_RE.sub("", text)
    matches = _URL_RE.findall(text)
    return matches[-1] if matches else ""


def read_log_tail(log_path, lines=20):
    """读取日志末尾若干行，供启动失败时设置详情。"""
    try:
        text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    text = _ANSI_RE.sub("", text)
    return "\n".join(text.splitlines()[-lines:])
