"""定位 KillCourse 可执行文件（Windows / macOS / Linux）。

选课发射由 ui.killcourse_console 用 QProcess 启动并接管日志/进程，
这里只负责在配置目录里找到可执行文件。
"""

import os
from pathlib import Path

_BASE_NAMES = ("HDU-KillCourse", "hdu-killcourse", "KillCourse", "killcourse")


class KillCourseLaunchError(Exception):
    """找不到 KillCourse 可执行文件。"""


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
