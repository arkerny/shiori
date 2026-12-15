"""三个区域右键菜单共用的六种课程信息复制动作。

课程表、课表、信息面板的右键菜单统一使用这里定义的文案与格式：
每个组合字段按「一行一门课、字段间空格」输出，既便于阅读，也符合
搜索框的空格（AND）语法。多门课按教学班名称去重。
"""

from PySide6.QtGui import QAction

# (菜单文案, 字段元组)；顺序即菜单顺序
COPY_SPECS = (
    ("复制课程名", ("kcmc",)),
    ("复制课程代码", ("kch",)),
    ("复制教学班", ("jxbmc",)),
    ("复制课程名+课程代码", ("kcmc", "kch")),
    ("复制老师+课程名", ("jsmc", "kcmc")),
    ("复制老师+课程名+教学班", ("jsmc", "kcmc", "jxbmc")),
)


def _course_key(course):
    return str(course.get("jxbmc") or "").strip()


def course_copy_text(courses, fields):
    """把 courses 的指定字段拼成可复制文本。

    一行一门课，字段间用空格连接；字段全空的课程跳过；同一教学班只保留
    第一门。返回 "" 表示没有可复制内容。
    """
    lines = []
    seen = set()
    for course in courses or []:
        if not isinstance(course, dict):
            continue
        key = _course_key(course)
        if key:
            if key in seen:
                continue
            seen.add(key)
        values = [str(course.get(field) or "").strip() for field in fields]
        line = " ".join(value for value in values if value)
        if line:
            lines.append(line)
    return "\n".join(lines)


def add_copy_actions(menu, courses, copy):
    """把六种复制动作追加到 menu。

    copy 为接收复制文本的回调。单字段三项与组合三项之间加一条分隔线；
    无文本的动作置灰。
    """
    for index, (label, fields) in enumerate(COPY_SPECS):
        text = course_copy_text(courses, fields)
        action = QAction(label, menu)
        action.setEnabled(bool(text))
        action.triggered.connect(lambda _=False, t=text: copy(t))
        menu.addAction(action)
        if index == 2:  # 前三种单字段之后
            menu.addSeparator()
