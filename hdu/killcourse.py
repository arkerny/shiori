"""导出 HDU-KillCourse 配置（明文）。

KillCourse（https://github.com/cr4n5/HDU-KillCourse）的 config.json 与
shiori 的结构不同，本模块把 shiori 的账号、学年学期与当前选课状态转换成
KillCourse 可直接导入的配置：

- course：键为教学班名称（如 "(2026-2027-1)-A0100591-01"），
  值为 "1"（选课）/ "0"（退课），KillCourse 按写入顺序依次执行。
  补选（本地已选、教务未选）且与当前课表不冲突的课程写 "1"；退选
  （教务已选、本地未选）写 "0"；先写退课再写选课，方便换课时先腾出
  学分/容量。
- 学年学期前缀不匹配的课程会被跳过，否则 KillCourse 校验会拒绝整份配置。
- KillCourse 独有项（UA、蹲课、邮件通知、程序目录）取自 config.json 的
  killcourse 分区；UA 默认为空，由 KillCourse 自行生成。抢课开始时间
  不落配置，由导出/选课发射弹窗传入。

关于明文：按需求，导出文件不加密。KillCourse 首次读取时会识别明文凭据
并自动加密回写（见其 config/secret.go），因此导出侧无需加密。这也意味着
导出的文件本身就是一份明文凭据，UI 必须提醒用户不要分享。
"""

import json
import logging
import os
from datetime import datetime
from pathlib import Path

try:  # Python 3.9+ 标准库；缺失时退回本机时区
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

logger = logging.getLogger(__name__)

DEFAULT_SMTP_HOST = "smtp.qq.com"
WAIT_INTERVAL = 60  # 蹲课查询间隔（秒）；本程序不启用蹲课，仅填默认值
COURSE_KEY_FIELD = "jxbmc"  # KillCourse 只认教学班名称，不能换成可配置的 key_field


class KillCourseExportError(ValueError):
    """配置无法转换（学年/学期非法等）。"""


def _raw(value):
    """转字符串（保留原值）；None -> ""。"""
    return "" if value is None else str(value)


def _text(value):
    """转字符串并去首尾空白；None -> ""。"""
    return _raw(value).strip()


def _term_prefix(xuenian, xueqi):
    """学年学期 -> 教学班名称前缀，如 (2026-2027-1)。"""
    year_text = _text(xuenian)
    term = _text(xueqi)
    if not (year_text.isascii() and year_text.isdigit()
            and len(year_text) == 4):
        raise KillCourseExportError("学年应为 4 位数字（如 2026），请先在设置中修正")
    if term not in ("1", "2"):
        raise KillCourseExportError("学期只能是 1（秋季）或 2（春季），请先在设置中修正")
    return f"({year_text}-{int(year_text) + 1}-{term})"


def _course_key(course):
    """取课程的教学班名称；非 dict 或缺字段返回 ""。"""
    if not isinstance(course, dict):
        return ""
    return _text(course.get(COURSE_KEY_FIELD))


def _account_ready(account):
    """账号是否完整可用（用户名与密码都非空）。"""
    return bool(account
                and _text(account.get("username"))
                and _raw(account.get("password")))


def _positive_int(value, default):
    """转正整数；非法/非正数回退默认值。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def _now_text():
    """当前时间（KillCourse 使用北京时间），格式 YYYY-MM-DD HH:MM:SS。"""
    if ZoneInfo is not None:
        try:
            now = datetime.now(ZoneInfo("Asia/Shanghai"))
        except Exception:  # 时区数据缺失时退回本机时区
            now = datetime.now()
    else:  # pragma: no cover
        now = datetime.now()
    return now.strftime("%Y-%m-%d %H:%M:%S")


def _export_start_time(value):
    """KillCourse 开始时间：配置为空时取当前时间，非空时校验格式。"""
    text = _text(value)
    if not text:
        return _now_text()
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise KillCourseExportError(
            "KillCourse 开始时间格式应为 YYYY-MM-DD HH:MM:SS，请先在设置中修正")
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


def build_course_actions(selected_courses, jiaowu_courses, xuenian, xueqi,
                         conflict_keys=None):
    """构造 KillCourse 的 course 映射。

    selected_courses：本地已选课程；其中教务未选的「补选」-> "1"
    jiaowu_courses：  教务已选课程；其中本地未选的「退选」-> "0"
    conflict_keys：   与当前课表存在时间冲突的课程 key 集合；冲突补选跳过
    返回 (有序 dict, 学期不匹配跳过数, 冲突跳过数)；先写退课，再写选课。
    """
    prefix = _term_prefix(xuenian, xueqi)
    conflicts = {_text(key) for key in (conflict_keys or ()) if _text(key)}

    selected_keys = set()
    for course in selected_courses or []:
        key = _course_key(course)
        if key:
            selected_keys.add(key)
    jiaowu_keys = set()
    for course in jiaowu_courses or []:
        key = _course_key(course)
        if key:
            jiaowu_keys.add(key)

    select_keys = []
    skipped = 0
    conflict = 0
    for course in selected_courses or []:
        key = _course_key(course)
        if not key or key in jiaowu_keys:
            # 教务已有：无需选课动作
            continue
        if not key.startswith(prefix):
            skipped += 1
            logger.warning("导出 KillCourse 配置：跳过学年学期不匹配的补选课程 %s",
                           key)
            continue
        if key in conflicts:
            conflict += 1
            logger.warning("导出 KillCourse 配置：跳过存在时间冲突的补选课程 %s",
                           key)
            continue
        select_keys.append(key)

    drop_keys = []
    for course in jiaowu_courses or []:
        key = _course_key(course)
        if not key or key in selected_keys:
            continue
        if not key.startswith(prefix):
            skipped += 1
            logger.warning("导出 KillCourse 配置：跳过学年学期不匹配的教务课程 %s",
                           key)
            continue
        drop_keys.append(key)

    actions = {}
    for key in drop_keys:  # 先退后选：换课时先腾出学分/容量
        actions[key] = "0"
    for key in select_keys:
        actions[key] = "1"
    return actions, skipped, conflict


def build_config(app_config, selected_courses, jiaowu_courses=None,
                 conflict_keys=None, start_time=None):
    """把 shiori 配置 + 选课状态转换为 KillCourse config。

    返回 (config_dict, stats)。stats 含 select / drop / skipped /
    conflict / account_ready，供 UI 在导出前提示用户。
    start_time 为导出/发射弹窗选定的开始时间；None 时兼容读取旧配置，
    空串表示立即开始（导出时取当前时间）。
    学年/学期非法时抛 KillCourseExportError。
    """
    hdu = app_config.hdu or {}
    killcourse = getattr(app_config, "killcourse", None) or {}
    xuenian = _text(hdu.get("xuenian"))
    xueqi = _text(hdu.get("xueqi"))
    actions, skipped, conflict = build_course_actions(
        selected_courses, jiaowu_courses, xuenian, xueqi, conflict_keys)

    newjw = hdu.get("newjw") or {}
    cas = hdu.get("cas") or {}
    newjw_ready = _account_ready(newjw)
    cas_ready = _account_ready(cas)
    # KillCourse 的 level 越小越优先；shiori 固定 newjw 优先、失败再换 cas。
    # 只配了 cas 时把 cas 放到前面，避免先拿空账号试错。
    if newjw_ready or not cas_ready:
        newjw_level, cas_level = "0", "1"
    else:
        newjw_level, cas_level = "1", "0"

    cookies = hdu.get("cookies") or {}
    jsessionid = _text(cookies.get("jsessionid"))
    route = _text(cookies.get("route"))
    # 两项齐全才让 KillCourse 尝试 cookie 免登录，否则直接走密码登录
    cookie_enabled = bool(cookies.get("enabled", False)) and bool(jsessionid) \
        and bool(route)
    if not cookie_enabled:  # 不启用时不把旧 cookie 写进明文文件
        jsessionid, route = "", ""

    wait = killcourse.get("wait_course") or {}
    smtp = killcourse.get("smtp_email") or {}
    start_value = (start_time if start_time is not None
                   else killcourse.get("start_time"))

    config = {
        "cas_login": {
            "username": _text(cas.get("username")),
            "password": _raw(cas.get("password")),  # 密码原样保留
            "dingDingQrLoginEnabled": "0",
            "level": cas_level,
        },
        "newjw_login": {
            "username": _text(newjw.get("username")),
            "password": _raw(newjw.get("password")),  # 密码原样保留
            "level": newjw_level,
        },
        # KillCourse 的 UA 默认为空（由 KillCourse 自动生成），不跟随 hdu 分区
        "user_agent": _raw(killcourse.get("user_agent")),
        "cookies": {
            "JSESSIONID": jsessionid,
            "route": route,
            "enabled": "1" if cookie_enabled else "0",
        },
        "time": {"XueNian": xuenian, "XueQi": xueqi},
        "course": actions,
        "wait_course": {
            "interval": _positive_int(wait.get("interval"), WAIT_INTERVAL),
            "enabled": "1" if wait.get("enabled") else "0",
        },
        "smtp_email": {
            "host": _text(smtp.get("host")) or DEFAULT_SMTP_HOST,
            "username": _text(smtp.get("username")),
            "password": _raw(smtp.get("password")),
            "to": _text(smtp.get("to")),
            "enabled": "1" if smtp.get("enabled") else "0",
        },
        "start_time": _export_start_time(start_value),
    }
    stats = {
        "select": sum(1 for v in actions.values() if v == "1"),
        "drop": sum(1 for v in actions.values() if v == "0"),
        "skipped": skipped,
        "conflict": conflict,
        "account_ready": newjw_ready or cas_ready,
    }
    return config, stats


def save_config(path, config):
    """把配置以明文 JSON 写入 path（缩进 4 空格），并尽力设为仅本人可读。"""
    path = Path(path)
    text = json.dumps(config, ensure_ascii=False, indent=4) + "\n"
    # 创建时就带上 0600，避免先写出 0644 再改权限的短暂窗口
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(text.encode("utf-8"))
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass  # Windows 等平台不支持时忽略，不影响导出
    logger.info("KillCourse 配置已写入 %s（明文，勿分享）", path)
