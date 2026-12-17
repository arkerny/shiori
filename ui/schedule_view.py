import logging
from pathlib import Path

from PySide6.QtCore import (QObject, QPoint, Qt, QThread, QTimer, QUrl,
                            Signal)
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QImage,
                           QPainter, QTextDocument)
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QMenu, QPushButton,
                               QMessageBox, QSizePolicy, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from config.theme import (CHROME, COURSE_COLORS, SEGMENT_RE, item_sep)
from data.course_loader import load_courses_from_file
from hdu.killcourse import KillCourseExportError, build_config, save_config
from hdu.killcourse_launch import (KillCourseLaunchError, find_executable,
                                   launch, read_log_tail, read_url)
from ui.course_actions import add_copy_actions
from ui.killcourse_dialog import KillCourseTimeDialog

logger = logging.getLogger(__name__)


def _default_killcourse_path():
    """导出默认位置：用户主目录下的 config.json。

    不能以程序当前目录（~/.shiori）为默认，否则容易覆盖 shiori 自己的
    config.json；桌面/下载目录可能被云盘自动同步，也不作为默认。
    """
    return str(Path.home() / "config.json")


def _to_float(value):
    """xf 学分字段以字符串存储（如 '2.0'），安全转 float。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _expand_periods(period_str):
    """'1-2,8-9' -> [(1,2),(8,9)]，合并相邻段为连续区间。"""
    runs = []
    for part in period_str.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-")
            runs.append((int(a), int(b)))
        else:
            n = int(part)
            runs.append((n, n))
    runs.sort()
    merged = []
    for s, e in runs:
        if merged and s <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def _expand_weeks(week_str):
    """周次串 -> 周次集合（1..N）。

    支持：1-17周 / 1-17周(单) / 2-16周(双) / 4周,10周 / 1-2周,8-9周 /
    2周,6-8周(双),12-16周(双) 等组合。
    """
    weeks = set()
    for part in week_str.split(","):
        part = part.strip()
        if not part:
            continue
        odd = "(单)" in part
        even = "(双)" in part
        part = part.replace("(单)", "").replace("(双)", "").replace("周", "").strip()
        if "-" in part:
            a, b = part.split("-")
            a, b = int(a), int(b)
            for w in range(a, b + 1):
                if odd and w % 2 == 0:
                    continue
                if even and w % 2 == 1:
                    continue
                weeks.add(w)
        else:
            w = int(part)
            if odd and w % 2 == 0:
                continue
            if even and w % 2 == 1:
                continue
            weeks.add(w)
    return weeks


def _runs_of(weeks):
    """有序周次集合 -> [(s,e)] 连续区间。"""
    if not weeks:
        return []
    seq = sorted(weeks)
    runs = []
    for w in seq:
        if runs and w == runs[-1][1] + 1:
            runs[-1][1] = w
        else:
            runs.append([w, w])
    return [(s, e) for s, e in runs]


def _compress_weeks(weeks):
    """周次集合 -> '1-6周' / '4,10周' / '无'。"""
    runs = _runs_of(weeks)
    if not runs:
        return "无"
    parts = [str(s) if s == e else f"{s}-{e}" for s, e in runs]
    return ",".join(parts) + "周"


def _esc(text):
    """HTML 转义。"""
    return (str(text)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;"))


def _breakable(text):
    """在连字符/右括号后插入零宽空格，让长教学班名可在格内换行。"""
    return str(text).replace("-", "-\u200b").replace(")", ")\u200b")


def _segment_locations(jxdd):
    """jxdd 与 sksj 的 ';' 段一一对应；无值时返回空列表。"""
    if not jxdd:
        return []
    return [p.strip() for p in str(jxdd).split(";")]


def _format_locs(locs):
    """[(loc, weeks)] -> 'A' 或 'A(1-9周) / B(10-17周)'。"""
    uniq = []
    for loc, w in locs:
        if loc and not any(loc == u[0] for u in uniq):
            uniq.append((loc, w))
    if not uniq:
        return ""
    if len(uniq) == 1:
        return _esc(uniq[0][0])
    return " / ".join(f"{_esc(loc)}({_compress_weeks(w)})" for loc, w in uniq)


class _Item:
    """格内一门课程：可能由多个同节次段合并而来（周次并集、多地点）。"""

    __slots__ = ("course", "weeks", "locs", "color", "spans")

    def __init__(self, course, weeks, loc, color, start, end):
        self.course = course
        self.weeks = set(weeks)
        self.locs = [(loc, set(weeks))]
        self.color = color
        # (start, end, weeks)：保留节次子区间与周次的对应关系。冲突判定必须
        # 按此粒度比较（节次相交 且 周次相交），否则「3-5{7-17周} +
        # 3-8{1-6周}」会被并集成 3-8{1-17周} 而与 6-8{7-17周} 误报冲突。
        self.spans = [(start, end, set(weeks))]


class _Cell:
    """课表一个占用格：连续节次区间 + 涉及的课程项 + 是否冲突。"""

    __slots__ = ("start", "end", "items", "conflicted")

    def __init__(self, start, end, item):
        self.start = start
        self.end = end
        self.items = [item]
        self.conflicted = False

    def overlap(self, other):
        return self.start <= other.end and other.start <= self.end


def _spans_conflict(spans_a, spans_b):
    """两组 (节次区间, 周次) 中，存在「节次相交且周次相交」才算冲突。"""
    for s1, e1, w1 in spans_a:
        for s2, e2, w2 in spans_b:
            if s1 <= e2 and s2 <= e1 and (w1 & w2):
                return True
    return False


def _has_conflict(items):
    """不同课程且（节次、周次）均相交才算冲突。同门课不同地点/周次不算。"""
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if items[i].course is not items[j].course:
                if _spans_conflict(items[i].spans, items[j].spans):
                    return True
    return False


def _build_day_cells(raw):
    """同一天 -> list[_Cell]。

    先按课程合并同节次重叠的段（周次并集、地点分段标注，同时记录 spans
    保留节次与周次的对应），再跨课程按节次合并成格；仅当不同课程且
    「节次相交 + 周次相交」才判为冲突。
    """
    # 1. 按课程分组，合并该课程内节次重叠的段
    by_course = {}
    for (s, e, weeks, loc, course, color) in raw:
        by_course.setdefault(id(course), []).append(
            (s, e, weeks, loc, course, color))
    cells = []
    for clist in by_course.values():
        clist.sort(key=lambda x: x[0])
        cur = None
        for (s, e, weeks, loc, course, color) in clist:
            if cur is not None and s <= cur.end:  # 节次重叠 -> 同课合并
                cur.end = max(cur.end, e)
                it = cur.items[0]
                it.weeks |= weeks
                it.locs.append((loc, weeks))
                it.spans.append((s, e, set(weeks)))  # 保留本段节次与周次
            else:
                cur = _Cell(s, e, _Item(course, weeks, loc, color, s, e))
                cells.append(cur)
    # 2. 跨课程按节次合并成同一格（共享节次槽）
    cells.sort(key=lambda c: c.start)
    merged = []
    for c in cells:
        if merged and merged[-1].overlap(c):
            top = merged[-1]
            top.end = max(top.end, c.end)
            top.items.extend(c.items)
        else:
            merged.append(_Cell(c.start, c.end, c.items[0]))
    # 3. 冲突判定
    for c in merged:
        c.conflicted = _has_conflict(c.items)
    return merged


def _cell_bg(cell):
    return (CHROME["conflict_bg"] if cell.conflicted
            else cell.items[0].color[0])


class ScheduleView(QWidget):
    """课表视图：顶部为已选学分统计栏，下方为周课表网格。"""

    conflicts_changed = Signal(list)  # 冲突描述列表，供 infopanel 用淡红行展示
    grid_width_changed = Signal(int)  # 课表网格总宽，供 infopanel 对齐最大宽度
    export_started = Signal()  # 开始导出课表（主窗口借此先更新个人课表）
    undo_requested = Signal(list)  # 右键“撤销更改”：该格涉及的课程

    def __init__(self, config):
        super().__init__()
        self._config = config
        sched = config.schedule
        # 由配置派生的课表结构（运行时只读快照）
        self._weekdays = list(sched.get("weekdays", []))
        self._weekday_index = {name: i for i, name in enumerate(self._weekdays)}
        self._period_times = config.period_times()
        self._total_weeks = sched.get("total_weeks", 0)
        self._weekday_always = config.weekday_always()
        self._practice_loc = sched.get("practice_location", "")
        self._credit_limit = sched.get("credit_limit", 0)  # 0 表示不启用上限
        layout = config.layout
        self._margin = layout.get("margin", 10)
        self._spacing = layout.get("spacing", 10)
        self._scroll_pad = layout.get("scroll_pad", 0)

        self._credits = 0.0
        self._count = 0
        self._courses = []
        self._layout = {}          # day_index -> [merged _Cell]
        self._visible_days = []    # 实际显示的星期列下标
        self._conflicts = 0
        self._export_thread = None  # 后台 PNG 编码线程（退出前需 wait）
        self._export_worker = None
        self._launch_proc = None    # 已启动的 KillCourse 进程
        self._launch_log = None     # 本次启动日志
        self._launch_polls = 0
        self._launch_timer = QTimer(self)
        self._launch_timer.setSingleShot(True)
        self._launch_timer.timeout.connect(self._poll_killcourse_url)
        self.init_ui()

    # ---- UI ----

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(self._margin, self._margin,
                                  self._margin, self._margin)
        layout.setSpacing(self._spacing)

        self.stats_bar = self._create_stats_bar()
        layout.addWidget(self.stats_bar)

        self.timetable = self._create_timetable()
        layout.addWidget(self.timetable, stretch=1)

        self._build_layout()        # 初始化空网格：显示工作日列并限定左栏宽度
        self._render_stats()
        self._render_timetable()

    def _create_stats_bar(self):
        bar = QFrame()
        bar.setStyleSheet(
            f"QFrame {{ background-color: {CHROME['surface']}; border: 0px; }}")
        bar.setFixedHeight(34)
        self._stats_layout = QHBoxLayout(bar)
        self._stats_layout.setContentsMargins(10, 4, 10, 4)
        self._stats_layout.setSpacing(24)

        self.label_credits = QLabel()
        self.label_credits.setStyleSheet(
            f"color:{CHROME['text']}; border:none;")
        self.label_count = QLabel()
        self.label_count.setStyleSheet(
            f"color:{CHROME['text']}; border:none;")
        self.label_conflicts = QLabel()
        self.label_conflicts.setStyleSheet("border:none;")
        self.label_conflicts.setVisible(False)
        self.label_credit_over = QLabel()
        self.label_credit_over.setStyleSheet("border:none;")
        self.label_credit_over.setVisible(False)
        self._stats_layout.addWidget(self.label_credits)
        self._stats_layout.addWidget(self.label_count)
        self._stats_layout.addWidget(self.label_conflicts)
        self._stats_layout.addStretch()
        self._stats_layout.addWidget(self.label_credit_over)

        # 导出下拉：课表图片 / KillCourse 配置（在选课发射左侧）
        self.export_menu = QMenu(self)
        action_image = self.export_menu.addAction("导出课表图片")
        action_image.triggered.connect(self._export)
        action_killcourse = self.export_menu.addAction("导出 KillCourse 配置")
        action_killcourse.triggered.connect(self._export_killcourse)
        self.export_menu_button = QPushButton("导出为 ▾")
        self.export_menu_button.setCursor(Qt.PointingHandCursor)
        self.export_menu_button.setToolTip(
            "导出课表图片，或导出 KillCourse 配置")
        self.export_menu_button.setMenu(self.export_menu)
        self.export_menu_button.setStyleSheet(
            f"QPushButton {{ background:{CHROME['surface']};"
            f" color:{CHROME['text']};"
            f" border:1px solid {CHROME['separator']};"
            f" border-radius:6px; padding:4px 12px; font-size:12px; }}"
            f"QPushButton:hover {{ background:{CHROME['header_bg']};"
            f" border-color:{CHROME['accent_light']}; }}"
            f"QPushButton:pressed {{ background:{CHROME['select_bg']}; }}"
            f"QPushButton::menu-indicator {{ image:none; width:0px; }}"
        )
        self._stats_layout.addWidget(self.export_menu_button)

        # 选课发射：红色导弹式按钮，固定在最右上角
        self.launch_button = QPushButton("🚀 选课发射")
        self.launch_button.setCursor(Qt.PointingHandCursor)
        self.launch_button.setToolTip(
            "把 KillCourse 配置覆写到程序目录并启动 KillCourse")
        self.launch_button.setFixedHeight(26)
        self.launch_button.setStyleSheet(
            f"QPushButton {{ background:qlineargradient(x1:0, y1:0,"
            f" x2:0, y2:1, stop:0 {CHROME['launch_hover']},"
            f" stop:1 {CHROME['launch_bg']});"
            f" color:#FFFFFF; border:1px solid {CHROME['launch_dark']};"
            f" border-radius:13px; padding:3px 18px;"
            f" font-size:12px; font-weight:700; }}"
            f"QPushButton:hover {{ background:{CHROME['launch_hover']}; }}"
            f"QPushButton:pressed {{ background:{CHROME['launch_dark']}; }}"
            f"QPushButton:disabled {{ background:{CHROME['separator']};"
            f" color:{CHROME['muted']};"
            f" border-color:{CHROME['gridline']}; }}"
        )
        self.launch_button.clicked.connect(self._launch_killcourse)
        self._stats_layout.addWidget(self.launch_button)
        return bar

    def _create_timetable(self):
        table = QTableWidget()
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionMode(QTableWidget.NoSelection)
        table.setFocusPolicy(Qt.NoFocus)
        table.setAlternatingRowColors(False)
        table.setShowGrid(True)
        table.horizontalHeader().setVisible(True)
        table.verticalHeader().setVisible(False)

        # 固定格子大小：节次列窄、每天列固定宽，行高固定
        table.setColumnCount(1 + len(self._weekdays))
        table.setHorizontalHeaderLabels(
            ["节次"] + [d.replace("星期", "周") for d in self._weekdays])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignCenter)
        table.setColumnWidth(0, 64)
        for c in range(1, 1 + len(self._weekdays)):
            table.setColumnWidth(c, 130)

        table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        table.verticalHeader().setDefaultSectionSize(80)

        table.setRowCount(len(self._period_times))
        self._fill_period_column(table)

        table.setStyleSheet(
            f"QTableWidget {{ gridline-color:{CHROME['gridline']};"
            f" background:{CHROME['surface']}; border:none; }}"
            "QTableWidget::item { padding:2px; }"
            f"QHeaderView::section {{ background:{CHROME['header_bg']};"
            f" color:{CHROME['text']};"
            f" border:none; border-right:1px solid {CHROME['gridline']};"
            f" border-bottom:1px solid {CHROME['gridline']};"
            f" padding:6px; font-weight:600; }}"
        )
        table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # 右键复制课程信息
        table.setContextMenuPolicy(Qt.CustomContextMenu)
        table.customContextMenuRequested.connect(self._show_cell_menu)
        return table

    def _fill_period_column(self, table):
        for p, (start, end) in self._period_times.items():
            item = QTableWidgetItem(f"{p}\n{start}\n{end}")
            item.setTextAlignment(Qt.AlignCenter)
            # 固定色值，不取系统调色板：QPalette.Mid 在 Linux GTK 主题下
            # 是接近边框的浅灰，白底上几乎不可见（macOS 正常，Ubuntu 复现）
            item.setForeground(QColor(CHROME["muted"]))
            item.setFlags(Qt.NoItemFlags)
            table.setItem(p - 1, 0, item)

    # ---- 富文本（需读 config/theme，故为实例方法）----

    def _free_chips(self, weeks):
        """空闲周次 -> 彩色底色标签 HTML；无空闲时显示弱化的'无'。"""
        free = set(range(1, self._total_weeks + 1)) - weeks
        if not free:
            return f"<span style='color:{CHROME['none_fg']};'>无</span>"
        chips = []
        for s, e in _runs_of(free):
            label = str(s) if s == e else f"{s}-{e}"
            chips.append(
                f"<span style='background-color:{CHROME['free_chip_bg']};"
                f" color:{CHROME['free_chip_fg']};'>{label}</span>")
        return " ".join(chips)

    def _item_html(self, item, fg=None):
        """单个课程项的富文本。

        顺序：空闲周标签（最上方） -> 课程名 -> 教师 -> 教学班 -> 地点。
        """
        course = item.course
        fg = fg or item.color[1]
        name = _esc(course.get("kcmc", ""))
        teacher = _esc(course.get("jsmc", ""))
        jxb = _breakable(_esc(course.get("jxbmc", "")))
        loc = _format_locs(item.locs)
        # 免听标记：课程名旁的小标签，提示该课周次按空闲处理
        audit = ""
        if str(course.get("zxbj", "")).strip() == "是":
            audit = (f"<span style='background-color:"
                     f"{CHROME['audit_chip_bg']}; color:"
                     f"{CHROME['audit_chip_fg']};'>免听</span> ")
        return (
            f"<div style='color:{fg};'>"
            f"<div style='font-size:10px; margin-bottom:3px;'>"
            f"空闲周：{self._free_chips(item.weeks)}</div>"
            f"<div style='font-weight:700; font-size:13px;'>{audit}{name}</div>"
            f"<div style='font-size:11px;'>{teacher}</div>"
            f"<div style='font-size:11px; opacity:0.85;'>{jxb}</div>"
            f"<div style='font-size:11px; opacity:0.8;'>{loc}</div>"
            f"</div>"
        )

    def _html_height(self, html, width):
        """富文本在给定宽度下的高度（用于按内容抬高课表行高）。"""
        doc = QTextDocument()
        doc.setDefaultFont(self.font())
        doc.setHtml(html)
        doc.setTextWidth(max(1, int(width)))
        return doc.size().height()

    def _cell_tooltip(self, cell):
        """整格完整信息（鼠标悬停时显示全部课程）。"""
        parts = ["⚠ 时间冲突"] if cell.conflicted else []
        for item in cell.items:
            course = item.course
            lines = [str(course.get("kcmc")
                         or course.get("jxbmc") or "课程")]
            teacher = str(course.get("jsmc") or "").strip()
            if teacher:
                lines.append(f"教师：{teacher}")
            jxb = str(course.get("jxbmc") or "").strip()
            if jxb:
                lines.append(f"教学班：{jxb}")
            locs = []
            for loc, _weeks in item.locs:
                loc = str(loc or "").strip()
                if loc and loc not in locs:
                    locs.append(loc)
            if locs:
                lines.append("地点：" + " / ".join(locs))
            free = set(range(1, self._total_weeks + 1)) - item.weeks
            free_text = _compress_weeks(free)
            if free_text.endswith("周"):
                free_text = free_text[:-1]
            lines.append("空闲周：" + free_text)
            if str(course.get("zxbj", "")).strip() == "是":
                lines.append("免听")
            parts.append("\n".join(lines))
        return "\n\n".join(parts)

    def _cell_html(self, cell):
        """整格内容：多课程项以空行分隔，冲突时加警示横幅。"""
        # 同一格共用一个文字色（与格底色配套），避免多门课颜色不一
        fg = cell.items[0].color[1]
        inner = item_sep().join(
            self._item_html(it, fg) for it in cell.items)
        if cell.conflicted:
            banner = (f"<div style='color:{CHROME['conflict_fg']};"
                      f" font-weight:700;"
                      f" font-size:11px; margin-bottom:2px;'>⚠ 时间冲突</div>")
            return banner + inner
        return inner

    def _parse_raw(self, course, color):
        """一门课的 sksj/jxdd -> list[(day, start, end, weeks, loc, course, color)]。

        sksj 以 ';' 分段，jxdd 同样以 ';' 分段且按顺序一一对应；
        单段内的多个节次区间（如 1-2,8-9）共享该段地点。
        """
        # 免听标记（个人课表 API 字段 zxbj=“是”）：课仍显示在课表，但
        # 周次按空闲处理——占用集为空集，故不与任何课判冲突，其格子的
        # 空闲周标签也显示全部周次
        audit = str(course.get("zxbj", "")).strip() == "是"
        sksj = course.get("sksj", "") or ""
        segments = [s.strip() for s in sksj.split(";") if s.strip()]
        locations = _segment_locations(course.get("jxdd", ""))

        out = []
        for i, seg in enumerate(segments):
            m = SEGMENT_RE.search(seg)
            if not m:
                continue
            day_name = "星期" + m.group(1)
            if day_name not in self._weekday_index:
                continue
            day = self._weekday_index[day_name]
            runs = _expand_periods(m.group(2))
            weeks = set() if audit else _expand_weeks(m.group(3))
            # 该段地点：按下标取；段数多于地点数时回退到首个/空
            if i < len(locations):
                loc = locations[i]
            elif locations:
                loc = locations[0]
            else:
                loc = ""
            # 课外实践不在教室：该段周次按空闲处理，不占用本格
            if loc.strip() == self._practice_loc:
                continue
            if not runs:
                continue
            for (s, e) in runs:
                out.append((day, s, e, weeks, loc, course, color))
        return out

    # ---- 数据更新 ----

    def update_courses(self, courses):
        """根据已选课程列表刷新学分统计与课表网格。由 selection_changed 触发。"""
        self._courses = list(courses)
        self._count = len(courses)
        self._credits = sum(_to_float(c.get("xf")) for c in courses if c)
        self._build_layout()
        self._render_stats()
        self._render_timetable()
        self.conflicts_changed.emit(self._build_conflict_report())

    def _build_conflict_report(self):
        """遍历当前课表的冲突格 -> 冲突描述列表。

        每项：{"courses": [课程dict...], "time": "星期X 第a-b节", "overlap": "1-6周"}
        time 为实际冲突的节次区间（节次相交的段），overlap 为这些段上
        周次交集之并（已压缩）。
        """
        report = []
        for day, blocks in self._layout.items():
            for blk in blocks:
                if not blk.conflicted:
                    continue
                # 去重参与课程（同一课程不同地点/周次只取一次）
                courses = []
                spans_by_course = []
                for it in blk.items:
                    if not any(it.course is c for c in courses):
                        courses.append(it.course)
                        spans_by_course.append(
                            [(s, e, set(w)) for s, e, w in it.spans])
                    else:
                        for i, c in enumerate(courses):
                            if it.course is c:
                                spans_by_course[i].extend(
                                    (s, e, set(w)) for s, e, w in it.spans)
                # 冲突周次 = 任意两门课「节次相交」时的周次交集之并；
                # 冲突节次 = 这些相交段的区间并集（可能只占整格的一部分）
                overlap = set()
                lo = hi = None
                for i in range(len(courses)):
                    for j in range(i + 1, len(courses)):
                        for s1, e1, w1 in spans_by_course[i]:
                            for s2, e2, w2 in spans_by_course[j]:
                                if s1 > e2 or s2 > e1:
                                    continue
                                ov = w1 & w2
                                if not ov:
                                    continue
                                overlap |= ov
                                s, e = max(s1, s2), min(e1, e2)
                                lo = s if lo is None else min(lo, s)
                                hi = e if hi is None else max(hi, e)
                if not overlap:
                    continue
                day_name = self._weekdays[day] if 0 <= day < len(self._weekdays) else ""
                periods = str(lo) if lo == hi else f"{lo}-{hi}"
                report.append({
                    "courses": courses,
                    "time": f"{day_name} 第{periods}节",
                    "overlap": _compress_weeks(overlap),
                })
        return report

    def _render_stats(self):
        credits_text = (f"{self._credits:.0f}"
                        if self._credits.is_integer() else f"{self._credits:.2f}")
        self.label_credits.setText(
            f"<b style=\"font-size:16px;\">{credits_text}</b>"
            f"<span style=\"color:{CHROME['muted']}; font-size:12px;\"> 学分</span>")
        # 超出上限：右侧红色警示（风格同时间冲突）；limit<=0 时不启用
        limit = self._credit_limit
        if limit and self._credits > limit:
            excess = self._credits - limit
            excess_text = (f"{excess:.0f}" if excess.is_integer()
                           else f"{excess:.2f}")
            self.label_credit_over.setText(
                f"<b style=\"font-size:12px; color:{CHROME['conflict_fg']};\">"
                f"⚠ 超出学分上限 {excess_text} 学分</b>")
            self.label_credit_over.setVisible(True)
        else:
            self.label_credit_over.setVisible(False)
        self.label_count.setText(
            f"<b style=\"font-size:16px;\">{self._count}</b>"
            f"<span style=\"color:{CHROME['muted']}; font-size:12px;\"> 门课程</span>")
        if self._conflicts > 0:
            self.label_conflicts.setText(
                f"<b style=\"font-size:12px; color:{CHROME['conflict_fg']};\">"
                f"⚠ {self._conflicts} 处时间冲突</b>")
            self.label_conflicts.setVisible(True)
        else:
            self.label_conflicts.setVisible(False)

    def _build_layout(self):
        """解析当前已选课程 -> (by_day cells, visible_days, conflicts)。"""
        raw_by_day = {i: [] for i in range(len(self._weekdays))}
        for idx, course in enumerate(self._courses):
            color = COURSE_COLORS[idx % len(COURSE_COLORS)]
            for day, s, e, weeks, loc, c, col in self._parse_raw(course, color):
                raw_by_day[day].append((s, e, weeks, loc, c, col))

        self._layout = {d: _build_day_cells(raw) for d, raw in raw_by_day.items()}

        # 实际占用的星期：工作日恒显示，周末仅在有课时显示
        used = {d for d, blocks in self._layout.items() if blocks}
        self._visible_days = [
            d for d in range(len(self._weekdays))
            if d in self._weekday_always or d in used
        ]

        self._conflicts = sum(
            1 for blocks in self._layout.values()
            for blk in blocks if blk.conflicted)

    def _render_timetable(self):
        table = self.timetable
        # 清空旧内容与合并（重建行数以丢弃旧 span）
        for r in range(table.rowCount()):
            for c in range(1, table.columnCount()):
                if table.cellWidget(r, c) is not None:
                    table.removeCellWidget(r, c)
                if table.item(r, c) is not None:
                    table.takeItem(r, c)
        table.setRowCount(0)
        table.setRowCount(len(self._period_times))
        self._fill_period_column(table)

        # 隐藏无课的周末列
        for d in range(len(self._weekdays)):
            table.setColumnHidden(d + 1, d not in self._visible_days)

        # 先按完整字体/全部信息测量每格所需高度，抬高跨节次的行高；
        # 这样同格多门课也能完整显示，无需缩小字体或裁剪内容。
        base_height = table.verticalHeader().defaultSectionSize()
        row_heights = [base_height] * len(self._period_times)
        for day in self._visible_days:
            col = day + 1
            text_width = max(40, table.columnWidth(col) - 13)
            for blk in self._layout.get(day, []):
                span = blk.end - blk.start + 1
                if span < 1:
                    continue
                # +16 = 标签内边距 + 单元格留白，避免贴边
                need = self._html_height(self._cell_html(blk), text_width) + 16
                per_row = max(base_height, -(-int(need) // span))
                for r in range(blk.start - 1,
                               min(blk.end, len(row_heights))):
                    row_heights[r] = max(row_heights[r], per_row)
        for r, height in enumerate(row_heights):
            table.setRowHeight(r, height)

        for day in self._visible_days:
            col = day + 1
            for blk in self._layout.get(day, []):
                row = blk.start - 1
                span = blk.end - blk.start + 1
                if span < 1:
                    continue
                table.setSpan(row, col, span, 1)
                label = QLabel(self._cell_html(blk))
                label.setWordWrap(True)
                label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
                label.setStyleSheet(
                    f"QLabel {{ background-color:{_cell_bg(blk)};"
                    f" border-radius:4px; padding:4px; }}"
                )
                label.setToolTip(self._cell_tooltip(blk))
                table.setCellWidget(row, col, label)

        # 左栏最大宽度：不超过表格实际所需宽度 + 留白 + 滚动条预留，
        # 避免左半部分超出表格边界、把多余空间留给右侧课程表
        full = sum(table.columnWidth(c)
                   for c in range(table.columnCount())
                   if not table.isColumnHidden(c))
        self.setMaximumWidth(full + 2 * self._margin + self._scroll_pad)
        self._grid_width = full
        self.grid_width_changed.emit(full)
        self._update_stats_margins()

    def _update_stats_margins(self):
        """让导出按钮右缘对齐表格网格右缘。

        统计栏撑满布局宽度，但表格网格常窄于控件（固定列宽 + 滚动条预留会
        在右侧留白）。按钮若贴统计栏右缘就会越过网格右缘。这里按当前网格
        宽度动态加大统计栏右边距，把按钮收回到网格右缘以内。
        """
        grid_w = getattr(self, "_grid_width", 0)
        if grid_w <= 0 or not hasattr(self, "_stats_layout"):
            return
        # button 右缘 = stats_bar.right - R；网格右缘 = self._margin + grid_w
        # stats_bar.right = self.width() - self._margin（栏撑满布局）
        # => R = self.width() - 2*self._margin - grid_w
        right = self.width() - 2 * self._margin - grid_w
        right = max(right, 10)  # 至少保留原有内边距
        self._stats_layout.setContentsMargins(10, 4, right, 4)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_stats_margins()

    # ---- 右键复制 ----

    def _block_at(self, day, period):
        for blk in self._layout.get(day, []):
            if blk.start <= period <= blk.end:
                return blk
        return None

    def _show_cell_menu(self, pos):
        idx = self.timetable.indexAt(pos)
        if not idx.isValid():
            return
        row, col = idx.row(), idx.column()
        if col < 1:
            return
        blk = self._block_at(col - 1, row + 1)
        if not blk:
            return

        # 同一门课可能因多地点/多周次段在格内出现多次，菜单按课程去重
        courses = []
        for it in blk.items:
            if not any(it.course is c for c in courses):
                courses.append(it.course)
        self._make_cell_menu(courses).exec(
            self.timetable.viewport().mapToGlobal(pos))

    def _make_cell_menu(self, courses):
        """构建课表格右键菜单（六种复制 + 重复课程 + 撤销更改）。"""
        menu = QMenu(self)
        if len(courses) == 1:
            add_copy_actions(menu, courses, self._copy)
        else:
            # 同一格多门课：每门课一个子菜单，保留逐门复制的能力
            for course in courses:
                name = (course.get("kcmc", "")
                        or course.get("jxbmc", "") or "课程")
                submenu = QMenu(str(name).replace("&", "&&"), menu)
                add_copy_actions(submenu, [course], self._copy)
                menu.addMenu(submenu)
            menu.addSeparator()
            # 原有的“复制全部重复课程信息”保留
            all_text = "\n".join(
                f"{c.get('kcmc', '')}\t{c.get('jxbmc', '')}"
                for c in courses)
            all_action = QAction("复制全部（课程名 / 教学班）", menu)
            all_action.triggered.connect(
                lambda _=False, t=all_text: self._copy(t))
            menu.addAction(all_action)
        menu.addSeparator()
        undo_action = QAction("撤销更改", menu)
        undo_action.setEnabled(self._needs_undo(courses))
        undo_action.triggered.connect(
            lambda _=False, cs=list(courses): self.undo_requested.emit(cs))
        menu.addAction(undo_action)
        return menu

    def _needs_undo(self, courses):
        """这些课程是否与教务已选状态不一致（与另外两个右键菜单一致）。"""
        field = self._config.course.get("key_field", "jxbmc")

        def key(course):
            return str(course.get(field) or "").strip()

        jiaowu = load_courses_from_file(
            self._config.files.get("jiaowu_courses", "jiaowu_schedule.json"))
        if not jiaowu:
            return False
        jiaowu_keys = {key(c) for c in jiaowu if key(c)}
        selected_keys = {key(c) for c in self._courses if key(c)}
        return any((key(c) in selected_keys) != (key(c) in jiaowu_keys)
                   for c in courses if key(c))

    @staticmethod
    def _copy(text):
        if text:
            QApplication.clipboard().setText(str(text))

    # ---- 导出 KillCourse 配置（明文，必须提醒用户勿分享）----

    def _jiaowu_courses(self):
        """读取教务已选课，用于生成“退选”项；文件缺失时返回空列表。"""
        return load_courses_from_file(
            self._config.files.get("jiaowu_courses", "jiaowu_schedule.json"))

    def _killcourse_conflict_keys(self):
        keys = set()
        for desc in self._build_conflict_report():
            for course in desc.get("courses", []):
                key = str(course.get("jxbmc") or "").strip()
                if key:
                    keys.add(key)
        return keys

    def _ask_killcourse_time(self):
        """弹窗选择抢课时间；取消返回 None，立即开始返回空串。"""
        dlg = KillCourseTimeDialog(self)
        if not dlg.exec():
            return None
        return dlg.start_time_text()

    def _build_killcourse_config(self, start_time):
        """构建配置并处理空结果；失败或无动作时返回 None。"""
        try:
            data, stats = build_config(
                self._config, self._courses, self._jiaowu_courses(),
                self._killcourse_conflict_keys(), start_time=start_time)
        except KillCourseExportError as e:
            QMessageBox.warning(self, "无法导出 KillCourse 配置", str(e))
            return None
        if not stats["select"] and not stats["drop"]:
            reasons = []
            if stats["conflict"]:
                reasons.append(
                    f"{stats['conflict']} 门补选课程存在时间冲突")
            if stats["skipped"]:
                reasons.append(
                    f"{stats['skipped']} 门课程学年学期不匹配")
            if reasons:
                detail = ("没有可导出的补选 / 退选课程：\n"
                          + "；".join(reasons) + "。\n请调整后重试。")
            else:
                detail = ("当前没有待补选 / 待退选的课程。\n"
                          "补选指本地已选、教务未选；"
                          "退选指教务已选、本地未选。")
            QMessageBox.information(self, "没有可导出的课程", detail)
            return None
        return data, stats

    def _confirm_killcourse(self, stats, start_time, action, target=None):
        """明文警告 + 数量/时间确认；action 为「导出」或「发射」。"""
        notes = []
        if not stats["account_ready"]:
            notes.append(
                "注意：当前没有完整的教务系统账号，导出的配置无法直接使用。")
        if stats["conflict"]:
            notes.append(
                f"已跳过 {stats['conflict']} 门存在时间冲突的补选课程。")
        if stats["skipped"]:
            notes.append(
                f"已跳过 {stats['skipped']} 门学年学期不匹配的课程。")
        start_label = start_time or "立即开始（当前时间）"
        notes.append(f"KillCourse 开始时间：{start_label}")
        extra = ("\n" + "\n".join(notes) + "\n") if notes else ""

        launch = action == "发射"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("请勿分享此配置文件")
        box.setText("即将启动 KillCourse（明文配置，请勿分享）"
                    if launch else
                    "即将导出 KillCourse 配置（明文，请勿分享）")
        target_line = ""
        if launch and target is not None:
            target_line = (f"将覆写 {target / 'config.json'} 并启动 KillCourse。\n")
        box.setInformativeText(
            f"将写入 {stats['select']} 门补选课程（值为 1）和 "
            f"{stats['drop']} 门退选课程（值为 0）。\n"
            f"{target_line}"
            f"{extra}\n"
            "文件中的账号、密码、Cookie 与 SMTP 授权码以明文保存，"
            "任何拿到它的人都能登录你的账号。\n"
            "KillCourse 导入后会自动加密保存，但导出文件本身仍是明文。\n\n"
            "请勿通过聊天、网盘、GitHub 等任何方式分享或上传此文件。")
        continue_button = box.addButton(
            "继续并发射" if launch else "继续导出", QMessageBox.AcceptRole)
        cancel_button = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel_button)
        box.setEscapeButton(cancel_button)
        box.exec()
        return box.clickedButton() is continue_button

    def _export_killcourse(self):
        """弹窗配置抢课时间后导出 KillCourse config.json。"""
        start_time = self._ask_killcourse_time()
        if start_time is None:
            return
        prepared = self._build_killcourse_config(start_time)
        if prepared is None:
            return
        data, stats = prepared
        if not self._confirm_killcourse(stats, start_time, "导出"):
            return

        kc_dir = str((self._config.killcourse or {}).get("dir") or "").strip()
        default_path = (str(Path(kc_dir).expanduser() / "config.json")
                        if kc_dir else _default_killcourse_path())
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 KillCourse 配置（明文，请勿分享）",
            default_path, "JSON 文件 (*.json)")
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        # 程序当前目录是 ~/.shiori，防止把 shiori 自己的配置覆盖掉
        try:
            same_file = (Path(path).resolve()
                         == Path(self._config.config_file).resolve())
        except OSError:
            same_file = False
        if same_file:
            QMessageBox.warning(
                self, "不能覆盖 Shiori 配置",
                "所选路径是 Shiori 自己的 config.json，"
                "请换一个目录或文件名。")
            return

        try:
            save_config(path, data)
        except OSError as e:
            logger.error("导出 KillCourse 配置失败：%s", e)
            self._set_export_status(False, f"导出失败：{e}")
            QMessageBox.critical(self, "导出失败", f"无法写入文件：\n{e}")
            return

        hint = f"KillCourse 配置已导出：{path}（明文，请勿分享）"
        if Path(path).name != "config.json":
            hint += "；请重命名为 config.json 并放入 KillCourse 目录"
        else:
            hint += "；请放入 KillCourse 目录"
        self._set_export_status(False, hint)

    def _launch_killcourse(self):
        """覆写 KillCourse 目录下的 config.json 并启动程序。"""
        kc = self._config.killcourse or {}
        dir_text = str(kc.get("dir") or "").strip()
        if not dir_text:
            QMessageBox.warning(
                self, "未配置 KillCourse 目录",
                "请先在 设置 → KillCourse 中填写 KillCourse 程序目录。\n"
                "目录中需包含 KillCourse 可执行文件（HDU-KillCourse / "
                "KillCourse 等）。")
            return
        directory = Path(dir_text).expanduser()
        try:
            find_executable(directory)
        except KillCourseLaunchError as e:
            QMessageBox.warning(self, "无法启动 KillCourse", str(e))
            return

        start_time = self._ask_killcourse_time()
        if start_time is None:
            return
        prepared = self._build_killcourse_config(start_time)
        if prepared is None:
            return
        data, stats = prepared
        if not self._confirm_killcourse(
                stats, start_time, "发射", directory):
            return

        target = directory / "config.json"
        try:
            save_config(target, data)
        except OSError as e:
            logger.error("写入 KillCourse 配置失败：%s", e)
            QMessageBox.critical(
                self, "发射失败", f"无法写入配置：\n{target}\n{e}")
            return

        log_path = self._killcourse_log_path()
        try:
            proc, exe, log_used = launch(directory, log_path)
        except KillCourseLaunchError as e:
            logger.error("启动 KillCourse 失败：%s", e)
            QMessageBox.critical(self, "发射失败", str(e))
            return

        self._launch_proc = proc
        self._launch_log = log_used
        self._launch_polls = 0
        self.launch_button.setEnabled(False)
        self._set_export_status(
            False, f"KillCourse 已启动：{exe.name}，正在读取访问地址…")
        self._launch_timer.start(1200)

    def _killcourse_log_path(self):
        log_file = str(self._config.log.get("file", "logs/shiori.log"))
        return Path(log_file).parent / "killcourse-launch.log"

    def _poll_killcourse_url(self):
        log_path = self._launch_log
        if log_path is None:
            return
        url = read_url(log_path)
        if url:
            self._finish_killcourse_launch()
            self._set_export_status(False, "KillCourse 已启动")
            self._show_killcourse_launched(url, log_path)
            return
        proc = self._launch_proc
        if proc is not None and proc.poll() is not None:
            self._finish_killcourse_launch()
            self._set_export_status(False, "KillCourse 启动后退出，请查看日志")
            self._show_killcourse_launch_failed(log_path)
            return
        self._launch_polls += 1
        if self._launch_polls >= 5:
            self._finish_killcourse_launch()
            self._set_export_status(
                False, "KillCourse 已启动，但未读取到访问地址")
            self._show_killcourse_launched("", log_path)
            return
        self._launch_timer.start(1200)

    def _finish_killcourse_launch(self):
        self._launch_log = None
        self._launch_proc = None
        self.launch_button.setEnabled(True)

    def _show_killcourse_launched(self, url, log_path):
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle("KillCourse 已启动")
        box.setText("KillCourse 已启动")
        if url:
            box.setInformativeText(
                f"访问地址：\n{url}\n\n"
                "该地址包含访问令牌，请勿分享。")
            open_button = box.addButton("打开配置页面",
                                        QMessageBox.AcceptRole)
            box.addButton("关闭", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is open_button:
                QDesktopServices.openUrl(QUrl(url))
        else:
            box.setInformativeText(
                "已启动 KillCourse，但暂未读取到访问地址。\n"
                f"请查看启动日志：{log_path}")
            box.exec()

    def _show_killcourse_launch_failed(self, log_path):
        tail = read_log_tail(log_path, 20)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("KillCourse 启动失败")
        box.setText("KillCourse 启动后立即退出，请检查程序与配置。")
        box.setInformativeText(f"启动日志：{log_path}")
        if tail:
            box.setDetailedText(tail)
        box.exec()

    # ---- 导出（PNG，直接渲染 QTableWidget）----

    def _stop_export(self):
        """窗口关闭时确保编码线程结束，避免 QThread 析构时仍运行导致崩溃。
        线程结束后 finished -> deleteLater 可能已删掉 C++ 对象，此时 Python
        侧仍持有失效包装器，调用任意方法会抛 RuntimeError，需安全处理。
        """
        if getattr(self, "_launch_timer", None) is not None:
            self._launch_timer.stop()
        thread = self._export_thread
        if thread is None:
            return
        try:
            running = thread.isRunning()
        except RuntimeError:
            self._export_thread = None
            self._export_worker = None
            return
        if not running:
            self._export_thread = None
            self._export_worker = None
            return
        # 断开完成回调，防止在已销毁的控件上更新 UI
        if self._export_worker is not None:
            try:
                self._export_worker.finished.disconnect()
            except RuntimeError:
                pass
        thread.quit()
        thread.wait(10000)
        self._export_thread = None
        self._export_worker = None


    def _set_export_status(self, busy: bool, hint: str):
        """
        通过主窗口常驻状态栏反馈导出进度与提示。
        导出渲染在主线程会短暂阻塞，调用前先 processEvents 让进度条/提示立即绘制。
        """
        win = self.window()
        if hasattr(win, "set_progress_busy"):
            win.set_progress_busy(busy)
        if hasattr(win, "set_hint"):
            win.set_hint(hint)
        QApplication.processEvents()

    def _export(self):
        if not self._courses:
            return
        # 导出前触发一次个人课表在线更新（由主窗口异步执行，不阻塞导出）
        self.export_started.emit()
        path, _ = QFileDialog.getSaveFileName(
            self, "导出课表图片", "课表.png", "PNG 图片 (*.png)")
        if not path:
            return
        if not path.lower().endswith(".png"):
            path += ".png"
        # 立即反馈：渲染在主线程会短暂阻塞，先显示进度条与提示
        self._set_export_status(True, "正在导出…")
        # GUI 线程渲染高分辨率位图（触及 QTableWidget，必须在主线程）
        image = self._render_to_image(self._config.export.get("scale", 1))
        if image.isNull():
            self._set_export_status(False, "导出失败：无法渲染")
            return
        self._start_export(image, path)

    def _start_export(self, image, path):
        """在后台线程完成 PNG 编码，避免阻塞 UI。进度条保持不确定模式。"""
        self.export_menu_button.setEnabled(False)
        self.export_menu_button.setText("导出中…")
        self._export_worker = _ExportWorker(image, path)
        self._export_thread = QThread()
        self._export_worker.moveToThread(self._export_thread)
        self._export_thread.started.connect(self._export_worker.run)
        self._export_worker.finished.connect(self._on_export_done)
        self._export_worker.finished.connect(self._export_thread.quit)
        self._export_thread.finished.connect(self._export_thread.deleteLater)
        self._export_thread.finished.connect(self._export_worker.deleteLater)
        self._export_thread.start()

    def _on_export_done(self, path):
        self.export_menu_button.setEnabled(True)
        self.export_menu_button.setText("导出为 ▾")
        self._set_export_status(False, "已导出：" + path if path else "导出失败")

    # ---- 表格 -> 高分辨率 QImage ----

    def _full_content_size(self):
        table = self.timetable
        cols = [c for c in range(table.columnCount())
                if not table.isColumnHidden(c)]
        hh = table.horizontalHeader()
        full_w = sum(table.columnWidth(c) for c in cols)
        full_h = hh.height() + sum(table.rowHeight(r)
                                    for r in range(table.rowCount()))
        return full_w, full_h

    def _render_to_image(self, scale):
        """以 scale 倍超采样渲染整张课表（含表头与合并格）为 QImage。"""
        full_w, full_h = self._full_content_size()
        if full_w <= 0 or full_h <= 0:
            return QImage()
        image = QImage(full_w * scale, full_h * scale,
                       QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.white)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.scale(scale, scale)
        self._render_table_into(painter)
        painter.end()
        return image

    def _render_table_into(self, painter):
        """暂时撑开表格、关掉滚动条，使 viewport 露出全部内容再渲染到 painter。"""
        table = self.timetable
        full_w, full_h = self._full_content_size()
        layout = self.layout()
        hsb = table.horizontalScrollBarPolicy()
        vsb = table.verticalScrollBarPolicy()
        old_size = table.size()
        table.setUpdatesEnabled(False)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        if layout is not None:
            layout.setEnabled(False)
        table.resize(full_w, full_h)
        table.setUpdatesEnabled(True)
        table.viewport().repaint()
        table.render(painter, QPoint(0, 0))
        # 还原
        table.resize(old_size)
        table.setHorizontalScrollBarPolicy(hsb)
        table.setVerticalScrollBarPolicy(vsb)
        if layout is not None:
            layout.setEnabled(True)


class _ExportWorker(QObject):
    """后台 PNG 编码（不触及 widget，可安全在工作线程运行）。"""

    finished = Signal(str)  # 成功为文件路径，失败为 ""

    def __init__(self, image, path):
        super().__init__()
        self._image = image
        self._path = path

    def run(self):
        try:
            self._image.save(self._path, "PNG")
        except Exception:
            logger.exception("导出 PNG 失败：%s", self._path)
            self.finished.emit("")
            return
        logger.info("课表已导出到 %s", self._path)
        self.finished.emit(self._path)
