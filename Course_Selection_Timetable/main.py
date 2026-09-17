from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Iterable

import requests
from PySide6 import QtCore, QtGui, QtWidgets


DAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
DAY_NAMES = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7}
CATEGORY_COLORS = {
    "公必": "#ff7c8b",
    "公选": "#47bea2",
    "专必": "#ef64c1",
    "专选": "#65a7d7",
    "荣誉课程": "#873d95",
    "跨专业": "#ff7b21",
}
STATUS_LABELS = {
    "selected": "已选",
    "pending": "待筛选",
    "available": "未选",
    "withdrawn": "已退课",
    "failed": "失败",
}


@dataclass
class ScheduleSlot:
    week_start: int
    week_end: int
    day: int
    period_start: int
    period_end: int
    teacher: str = ""
    location: str = ""

    def week_text(self) -> str:
        return f"{self.week_start}-{self.week_end}周" if self.week_start != self.week_end else f"第{self.week_start}周"

    def period_text(self) -> str:
        if self.period_start == self.period_end:
            return f"第{self.period_start}节"
        return f"第{self.period_start}-{self.period_end}节"


@dataclass
class Course:
    course_id: str
    code: str
    name: str
    category: str
    source: str
    credits: float
    assessment: str
    department: str
    class_id: str
    seats: int
    remaining: int
    status: str
    schedules: list[ScheduleSlot] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    favorite: bool = False

    @property
    def title(self) -> str:
        return f"{self.code}-{self.name}"


def slot(weeks: tuple[int, int], day: int, start: int, end: int, teacher: str, location: str) -> ScheduleSlot:
    return ScheduleSlot(weeks[0], weeks[1], day, start, end, teacher, location)


def sample_courses() -> list[Course]:
    """离线演示数据，字段按照 Chrome 中观察到的选课卡片组织。"""
    return [
        Course("202611929", "AR034", "五线谱读谱视唱", "公必", "校级公选", 2, "考查", "艺术学院", "202611929", 50, 50, "selected", [
            slot((1, 8), 3, 9, 11, "陈颖", "南校园 艺术学院楼104栋407"),
            slot((10, 13), 3, 9, 11, "陈颖", "南校园 艺术学院楼104栋407"),
        ], ["公共艺术课程", "非贯通课"]),
        Course("202616304", "ISE113", "程序设计基础（含实验）", "专必", "本专业", 3, "考试", "智能工程学院", "202616304", 70, 70, "selected", [
            slot((1, 17), 2, 5, 6, "黄敏", "南校园 第二教学楼2217"),
            slot((1, 17), 3, 1, 2, "黄敏", "南校园 园东区106栋206室"),
        ], ["结课考试"]),
        Course("202616306", "ISE130", "线性代数", "专必", "本专业", 3, "考试", "智能工程学院", "202616306", 170, 169, "pending", [
            slot((1, 9), 1, 9, 10, "朱彬", "南校园 第五教学楼(逸夫楼)逸502"),
            slot((1, 17), 5, 3, 4, "朱彬", "南校园 第五教学楼(逸夫楼)逸502"),
        ], ["结课考试"]),
        Course("202616308", "ISE143", "大学物理（工）", "专必", "本专业", 4, "考试", "智能工程学院", "202616308", 170, 170, "pending", [
            slot((1, 17), 1, 1, 2, "李廷勋", "南校园 第一教学楼1308"),
            slot((1, 17), 4, 3, 4, "李廷勋", "南校园 第一教学楼1308"),
        ], ["结课考试"]),
        Course("202617603", "FL1248", "文本细读与实证研究——日本经典文学作品的阅读与批评方法", "公选", "校级公选", 2, "考查", "外国语学院", "202617603", 60, 60, "pending", [
            slot((1, 8), 4, 9, 11, "邢亚南", "南校园 善思堂M527"),
            slot((10, 12), 4, 9, 11, "邢亚南", "南校园 善思堂M527"),
        ], ["校区特色通识课"]),
        Course("202618274", "PE101", "体育", "公必", "本专业", 1, "考查", "体育部", "202618274", 40, 39, "pending", [
            slot((1, 8), 4, 5, 6, "刘思华", "南校园"),
            slot((10, 17), 4, 5, 6, "刘思华", "南校园"),
        ], ["排球+刘思华"]),
        Course("202613539", "MAR123", "习近平新时代中国特色社会主义思想概论", "公必", "校级公选", 3, "考试", "马克思主义学院", "202613539", 100, 100, "pending", [
            slot((1, 8), 2, 9, 11, "林进平", "南校园 第四教学楼(丰盛堂)丰C202"),
            slot((10, 17), 2, 9, 11, "林进平", "南校园 第四教学楼(丰盛堂)丰C202"),
        ], ["结课考试"]),
        Course("202615515", "AA110", "工科数学分析Ⅰ", "跨专业", "跨专业", 5, "考试", "航空航天学院", "202615515", 10, 10, "available", [
            slot((1, 5), 1, 2, 4, "陈衍茂", "南校园 第二教学楼2115"),
            slot((1, 17), 5, 5, 7, "陈衍茂", "南校园 第二教学楼2216"),
            slot((6, 17), 1, 1, 2, "陈衍茂", "南校园 第二教学楼2115"),
        ], ["筛选"]),
        Course("202615516", "AA1701", "线性代数", "跨专业", "跨专业", 3, "考试", "数学学院", "202615516", 80, 74, "available", [
            slot((1, 17), 1, 9, 10, "周老师", "南校园 第二教学楼2207"),
            slot((1, 17), 4, 3, 4, "周老师", "南校园 第二教学楼2207"),
        ], ["与 ISE130 同时段示例"]),
        Course("202615517", "AA172", "程序设计基础", "跨专业", "跨专业", 3, "考试", "计算机学院", "202615517", 70, 70, "available", [
            slot((1, 17), 2, 5, 6, "张老师", "南校园 第二教学楼2101"),
        ], ["与 ISE113 同时段示例"]),
        Course("202616305", "ISE120", "新生研讨课：智能科技前沿", "专选", "本专业", 1, "考查", "智能工程学院", "202616305", 36, 36, "pending", [
            slot((6, 6), 5, 9, 9, "周少锐", "南校园 第六教学楼6309"),
            slot((6, 6), 5, 10, 11, "周少锐", "南校园 第六教学楼6309"),
            slot((7, 14), 5, 9, 11, "王帅", "南校园 第六教学楼6309"),
        ], ["新生研讨"]),
        Course("202617733", "PUB1601", "心理健康教育（上）", "公必", "本专业", 1, "考查", "心理健康教育咨询中心", "202617733", 90, 90, "pending", [
            slot((10, 10), 2, 1, 4, "龚艳", "南校园"),
        ], ["情绪调节"]),
        Course("202619001", "HON101", "荣誉课程导论", "荣誉课程", "本专业", 2, "考查", "教务部", "202619001", 30, 26, "available", [
            slot((1, 17), 6, 1, 2, "教务部教师", "南校园"),
        ], ["荣誉课程"], False),
    ]


def as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_range(value: Any, default_start: int, default_end: int) -> tuple[int, int]:
    if isinstance(value, (list, tuple)) and value:
        start = as_int(value[0], default_start)
        end = as_int(value[1] if len(value) > 1 else value[0], start)
        return min(start, end), max(start, end)
    nums = [int(x) for x in re.findall(r"\d+", str(value or ""))]
    if not nums:
        return default_start, default_end
    return min(nums[0], nums[-1]), max(nums[0], nums[-1])


def parse_day(value: Any) -> int:
    if isinstance(value, int):
        return max(1, min(7, value))
    text = str(value or "")
    for char, number in DAY_NAMES.items():
        if char in text:
            return number
    return as_int(value, 1)


def parse_slot(item: Any) -> ScheduleSlot:
    if isinstance(item, str):
        match = re.search(
            r"(?P<w1>\d+)(?:-(?P<w2>\d+))?\s*每周?星期(?P<day>[一二三四五六日天])\s*第(?P<p1>\d+)节(?:-第(?P<p2>\d+)节)?",
            item,
        )
        if match:
            w1 = as_int(match.group("w1"), 1)
            w2 = as_int(match.group("w2"), w1)
            p1 = as_int(match.group("p1"), 1)
            p2 = as_int(match.group("p2"), p1)
            return ScheduleSlot(w1, w2, DAY_NAMES[match.group("day")], p1, p2, "", item)
        return ScheduleSlot(1, 17, 1, 1, 1, "", item)
    item = item if isinstance(item, dict) else {}
    w1, w2 = parse_range(item.get("weeks", item.get("week", "")), 1, 17)
    if "week_start" in item or "startWeek" in item:
        w1 = as_int(item.get("week_start", item.get("startWeek")), w1)
        w2 = as_int(item.get("week_end", item.get("endWeek", w1)), w2)
    p1, p2 = parse_range(item.get("periods", item.get("period", "")), 1, 1)
    if "period_start" in item or "startPeriod" in item:
        p1 = as_int(item.get("period_start", item.get("startPeriod")), p1)
        p2 = as_int(item.get("period_end", item.get("endPeriod", p1)), p2)
    return ScheduleSlot(
        min(w1, w2), max(w1, w2), parse_day(item.get("day", item.get("weekday", 1))),
        min(p1, p2), max(p1, p2), str(item.get("teacher", item.get("instructor", ""))),
        str(item.get("location", item.get("address", ""))),
    )


def normalize_courses(raw: Any) -> list[Course]:
    if isinstance(raw, dict):
        for key in ("courses", "courseList", "items", "data"):
            if isinstance(raw.get(key), list):
                raw = raw[key]
                break
    if not isinstance(raw, list):
        raise ValueError("数据必须是课程数组，或包含 courses/items/data 数组的 JSON 对象")
    courses: list[Course] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        code = str(item.get("code", item.get("courseCode", item.get("course_id", f"COURSE{index + 1}"))))
        name = str(item.get("name", item.get("courseName", item.get("title", code))))
        if "-" in name and not item.get("name") and not item.get("courseName"):
            code, name = name.split("-", 1)
        schedules = item.get("schedules", item.get("schedule", item.get("times", [])))
        if isinstance(schedules, (dict, str)):
            schedules = [schedules]
        courses.append(Course(
            str(item.get("id", item.get("classId", item.get("class_id", f"{code}-{index + 1}")))),
            code, name,
            str(item.get("category", item.get("kind", "未分类"))),
            str(item.get("source", item.get("type", "本专业"))),
            as_float(item.get("credits", item.get("credit", 0))),
            str(item.get("assessment", item.get("examType", "未标明"))),
            str(item.get("department", item.get("college", ""))),
            str(item.get("class_id", item.get("classId", item.get("id", "")))),
            as_int(item.get("seats", item.get("capacity", 0)), 0),
            as_int(item.get("remaining", item.get("vacancies", item.get("left", 0))), 0),
            str(item.get("status", "available")),
            [parse_slot(x) for x in schedules],
            [str(x) for x in item.get("tags", [])] if isinstance(item.get("tags", []), list) else [str(item.get("tags"))],
            bool(item.get("favorite", False)),
        ))
    if not courses:
        raise ValueError("没有解析到有效课程")
    return courses


def slots_conflict(a: ScheduleSlot, b: ScheduleSlot) -> bool:
    return (
        a.day == b.day
        and a.week_start <= b.week_end and b.week_start <= a.week_end
        and a.period_start <= b.period_end and b.period_start <= a.period_end
    )


def course_conflicts(course: Course, selected: Iterable[Course]) -> list[Course]:
    conflicts: list[Course] = []
    for other in selected:
        if other.course_id == course.course_id:
            continue
        if any(slots_conflict(a, b) for a in course.schedules for b in other.schedules):
            conflicts.append(other)
    return conflicts


class FetchWorker(QtCore.QThread):
    succeeded = QtCore.Signal(object)
    failed = QtCore.Signal(str)

    def __init__(self, url: str, username: str, password: str) -> None:
        super().__init__()
        self.url = url
        self.username = username
        self.password = password

    def run(self) -> None:
        try:
            response = requests.get(
                self.url,
                auth=(self.username, self.password),
                headers={"Accept": "application/json"},
                timeout=15,
            )
            response.raise_for_status()
            self.succeeded.emit(response.json())
        except Exception as exc:  # network details are shown only to the user who clicked load
            self.failed.emit(str(exc))
        finally:
            self.username = ""
            self.password = ""


class CredentialPanel(QtWidgets.QFrame):
    loaded = QtCore.Signal(object, str)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("credentialPanel")
        self.worker: FetchWorker | None = None
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(8)

        head = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("凭据与课程数据")
        title.setObjectName("panelTitle")
        head.addWidget(title)
        head.addWidget(QtWidgets.QLabel("需要用户手动提供；不会自动读取 Chrome 会话"))
        head.addStretch()
        self.security = QtWidgets.QLabel("只读预览 · 不提交选课")
        self.security.setObjectName("securityBadge")
        head.addWidget(self.security)
        root.addLayout(head)

        form = QtWidgets.QGridLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(7)
        self.term = QtWidgets.QLineEdit("2026-1")
        self.term.setReadOnly(True)
        self.username = QtWidgets.QLineEdit()
        self.username.setPlaceholderText("请输入教务系统账号")
        self.password = QtWidgets.QLineEdit()
        self.password.setEchoMode(QtWidgets.QLineEdit.Password)
        self.password.setPlaceholderText("请输入密码")
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem("离线示例数据", "demo")
        self.mode.addItem("用户粘贴 JSON", "json")
        self.mode.addItem("用户提供 JSON 接口", "remote")
        self.endpoint = QtWidgets.QLineEdit()
        self.endpoint.setPlaceholderText("仅在用户提供 JSON 接口模式填写 https://...")
        self.json_box = QtWidgets.QPlainTextEdit()
        self.json_box.setPlaceholderText('{"courses": [{"id": "...", "code": "...", "name": "...", "category": "公必", "source": "本专业", "status": "available", "schedules": [{"weeks": "1-17", "day": 1, "periods": "1-2", "teacher": "", "location": ""}]}]}')
        self.json_box.setMaximumHeight(84)
        self.json_box.setVisible(False)
        form.addWidget(QtWidgets.QLabel("学期"), 0, 0)
        form.addWidget(self.term, 0, 1)
        form.addWidget(QtWidgets.QLabel("账号"), 0, 2)
        form.addWidget(self.username, 0, 3)
        form.addWidget(QtWidgets.QLabel("密码"), 0, 4)
        form.addWidget(self.password, 0, 5)
        form.addWidget(QtWidgets.QLabel("数据方式"), 0, 6)
        form.addWidget(self.mode, 0, 7)
        form.addWidget(QtWidgets.QLabel("数据地址"), 1, 0)
        form.addWidget(self.endpoint, 1, 1, 1, 7)
        form.addWidget(self.json_box, 2, 0, 1, 8)
        root.addLayout(form)

        actions = QtWidgets.QHBoxLayout()
        self.load_button = QtWidgets.QPushButton("读取课程数据")
        self.load_button.setObjectName("primaryButton")
        self.clear_button = QtWidgets.QPushButton("清空凭据")
        self.status = QtWidgets.QLabel("尚未载入数据")
        self.status.setObjectName("mutedLabel")
        actions.addWidget(self.load_button)
        actions.addWidget(self.clear_button)
        actions.addWidget(self.status)
        actions.addStretch()
        root.addLayout(actions)

        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.load_button.clicked.connect(self._load)
        self.clear_button.clicked.connect(self.clear)
        self._mode_changed()

    def _mode_changed(self) -> None:
        mode = self.mode.currentData()
        self.json_box.setVisible(mode == "json")
        self.endpoint.setVisible(mode == "remote")

    def clear(self) -> None:
        self.username.clear()
        self.password.clear()
        self.endpoint.clear()
        self.json_box.clear()
        self.status.setText("凭据和临时数据入口已清空")

    def _load(self) -> None:
        username = self.username.text().strip()
        password = self.password.text()
        if not username or not password:
            self.status.setText("请先输入账号和密码")
            return
        mode = self.mode.currentData()
        if mode == "demo":
            self.username.clear()
            self.password.clear()
            self.status.setText("已载入离线示例课程；凭据未保存")
            self.loaded.emit(sample_courses(), "离线示例")
            return
        if mode == "json":
            try:
                raw = json.loads(self.json_box.toPlainText())
                courses = normalize_courses(raw)
            except Exception as exc:
                self.status.setText(f"JSON 解析失败：{exc}")
                return
            self.username.clear()
            self.password.clear()
            self.status.setText(f"已载入 {len(courses)} 门用户数据；凭据未保存")
            self.loaded.emit(courses, "用户 JSON")
            return
        url = self.endpoint.text().strip()
        if not re.match(r"^https?://", url):
            self.status.setText("请提供 http(s) JSON 接口地址")
            return
        self.load_button.setEnabled(False)
        self.status.setText("正在读取用户指定接口……")
        self.worker = FetchWorker(url, username, password)
        self.worker.succeeded.connect(self._remote_succeeded)
        self.worker.failed.connect(self._remote_failed)
        self.worker.finished.connect(lambda: self.load_button.setEnabled(True))
        self.worker.start()

    def _remote_succeeded(self, raw: object) -> None:
        try:
            courses = normalize_courses(raw)
        except Exception as exc:
            self.status.setText(f"接口数据格式错误：{exc}")
            return
        self.username.clear()
        self.password.clear()
        self.status.setText(f"已载入 {len(courses)} 门用户数据；凭据未保存")
        self.loaded.emit(courses, "用户接口")

    def _remote_failed(self, message: str) -> None:
        self.username.clear()
        self.password.clear()
        self.status.setText(f"读取失败：{message}")


class SegmentBar(QtWidgets.QWidget):
    changed = QtCore.Signal(str)

    def __init__(self, options: list[str], parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.layout_ = QtWidgets.QHBoxLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(7)
        self.options: list[str] = []
        self.buttons: dict[str, QtWidgets.QPushButton] = {}
        self.current = ""
        self.set_options(options)

    def set_options(self, options: list[str], current: str | None = None) -> None:
        while self.layout_.count():
            item = self.layout_.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.options = options
        self.buttons.clear()
        self.current = current if current in options else (options[0] if options else "")
        for option in options:
            button = QtWidgets.QPushButton(option)
            button.setObjectName("segmentButton")
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, value=option: self._clicked(value))
            self.layout_.addWidget(button)
            self.buttons[option] = button
        self.layout_.addStretch()
        self._sync()

    def _clicked(self, value: str) -> None:
        self.current = value
        self._sync()
        self.changed.emit(value)

    def _sync(self) -> None:
        for value, button in self.buttons.items():
            button.setChecked(value == self.current)


class AdvancedQueryPanel(QtWidgets.QFrame):
    """按真实页面高级查询字段提供本地筛选，不发送额外请求。"""

    changed = QtCore.Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("advancedQuery")
        layout = QtWidgets.QGridLayout(self)
        layout.setContentsMargins(8, 7, 8, 7)
        layout.setHorizontalSpacing(8)
        layout.setVerticalSpacing(6)
        self.campus = QtWidgets.QComboBox()
        self.campus.addItems(["全部", "南校园", "东校园", "珠海校区", "深圳校区"])
        self.weekday = QtWidgets.QComboBox()
        self.weekday.addItems(["全部"] + DAYS)
        self.period = QtWidgets.QComboBox()
        self.period.addItems(["全部"] + [f"第{i}-{i + 1}节" for i in range(1, 12)])
        self.department = QtWidgets.QLineEdit()
        self.department.setPlaceholderText("开课单位")
        self.teacher = QtWidgets.QLineEdit()
        self.teacher.setPlaceholderText("任课教师")
        self.language = QtWidgets.QComboBox()
        self.language.addItems(["全部", "中文", "英文"])
        self.feature = QtWidgets.QComboBox()
        self.feature.addItems(["全部", "校区特色通识课", "公共艺术课程", "荣誉课程"])
        fields = [
            ("上课校区", self.campus), ("星期", self.weekday), ("节次", self.period),
            ("开课单位", self.department), ("任课教师", self.teacher),
            ("授课语言", self.language), ("特色课程类型", self.feature),
        ]
        for index, (label, widget) in enumerate(fields):
            row, column = divmod(index, 4)
            layout.addWidget(QtWidgets.QLabel(label), row * 2, column * 2)
            layout.addWidget(widget, row * 2 + 1, column * 2, 1, 2)
        for widget in (self.campus, self.weekday, self.period, self.language, self.feature):
            widget.currentIndexChanged.connect(self.changed)
        for widget in (self.department, self.teacher):
            widget.textChanged.connect(self.changed)
        self.setVisible(False)

    def reset(self) -> None:
        for widget in (self.campus, self.weekday, self.period, self.language, self.feature):
            widget.setCurrentIndex(0)
        self.department.clear()
        self.teacher.clear()

    def matches(self, course: Course) -> bool:
        if self.campus.currentText() != "全部" and not any(self.campus.currentText() in slot.location for slot in course.schedules):
            return False
        if self.weekday.currentText() != "全部":
            day = DAYS.index(self.weekday.currentText()) + 1
            if not any(slot.day == day for slot in course.schedules):
                return False
        if self.period.currentText() != "全部":
            nums = [int(x) for x in re.findall(r"\d+", self.period.currentText())]
            if not any(slot.period_start <= nums[0] and slot.period_end >= nums[-1] for slot in course.schedules):
                return False
        if self.department.text().strip() and self.department.text().strip().lower() not in course.department.lower():
            return False
        teachers = " ".join(slot.teacher for slot in course.schedules).lower()
        if self.teacher.text().strip() and self.teacher.text().strip().lower() not in teachers:
            return False
        if self.feature.currentText() != "全部" and self.feature.currentText() not in course.tags:
            return False
        return True


class CourseCard(QtWidgets.QFrame):
    togglePreview = QtCore.Signal(str)
    showDetails = QtCore.Signal(object)
    toggleFavorite = QtCore.Signal(str)

    def __init__(self, course: Course, previewed: bool, conflicts: list[Course], mode: str) -> None:
        super().__init__()
        self.course = course
        self.setObjectName("courseCard")
        root = QtWidgets.QHBoxLayout(self)
        root.setContentsMargins(14, 11, 12, 11)
        root.setSpacing(14)
        left = QtWidgets.QVBoxLayout()
        left.setSpacing(5)
        title_line = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel(course.title)
        title.setObjectName("courseTitle")
        title_line.addWidget(title)
        category = QtWidgets.QLabel(course.category)
        category.setObjectName("categoryBadge")
        category.setStyleSheet(f"background:{CATEGORY_COLORS.get(course.category, '#8a99a8')};")
        title_line.addWidget(category)
        status = QtWidgets.QLabel(STATUS_LABELS.get(course.status, course.status))
        status.setObjectName("statusBadge")
        status.setProperty("status", course.status)
        title_line.addWidget(status)
        title_line.addStretch()
        left.addLayout(title_line)
        meta = QtWidgets.QLabel(
            f"▦ {course.department}    ▣ {course.credits:g} 学分    ◇ {course.assessment}    "
            f"▤ 班号 {course.class_id}"
        )
        meta.setObjectName("metaLabel")
        left.addWidget(meta)
        if course.tags:
            tag_label = QtWidgets.QLabel("  ".join(f"#{x}" for x in course.tags))
            tag_label.setObjectName("tagLabel")
            left.addWidget(tag_label)
        schedule_box = QtWidgets.QVBoxLayout()
        schedule_box.setSpacing(2)
        for item in course.schedules:
            line = QtWidgets.QLabel(
                f"{item.teacher or '教师待定'}    {item.week_text()} {DAYS[item.day - 1]} {item.period_text()}    |    {item.location or '地点待定'}"
            )
            line.setObjectName("scheduleLine")
            schedule_box.addWidget(line)
        left.addLayout(schedule_box)
        if conflicts:
            names = "、".join(x.title for x in conflicts)
            conflict = QtWidgets.QLabel(f"时间冲突：{names}")
            conflict.setObjectName("conflictLabel")
            left.addWidget(conflict)
        root.addLayout(left, 1)

        metrics = QtWidgets.QVBoxLayout()
        metrics.setSpacing(2)
        metric_text = QtWidgets.QLabel(f"选上人数\n{course.seats - course.remaining}\n\n剩余空位\n{course.remaining}")
        metric_text.setAlignment(QtCore.Qt.AlignCenter)
        metric_text.setObjectName("metricLabel")
        metrics.addWidget(metric_text)
        root.addLayout(metrics)

        actions = QtWidgets.QVBoxLayout()
        action = QtWidgets.QPushButton("移出预览" if previewed else "加入预览")
        action.setObjectName("courseActionButton")
        action.clicked.connect(lambda: self.togglePreview.emit(course.course_id))
        details = QtWidgets.QPushButton("课程详情")
        details.setObjectName("detailsButton")
        details.clicked.connect(lambda: self.showDetails.emit(course))
        favorite = QtWidgets.QPushButton("★" if course.favorite else "☆")
        favorite.setToolTip("取消收藏" if course.favorite else "收藏课程")
        favorite.setObjectName("favoriteButton")
        favorite.clicked.connect(lambda: self.toggleFavorite.emit(course.course_id))
        actions.addWidget(action)
        actions.addWidget(details)
        actions.addWidget(favorite)
        actions.addStretch()
        root.addLayout(actions)


class CourseListPanel(QtWidgets.QFrame):
    togglePreview = QtCore.Signal(str)
    showDetails = QtCore.Signal(object)
    toggleFavorite = QtCore.Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("courseListPanel")
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.count_label = QtWidgets.QLabel()
        self.count_label.setObjectName("listCount")
        root.addWidget(self.count_label)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.container = QtWidgets.QWidget()
        self.cards = QtWidgets.QVBoxLayout(self.container)
        self.cards.setContentsMargins(0, 0, 6, 0)
        self.cards.setSpacing(9)
        self.cards.addStretch()
        self.scroll.setWidget(self.container)
        root.addWidget(self.scroll, 1)

    def set_courses(self, courses: list[Course], selected: list[Course], mode: str) -> None:
        while self.cards.count():
            item = self.cards.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        selected_ids = {x.course_id for x in selected}
        self.count_label.setText(f"共 {len(courses)} 门课程" if courses else "没有符合条件的课程")
        for course in courses:
            conflicts = course_conflicts(course, selected) if course.course_id in selected_ids or mode == "preview" else course_conflicts(course, selected)
            card = CourseCard(course, course.course_id in selected_ids, conflicts, mode)
            card.togglePreview.connect(self.togglePreview)
            card.showDetails.connect(self.showDetails)
            card.toggleFavorite.connect(self.toggleFavorite)
            self.cards.addWidget(card)
        self.cards.addStretch()


class SummaryBar(QtWidgets.QFrame):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("summaryBar")
        self.layout_ = QtWidgets.QHBoxLayout(self)
        self.layout_.setContentsMargins(14, 9, 14, 9)
        self.layout_.setSpacing(14)

    def update_summary(self, courses: list[Course]) -> None:
        while self.layout_.count():
            item = self.layout_.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        title = QtWidgets.QLabel("已加入预览")
        title.setObjectName("summaryTitle")
        self.layout_.addWidget(title)
        categories = ["公必", "公选", "专必", "专选", "荣誉课程", "跨专业"]
        for category in categories:
            count = sum(1 for x in courses if x.category == category)
            credits = sum(x.credits for x in courses if x.category == category)
            pill = QtWidgets.QLabel(f"{category}  {count} 门 / {credits:g} 学分")
            pill.setObjectName("summaryPill")
            pill.setStyleSheet(f"background:{CATEGORY_COLORS.get(category, '#8a99a8')};")
            self.layout_.addWidget(pill)
        self.layout_.addStretch()
        total_credits = sum(x.credits for x in courses)
        total = QtWidgets.QLabel(f"共 {len(courses)} 门，{total_credits:g} 学分")
        total.setObjectName("summaryTotal")
        self.layout_.addWidget(total)


class TimetableWidget(QtWidgets.QFrame):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("timetablePanel")
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)
        head = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("每周时间表")
        title.setObjectName("panelTitle")
        head.addWidget(title)
        head.addStretch()
        head.addWidget(QtWidgets.QLabel("查看第"))
        self.week_spin = QtWidgets.QSpinBox()
        self.week_spin.setRange(1, 17)
        self.week_spin.setValue(1)
        self.week_spin.setSuffix(" 周")
        head.addWidget(self.week_spin)
        root.addLayout(head)
        self.conflict = QtWidgets.QLabel("当前预览没有时间冲突")
        self.conflict.setObjectName("okLabel")
        root.addWidget(self.conflict)
        self.grid_host = QtWidgets.QWidget()
        self.grid = QtWidgets.QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(1)
        root.addWidget(self.grid_host, 1)
        self.week_spin.valueChanged.connect(self._render_again)
        self._courses: list[Course] = []

    def set_courses(self, courses: list[Course]) -> None:
        self._courses = courses
        self._render()

    def _render_again(self) -> None:
        self._render()

    def _clear(self) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _render(self) -> None:
        self._clear()
        self.grid.addWidget(QtWidgets.QLabel("节次"), 0, 0)
        for column, day in enumerate(DAYS, 1):
            label = QtWidgets.QLabel(day)
            label.setAlignment(QtCore.Qt.AlignCenter)
            label.setObjectName("dayHeader")
            self.grid.addWidget(label, 0, column)
        for period in range(1, 13):
            label = QtWidgets.QLabel(str(period))
            label.setAlignment(QtCore.Qt.AlignCenter)
            label.setObjectName("periodLabel")
            self.grid.addWidget(label, period, 0)
            for day in range(1, 8):
                empty = QtWidgets.QFrame()
                empty.setObjectName("timeCell")
                self.grid.addWidget(empty, period, day)

        week = self.week_spin.value()
        events: list[tuple[Course, ScheduleSlot]] = []
        for course in self._courses:
            for item in course.schedules:
                if item.week_start <= week <= item.week_end:
                    events.append((course, item))
        conflict_indexes: set[int] = set()
        for i, (_, a) in enumerate(events):
            for j, (_, b) in enumerate(events):
                if i < j and slots_conflict(a, b):
                    conflict_indexes.update({i, j})
        if conflict_indexes:
            pairs: list[str] = []
            seen: set[tuple[str, str]] = set()
            for i, (course_a, slot_a) in enumerate(events):
                for j, (course_b, slot_b) in enumerate(events):
                    if i < j and slots_conflict(slot_a, slot_b):
                        pair = tuple(sorted((course_a.title, course_b.title)))
                        if pair not in seen:
                            seen.add(pair)
                            pairs.append(f"{pair[0]} ↔ {pair[1]}")
            self.conflict.setText("时间冲突：" + "；".join(pairs))
            self.conflict.setObjectName("conflictLabel")
        else:
            self.conflict.setText("当前预览没有时间冲突")
            self.conflict.setObjectName("okLabel")
        self.conflict.style().unpolish(self.conflict)
        self.conflict.style().polish(self.conflict)
        for index, (course, item) in enumerate(events):
            event = QtWidgets.QFrame()
            event.setObjectName("timetableEventConflict" if index in conflict_indexes else "timetableEvent")
            event.setStyleSheet(
                f"background:{CATEGORY_COLORS.get(course.category, '#7599bb')};"
                "border:2px solid #e1495f;" if index in conflict_indexes else
                f"background:{CATEGORY_COLORS.get(course.category, '#7599bb')}; border:1px solid rgba(0,0,0,0.12);"
            )
            layout = QtWidgets.QVBoxLayout(event)
            layout.setContentsMargins(5, 3, 5, 3)
            code = QtWidgets.QLabel(course.code)
            code.setStyleSheet("color:white;font-weight:700;")
            code.setWordWrap(True)
            detail = QtWidgets.QLabel(f"{item.period_text()}\n{course.name[:12]}")
            detail.setStyleSheet("color:white;font-size:11px;")
            detail.setWordWrap(True)
            layout.addWidget(code)
            layout.addWidget(detail)
            self.grid.addWidget(event, item.period_start, item.day, item.period_end - item.period_start + 1, 1)


class CourseDetailDialog(QtWidgets.QDialog):
    def __init__(self, course: Course, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("课程详情（本地预览）")
        self.resize(620, 430)
        root = QtWidgets.QVBoxLayout(self)
        title = QtWidgets.QLabel(course.title)
        title.setObjectName("dialogTitle")
        root.addWidget(title)
        root.addWidget(QtWidgets.QLabel(
            f"{course.department} · {course.credits:g} 学分 · {course.assessment} · {STATUS_LABELS.get(course.status, course.status)}\n"
            f"班号：{course.class_id} · 数据来源：{course.source}"
        ))
        table = QtWidgets.QTableWidget(len(course.schedules), 5)
        table.setHorizontalHeaderLabels(["周次", "星期", "节次", "教师", "地点"])
        table.horizontalHeader().setStretchLastSection(True)
        for row, item in enumerate(course.schedules):
            values = [item.week_text(), DAYS[item.day - 1], item.period_text(), item.teacher, item.location]
            for col, value in enumerate(values):
                table.setItem(row, col, QtWidgets.QTableWidgetItem(value))
        root.addWidget(table, 1)
        close = QtWidgets.QPushButton("关闭")
        close.setObjectName("dialogCloseButton")
        close.clicked.connect(self.accept)
        root.addWidget(close, alignment=QtCore.Qt.AlignRight)


class SelectionPage(QtWidgets.QWidget):
    togglePreview = QtCore.Signal(str)
    showDetails = QtCore.Signal(object)
    toggleFavorite = QtCore.Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.courses: list[Course] = []
        self.selected_ids: set[str] = set()
        self.category = "全部"
        self.query_text = ""
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 20)
        root.setSpacing(10)
        head = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("已选课程")
        title.setObjectName("pageTitle")
        head.addWidget(title)
        head.addWidget(QtWidgets.QLabel("已选与待筛选课程均进入本地周课表"))
        head.addStretch()
        self.locked_label = QtWidgets.QLabel("请先载入数据")
        self.locked_label.setObjectName("lockedBadge")
        head.addWidget(self.locked_label)
        root.addLayout(head)
        filter_box = QtWidgets.QFrame()
        filter_box.setObjectName("filterBox")
        filter_layout = QtWidgets.QVBoxLayout(filter_box)
        filter_layout.setContentsMargins(14, 11, 14, 11)
        row1 = QtWidgets.QHBoxLayout()
        row1.addWidget(QtWidgets.QLabel("类别："))
        self.category_bar = SegmentBar(["全部", "公必", "公选", "专必", "专选", "荣誉课程", "跨专业"])
        self.category_bar.changed.connect(self._category_changed)
        row1.addWidget(self.category_bar, 1)
        filter_layout.addLayout(row1)
        row2 = QtWidgets.QHBoxLayout()
        row2.addWidget(QtWidgets.QLabel("状态："))
        self.status_success = QtWidgets.QCheckBox("成功")
        self.status_success.setChecked(True)
        self.status_pending = QtWidgets.QCheckBox("待筛选")
        self.status_pending.setChecked(True)
        self.status_failed = QtWidgets.QCheckBox("失败")
        self.status_withdrawn = QtWidgets.QCheckBox("已退课")
        for check in (self.status_success, self.status_pending, self.status_failed, self.status_withdrawn):
            check.stateChanged.connect(self._refresh)
            row2.addWidget(check)
        row2.addStretch()
        filter_layout.addLayout(row2)
        search_row = QtWidgets.QHBoxLayout()
        search_row.addWidget(QtWidgets.QLabel("课程名称："))
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("请输入课程名称或课程ID")
        self.search.returnPressed.connect(self._query)
        search_row.addWidget(self.search, 1)
        self.query_button = QtWidgets.QPushButton("⌕ 查询")
        self.query_button.setObjectName("primaryButton")
        self.query_button.clicked.connect(self._query)
        self.reset_button = QtWidgets.QPushButton("重置")
        self.reset_button.clicked.connect(self._reset)
        self.advanced_button = QtWidgets.QPushButton("高级查询⌄")
        self.advanced_button.setObjectName("linkButton")
        self.advanced_button.setCheckable(True)
        self.advanced_button.toggled.connect(lambda visible: (self.advanced.setVisible(visible), self.advanced_query.setVisible(visible)))
        search_row.addWidget(self.query_button)
        search_row.addWidget(self.reset_button)
        search_row.addWidget(self.advanced_button)
        filter_layout.addLayout(search_row)
        self.advanced = QtWidgets.QFrame()
        self.advanced.setObjectName("advancedBox")
        advanced_layout = QtWidgets.QHBoxLayout(self.advanced)
        advanced_layout.setContentsMargins(0, 4, 0, 0)
        advanced_layout.addWidget(QtWidgets.QLabel("考核方式"))
        self.assessment = QtWidgets.QComboBox()
        self.assessment.addItems(["全部", "考试", "考查"])
        advanced_layout.addWidget(self.assessment)
        advanced_layout.addWidget(QtWidgets.QLabel("排序"))
        self.sorting = QtWidgets.QComboBox()
        self.sorting.addItems(["课程号", "剩余空位", "学分"])
        advanced_layout.addWidget(self.sorting)
        advanced_layout.addStretch()
        self.advanced.setVisible(False)
        filter_layout.addWidget(self.advanced)
        self.advanced_query = AdvancedQueryPanel()
        self.advanced_query.changed.connect(self._refresh)
        filter_layout.addWidget(self.advanced_query)
        root.addWidget(filter_box)
        self.summary = SummaryBar()
        root.addWidget(self.summary)
        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self.list = CourseListPanel()
        self.timetable = TimetableWidget()
        splitter.addWidget(self.list)
        splitter.addWidget(self.timetable)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 4)
        root.addWidget(splitter, 1)
        self.list.togglePreview.connect(self.togglePreview)
        self.list.showDetails.connect(self.showDetails)
        self.list.toggleFavorite.connect(self.toggleFavorite)

    def _category_changed(self, value: str) -> None:
        self.category = value
        self._refresh()

    def _query(self) -> None:
        self.query_text = self.search.text().strip().lower()
        self._refresh()

    def _reset(self) -> None:
        self.search.clear()
        self.query_text = ""
        categories = list(dict.fromkeys(["全部", "公必", "公选", "专必", "专选", "荣誉课程", "跨专业"] + [x.category for x in self.courses]))
        self.category_bar.set_options(categories, "全部")
        self.assessment.setCurrentIndex(0)
        self.advanced_query.reset()
        self.advanced_button.setChecked(False)
        self._refresh()

    def set_data(self, courses: list[Course], selected_ids: set[str], loaded: bool) -> None:
        self.courses = courses
        self.selected_ids = selected_ids
        categories = list(dict.fromkeys(["全部", "公必", "公选", "专必", "专选", "荣誉课程", "跨专业"] + [x.category for x in courses]))
        self.category_bar.set_options(categories, self.category if self.category in categories else "全部")
        self.locked_label.setText("已载入" if loaded else "请先载入数据")
        self._refresh()

    def _refresh(self) -> None:
        selected = [x for x in self.courses if x.course_id in self.selected_ids]
        visible: list[Course] = []
        statuses = set()
        if self.status_success.isChecked():
            statuses.add("selected")
        if self.status_pending.isChecked():
            statuses.add("pending")
        if self.status_failed.isChecked():
            statuses.add("failed")
        if self.status_withdrawn.isChecked():
            statuses.add("withdrawn")
        for course in selected:
            if course.status not in statuses and not (course.status == "available" and course.course_id in self.selected_ids):
                continue
            if self.category != "全部" and course.category != self.category:
                continue
            if self.query_text and self.query_text not in f"{course.title} {course.class_id}".lower():
                continue
            if self.assessment.currentText() != "全部" and course.assessment != self.assessment.currentText():
                continue
            if not self.advanced_query.matches(course):
                continue
            visible.append(course)
        self.summary.update_summary(selected)
        self.list.set_courses(visible, selected, "selected")
        self.timetable.set_courses(selected)


class RegistrationPage(QtWidgets.QWidget):
    """“选课”页：左侧条件栏 + 右侧课程/课表，和已选课程页保持不同的页面骨架。"""

    togglePreview = QtCore.Signal(str)
    showDetails = QtCore.Signal(object)
    toggleFavorite = QtCore.Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.courses: list[Course] = []
        self.selected_ids: set[str] = set()
        self.source = "本专业"
        self.query_text = ""
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 20)
        root.setSpacing(10)
        head = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("选课")
        title.setObjectName("pageTitle")
        head.addWidget(title)
        head.addWidget(QtWidgets.QLabel("模拟选课区：动作只会加入/移出本地预览"))
        head.addStretch()
        self.submit_button = QtWidgets.QPushButton("提交志愿（禁用）")
        self.submit_button.setEnabled(False)
        self.submit_button.setToolTip("本程序不代替用户提交选课信息")
        head.addWidget(self.submit_button)
        root.addLayout(head)

        horizontal = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        horizontal.setObjectName("registrationSplitter")
        sidebar = QtWidgets.QFrame()
        sidebar.setObjectName("filterBox")
        sidebar.setMaximumWidth(285)
        side = QtWidgets.QVBoxLayout(sidebar)
        side.setContentsMargins(14, 13, 14, 13)
        side.setSpacing(8)
        side.addWidget(QtWidgets.QLabel("类型"))
        self.source_bar = SegmentBar(["本专业", "校级公选", "跨专业"])
        self.source_bar.changed.connect(lambda value: self._set_source(value))
        side.addWidget(self.source_bar)
        side.addWidget(QtWidgets.QLabel("类别"))
        self.category_list = QtWidgets.QListWidget()
        self.category_list.setMaximumHeight(190)
        self.category_list.addItems(["全部", "专必", "专选", "院内公选", "公必（体育）", "公必（大英）", "公必（其他）", "荣誉课程"])
        self.category_list.setCurrentRow(0)
        self.category_list.currentRowChanged.connect(lambda _row: self._refresh())
        side.addWidget(self.category_list)
        self.sort_empty = QtWidgets.QCheckBox("按剩余空位排序")
        self.hide_empty = QtWidgets.QCheckBox("隐藏无空位")
        self.hide_selected = QtWidgets.QCheckBox("隐藏已选")
        self.favorite_only = QtWidgets.QCheckBox("只显示收藏")
        for check in (self.sort_empty, self.hide_empty, self.hide_selected, self.favorite_only):
            check.stateChanged.connect(self._refresh)
            side.addWidget(check)
        side.addSpacing(6)
        side.addWidget(QtWidgets.QLabel("课程名称"))
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("课程名称或课程号")
        self.search.returnPressed.connect(self._query)
        side.addWidget(self.search)
        self.query_button = QtWidgets.QPushButton("查询")
        self.query_button.setObjectName("primaryButton")
        self.query_button.clicked.connect(self._query)
        side.addWidget(self.query_button)
        self.reset_button = QtWidgets.QPushButton("重置")
        self.reset_button.clicked.connect(self._reset)
        side.addWidget(self.reset_button)
        self.advanced_button = QtWidgets.QPushButton("高级查询⌄")
        self.advanced_button.setObjectName("linkButton")
        self.advanced_button.setCheckable(True)
        self.advanced_button.toggled.connect(lambda visible: self.advanced_query.setVisible(visible))
        side.addWidget(self.advanced_button)
        self.advanced_query = AdvancedQueryPanel()
        self.advanced_query.changed.connect(self._refresh)
        side.addWidget(self.advanced_query)
        self.status = QtWidgets.QLabel("未载入数据")
        self.status.setWordWrap(True)
        self.status.setObjectName("mutedLabel")
        side.addWidget(self.status)
        side.addStretch()
        horizontal.addWidget(sidebar)

        right = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        right.setObjectName("registrationContent")
        self.list = CourseListPanel()
        self.timetable = TimetableWidget()
        right.addWidget(self.list)
        right.addWidget(self.timetable)
        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 2)
        horizontal.addWidget(right)
        horizontal.setStretchFactor(0, 0)
        horizontal.setStretchFactor(1, 1)
        root.addWidget(horizontal, 1)
        self.list.togglePreview.connect(self.togglePreview)
        self.list.showDetails.connect(self.showDetails)
        self.list.toggleFavorite.connect(self.toggleFavorite)

    def _set_source(self, value: str) -> None:
        self.source = value
        self._refresh()

    def _query(self) -> None:
        self.query_text = self.search.text().strip().lower()
        self._refresh()

    def _reset(self) -> None:
        self.search.clear()
        self.query_text = ""
        sources = list(dict.fromkeys(["本专业", "校级公选", "跨专业"] + [x.source for x in self.courses]))
        self.source_bar.set_options(sources, "本专业" if "本专业" in sources else (sources[0] if sources else ""))
        categories = list(dict.fromkeys(["全部", "专必", "专选", "院内公选", "公必（体育）", "公必（大英）", "公必（其他）", "荣誉课程"] + [x.category for x in self.courses] + [tag for x in self.courses for tag in x.tags]))
        self.category_list.blockSignals(True)
        self.category_list.clear()
        self.category_list.addItems(categories)
        self.category_list.setCurrentRow(0)
        self.category_list.blockSignals(False)
        self.advanced_query.reset()
        self.advanced_button.setChecked(False)
        self._refresh()

    def set_data(self, courses: list[Course], selected_ids: set[str], loaded: bool) -> None:
        self.courses = courses
        self.selected_ids = selected_ids
        sources = list(dict.fromkeys(["本专业", "校级公选", "跨专业"] + [x.source for x in courses]))
        self.source_bar.set_options(sources, self.source if self.source in sources else sources[0])
        categories = list(dict.fromkeys(["全部", "专必", "专选", "院内公选", "公必（体育）", "公必（大英）", "公必（其他）", "荣誉课程"] + [x.category for x in courses] + [tag for x in courses for tag in x.tags]))
        current_category = self.category_list.currentItem().text() if self.category_list.currentItem() else "全部"
        self.category_list.blockSignals(True)
        self.category_list.clear()
        self.category_list.addItems(categories)
        self.category_list.setCurrentRow(categories.index(current_category) if current_category in categories else 0)
        self.category_list.blockSignals(False)
        self.status.setText(f"已载入 {len(courses)} 门课程" if loaded else "未载入数据")
        self._refresh()

    def _refresh(self) -> None:
        selected = [x for x in self.courses if x.course_id in self.selected_ids]
        category = self.category_list.currentItem().text() if self.category_list.currentItem() else "全部"
        visible: list[Course] = []
        for course in self.courses:
            if course.source != self.source:
                continue
            if self.hide_selected.isChecked() and course.course_id in self.selected_ids:
                continue
            if self.hide_empty.isChecked() and course.remaining <= 0:
                continue
            if self.favorite_only.isChecked() and not course.favorite:
                continue
            if category != "全部" and category not in course.tags and course.category != category:
                continue
            if self.query_text and self.query_text not in f"{course.title} {course.class_id}".lower():
                continue
            if not self.advanced_query.matches(course):
                continue
            visible.append(course)
        if self.sort_empty.isChecked():
            visible.sort(key=lambda x: x.remaining, reverse=True)
        self.list.set_courses(visible, selected, "registration")
        self.timetable.set_courses(selected)


class PreviewPage(QtWidgets.QWidget):
    togglePreview = QtCore.Signal(str)
    showDetails = QtCore.Signal(object)
    toggleFavorite = QtCore.Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.courses: list[Course] = []
        self.selected_ids: set[str] = set()
        self.source = "本专业"
        self.query_text = ""
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 20)
        root.setSpacing(10)
        head = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("可选课程预览")
        title.setObjectName("pageTitle")
        head.addWidget(title)
        head.addWidget(QtWidgets.QLabel("只加入本地预览，不向教务系统提交"))
        head.addStretch()
        root.addLayout(head)
        filter_box = QtWidgets.QFrame()
        filter_box.setObjectName("filterBox")
        filter_layout = QtWidgets.QVBoxLayout(filter_box)
        filter_layout.setContentsMargins(14, 11, 14, 11)
        source_row = QtWidgets.QHBoxLayout()
        source_row.addWidget(QtWidgets.QLabel("类型："))
        self.source_bar = SegmentBar(["本专业", "校级公选", "跨专业"])
        self.source_bar.changed.connect(lambda value: self._set_source(value))
        source_row.addWidget(self.source_bar, 1)
        filter_layout.addLayout(source_row)
        control_row = QtWidgets.QHBoxLayout()
        control_row.addWidget(QtWidgets.QLabel("类别："))
        self.category_combo = QtWidgets.QComboBox()
        self.category_combo.addItems(["全部", "专必", "专选", "院内公选", "公必（体育）", "公必（大英）", "公必（其他）", "荣誉课程"])
        self.category_combo.currentIndexChanged.connect(lambda: self._refresh())
        control_row.addWidget(self.category_combo)
        self.hide_selected = QtWidgets.QCheckBox("隐藏已选")
        self.favorite_only = QtWidgets.QCheckBox("只显示收藏")
        self.sort_empty = QtWidgets.QCheckBox("按剩余空位排序")
        for check in (self.hide_selected, self.favorite_only, self.sort_empty):
            check.stateChanged.connect(self._refresh)
            control_row.addWidget(check)
        control_row.addStretch()
        filter_layout.addLayout(control_row)
        search_row = QtWidgets.QHBoxLayout()
        search_row.addWidget(QtWidgets.QLabel("课程名称："))
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("请输入课程名称或课程号")
        self.search.returnPressed.connect(self._query)
        search_row.addWidget(self.search, 1)
        self.query_button = QtWidgets.QPushButton("⌕ 查询")
        self.query_button.setObjectName("primaryButton")
        self.query_button.clicked.connect(self._query)
        self.reset_button = QtWidgets.QPushButton("重置")
        self.reset_button.clicked.connect(self._reset)
        self.advanced_button = QtWidgets.QPushButton("高级查询⌄")
        self.advanced_button.setObjectName("linkButton")
        self.advanced_button.setCheckable(True)
        self.advanced_button.toggled.connect(lambda visible: self.advanced_query.setVisible(visible))
        search_row.addWidget(self.query_button)
        search_row.addWidget(self.reset_button)
        search_row.addWidget(self.advanced_button)
        filter_layout.addLayout(search_row)
        self.advanced_query = AdvancedQueryPanel()
        self.advanced_query.changed.connect(self._refresh)
        filter_layout.addWidget(self.advanced_query)
        root.addWidget(filter_box)
        self.summary = SummaryBar()
        root.addWidget(self.summary)
        split = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self.list = CourseListPanel()
        self.timetable = TimetableWidget()
        split.addWidget(self.list)
        split.addWidget(self.timetable)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        root.addWidget(split, 1)
        self.list.togglePreview.connect(self.togglePreview)
        self.list.showDetails.connect(self.showDetails)
        self.list.toggleFavorite.connect(self.toggleFavorite)

    def _set_source(self, value: str) -> None:
        self.source = value
        self._refresh()

    def _query(self) -> None:
        self.query_text = self.search.text().strip().lower()
        self._refresh()

    def _reset(self) -> None:
        self.search.clear()
        self.query_text = ""
        sources = list(dict.fromkeys(["本专业", "校级公选", "跨专业"] + [x.source for x in self.courses]))
        self.source_bar.set_options(sources, "本专业" if "本专业" in sources else (sources[0] if sources else ""))
        categories = list(dict.fromkeys(["全部", "专必", "专选", "院内公选", "公必（体育）", "公必（大英）", "公必（其他）", "荣誉课程"] + [x.category for x in self.courses] + [tag for x in self.courses for tag in x.tags]))
        self.category_combo.blockSignals(True)
        self.category_combo.clear()
        self.category_combo.addItems(categories)
        self.category_combo.setCurrentIndex(0)
        self.category_combo.blockSignals(False)
        self.advanced_query.reset()
        self.advanced_button.setChecked(False)
        self._refresh()

    def set_data(self, courses: list[Course], selected_ids: set[str], loaded: bool) -> None:
        self.courses = courses
        self.selected_ids = selected_ids
        sources = list(dict.fromkeys(["本专业", "校级公选", "跨专业"] + [x.source for x in courses]))
        self.source_bar.set_options(sources, self.source if self.source in sources else sources[0])
        categories = list(dict.fromkeys(["全部", "专必", "专选", "院内公选", "公必（体育）", "公必（大英）", "公必（其他）", "荣誉课程"] + [x.category for x in courses] + [tag for x in courses for tag in x.tags]))
        current_category = self.category_combo.currentText()
        self.category_combo.blockSignals(True)
        self.category_combo.clear()
        self.category_combo.addItems(categories)
        self.category_combo.setCurrentIndex(categories.index(current_category) if current_category in categories else 0)
        self.category_combo.blockSignals(False)
        self._refresh()

    def _refresh(self) -> None:
        selected = [x for x in self.courses if x.course_id in self.selected_ids]
        visible: list[Course] = []
        for course in self.courses:
            if course.source != self.source:
                continue
            if self.hide_selected.isChecked() and course.course_id in self.selected_ids:
                continue
            category = self.category_combo.currentText()
            if category != "全部" and category not in course.tags and course.category != category:
                continue
            if self.favorite_only.isChecked() and not course.favorite:
                continue
            if self.query_text and self.query_text not in f"{course.title} {course.class_id}".lower():
                continue
            if not self.advanced_query.matches(course):
                continue
            visible.append(course)
        if self.sort_empty.isChecked():
            visible.sort(key=lambda x: x.remaining, reverse=True)
        self.summary.update_summary(selected)
        self.list.set_courses(visible, selected, "preview")
        self.timetable.set_courses(selected)


class FavoritesPage(QtWidgets.QWidget):
    showDetails = QtCore.Signal(object)

    def __init__(self) -> None:
        super().__init__()
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 20)
        root.setSpacing(10)
        title = QtWidgets.QLabel("我的收藏")
        title.setObjectName("pageTitle")
        root.addWidget(title)
        filter_box = QtWidgets.QFrame()
        filter_box.setObjectName("filterBox")
        filter_layout = QtWidgets.QVBoxLayout(filter_box)
        filter_layout.setContentsMargins(14, 11, 14, 11)
        source_row = QtWidgets.QHBoxLayout()
        source_row.addWidget(QtWidgets.QLabel("类别："))
        self.source_bar = SegmentBar(["本专业", "校级公选", "跨专业"])
        self.source = "本专业"
        self.source_bar.changed.connect(lambda value: self._set_source(value))
        source_row.addWidget(self.source_bar, 1)
        filter_layout.addLayout(source_row)
        search_row = QtWidgets.QHBoxLayout()
        search_row.addWidget(QtWidgets.QLabel("课程名称："))
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("请输入课程名称或课程号")
        self.search.returnPressed.connect(self._refresh)
        search_row.addWidget(self.search, 1)
        query = QtWidgets.QPushButton("⌕ 查询")
        query.setObjectName("primaryButton")
        query.clicked.connect(self._refresh)
        reset = QtWidgets.QPushButton("重置")
        reset.clicked.connect(self._reset)
        advanced_button = QtWidgets.QPushButton("高级查询⌄")
        advanced_button.setObjectName("linkButton")
        advanced_button.setCheckable(True)
        self.advanced_button = advanced_button
        search_row.addWidget(query)
        search_row.addWidget(reset)
        search_row.addWidget(advanced_button)
        filter_layout.addLayout(search_row)
        self.advanced_query = AdvancedQueryPanel()
        self.advanced_query.changed.connect(self._refresh)
        advanced_button.toggled.connect(lambda visible: self.advanced_query.setVisible(visible))
        filter_layout.addWidget(self.advanced_query)
        root.addWidget(filter_box)
        body_head = QtWidgets.QHBoxLayout()
        body_head.addWidget(QtWidgets.QLabel("我的收藏"))
        body_head.addStretch()
        self.hide_selected = QtWidgets.QCheckBox("隐藏已选")
        self.hide_selected.stateChanged.connect(self._refresh)
        body_head.addWidget(self.hide_selected)
        root.addLayout(body_head)
        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["课程", "分类", "学分", "课程安排", "剩余空位", "操作"])
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QtWidgets.QHeaderView.Stretch)
        root.addWidget(self.table, 1)
        self.courses: list[Course] = []
        self.selected_ids: set[str] = set()

    def _set_source(self, value: str) -> None:
        self.source = value
        self._refresh()

    def _reset(self) -> None:
        self.search.clear()
        self.source = "本专业"
        self.source_bar.set_options(["本专业", "校级公选", "跨专业"], self.source)
        self.advanced_query.reset()
        self.advanced_button.setChecked(False)
        self._refresh()

    def set_data(self, courses: list[Course], loaded: bool, selected_ids: set[str] | None = None) -> None:
        self.courses = courses
        self.selected_ids = selected_ids or set()
        sources = list(dict.fromkeys(["本专业", "校级公选", "跨专业"] + [x.source for x in courses]))
        self.source_bar.set_options(sources, self.source if self.source in sources else sources[0])
        self._refresh()

    def _refresh(self) -> None:
        query = self.search.text().strip().lower()
        favorites = [x for x in self.courses if x.favorite and x.source == self.source]
        favorites = [x for x in favorites if not self.hide_selected.isChecked() or x.course_id not in self.selected_ids]
        favorites = [x for x in favorites if not query or query in f"{x.title} {x.class_id}".lower()]
        favorites = [x for x in favorites if self.advanced_query.matches(x)]
        self.table.setRowCount(len(favorites))
        for row, course in enumerate(favorites):
            values = [course.title, course.category, f"{course.credits:g}", "；".join(f"{DAYS[s.day-1]} {s.period_text()}" for s in course.schedules), str(course.remaining)]
            for col, value in enumerate(values):
                self.table.setItem(row, col, QtWidgets.QTableWidgetItem(value))
            button = QtWidgets.QPushButton("查看详情")
            button.setObjectName("tableActionButton")
            button.clicked.connect(lambda _=False, c=course: self.showDetails.emit(c))
            self.table.setCellWidget(row, 5, button)


class HistoryPage(QtWidgets.QWidget):
    def __init__(self) -> None:
        super().__init__()
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 20)
        root.setSpacing(10)
        head = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("历史已选课程")
        title.setObjectName("pageTitle")
        head.addWidget(title)
        head.addStretch()
        head.addWidget(QtWidgets.QLabel("成功记录"))
        root.addLayout(head)
        filter_box = QtWidgets.QFrame()
        filter_box.setObjectName("filterBox")
        filter_layout = QtWidgets.QVBoxLayout(filter_box)
        filter_layout.setContentsMargins(14, 11, 14, 11)
        status_row = QtWidgets.QHBoxLayout()
        status_row.addWidget(QtWidgets.QLabel("状态："))
        self.success = QtWidgets.QCheckBox("成功")
        self.success.setChecked(True)
        self.failed = QtWidgets.QCheckBox("失败")
        self.withdrawn = QtWidgets.QCheckBox("已退课")
        for check in (self.success, self.failed, self.withdrawn):
            check.stateChanged.connect(self._refresh)
            status_row.addWidget(check)
        status_row.addStretch()
        filter_layout.addLayout(status_row)
        search_row = QtWidgets.QHBoxLayout()
        search_row.addWidget(QtWidgets.QLabel("课程名称："))
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("请输入课程名称或课程ID")
        self.search.returnPressed.connect(self._refresh)
        search_row.addWidget(self.search, 1)
        query = QtWidgets.QPushButton("⌕ 查询")
        query.setObjectName("primaryButton")
        query.clicked.connect(self._refresh)
        reset = QtWidgets.QPushButton("重置")
        reset.clicked.connect(self._reset)
        self.advanced_button = QtWidgets.QPushButton("高级查询⌄")
        self.advanced_button.setObjectName("linkButton")
        self.advanced_button.setCheckable(True)
        search_row.addWidget(query)
        search_row.addWidget(reset)
        search_row.addWidget(self.advanced_button)
        filter_layout.addLayout(search_row)
        self.advanced_query = AdvancedQueryPanel()
        self.advanced_query.changed.connect(self._refresh)
        self.advanced_button.toggled.connect(lambda visible: self.advanced_query.setVisible(visible))
        filter_layout.addWidget(self.advanced_query)
        root.addWidget(filter_box)
        self.summary = SummaryBar()
        root.addWidget(self.summary)
        self.table = QtWidgets.QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(["课程", "类别", "学分", "学年学期", "培养类别", "重修标识", "重修次数", "是否跨专业", "是否跨校区", "结果"])
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)
        self.history_rows = [
            ("JWB2", "大学英语（预安排）", "公必", 2.0, "2026-1", "主修", "否", "-", "否", "否", "成功", [(1, 8, 1, 7, 8), (10, 17, 1, 7, 8)]),
            ("MA189", "高等数学一（I）", "专必", 5.0, "2026-1", "主修", "否", "-", "否", "否", "成功", [(1, 8, 1, 5, 6), (1, 8, 3, 5, 6), (1, 8, 5, 5, 6)]),
        ]
        self.history_courses = [
            Course("history-jwb2", "JWB2", "大学英语（预安排）", "公必", "本专业", 2, "", "外国语学院", "202618207", 0, 0, "selected", [
                slot((1, 8), 1, 7, 8, "", "南校园"), slot((10, 17), 1, 7, 8, "", "南校园")
            ]),
            Course("history-ma189", "MA189", "高等数学一（I）", "专必", "本专业", 5, "", "数学学院", "202610061", 0, 0, "selected", [
                slot((1, 8), 1, 5, 6, "赖海容", "南校园 第五教学楼(逸夫楼)逸302"),
                slot((1, 8), 3, 5, 6, "赖海容", "南校园 第五教学楼(逸夫楼)逸302"),
                slot((1, 8), 5, 5, 6, "赖海容", "南校园 第五教学楼(逸夫楼)逸302"),
            ]),
        ]
        self._refresh()

    def _reset(self) -> None:
        self.search.clear()
        self.success.setChecked(True)
        self.failed.setChecked(False)
        self.withdrawn.setChecked(False)
        self.advanced_query.reset()
        self.advanced_button.setChecked(False)
        self._refresh()

    def _refresh(self) -> None:
        query = self.search.text().strip().lower()
        allowed_results = set()
        if self.success.isChecked():
            allowed_results.add("成功")
        if self.failed.isChecked():
            allowed_results.add("失败")
        if self.withdrawn.isChecked():
            allowed_results.add("已退课")
        course_by_code = {course.code: course for course in self.history_courses}
        rows = [
            row for row in self.history_rows
            if row[10] in allowed_results
            and (not query or query in f"{row[0]} {row[1]}".lower())
            and row[0] in course_by_code
            and self.advanced_query.matches(course_by_code[row[0]])
        ]
        self.table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            values = [row[0] + "-" + row[1], row[2], f"{row[3]:g}", row[4], row[5], row[6], row[7], row[8], row[9], row[10]]
            for col, value in enumerate(values):
                self.table.setItem(row_index, col, QtWidgets.QTableWidgetItem(str(value)))
        self.status_message = f"共 {len(rows)} 门历史课程；本页不会自动访问远端"
        self.summary.update_summary([course_by_code[row[0]] for row in rows])


class GraduatePage(QtWidgets.QWidget):
    def __init__(self) -> None:
        super().__init__()
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 20)
        root.setSpacing(10)
        filter_box = QtWidgets.QFrame()
        filter_box.setObjectName("filterBox")
        filter_layout = QtWidgets.QVBoxLayout(filter_box)
        filter_layout.setContentsMargins(14, 11, 14, 11)
        category_row = QtWidgets.QHBoxLayout()
        category_row.addWidget(QtWidgets.QLabel("类别："))
        self.category_bar = SegmentBar(["培养方案内课程", "其他课程"])
        self.category = "培养方案内课程"
        self.category_bar.changed.connect(lambda value: self._set_category(value))
        category_row.addWidget(self.category_bar, 1)
        filter_layout.addLayout(category_row)
        search_row = QtWidgets.QHBoxLayout()
        search_row.addWidget(QtWidgets.QLabel("课程名称："))
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("请输入课程名称或课程号")
        self.search.returnPressed.connect(self._refresh)
        search_row.addWidget(self.search, 1)
        query = QtWidgets.QPushButton("⌕ 查询")
        query.setObjectName("primaryButton")
        query.clicked.connect(self._refresh)
        reset = QtWidgets.QPushButton("重置")
        reset.clicked.connect(self._reset)
        self.advanced_button = QtWidgets.QPushButton("高级查询⌄")
        self.advanced_button.setObjectName("linkButton")
        self.advanced_button.setCheckable(True)
        search_row.addWidget(query)
        search_row.addWidget(reset)
        search_row.addWidget(self.advanced_button)
        filter_layout.addLayout(search_row)
        self.advanced_query = AdvancedQueryPanel()
        self.advanced_query.changed.connect(self._refresh)
        self.advanced_button.toggled.connect(lambda visible: self.advanced_query.setVisible(visible))
        filter_layout.addWidget(self.advanced_query)
        root.addWidget(filter_box)
        body_head = QtWidgets.QHBoxLayout()
        body_head.addWidget(QtWidgets.QLabel("研究生课程选课"))
        body_head.addStretch()
        self.hide_selected = QtWidgets.QCheckBox("隐藏已选")
        self.hide_empty = QtWidgets.QCheckBox("隐藏无空位")
        self.sort_empty = QtWidgets.QCheckBox("按剩余空位排序")
        for check in (self.hide_selected, self.hide_empty, self.sort_empty):
            check.stateChanged.connect(self._refresh)
            body_head.addWidget(check)
        root.addLayout(body_head)
        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["课程号", "课程名称", "类别", "学分", "上课时间", "状态"])
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.table.setVisible(False)
        root.addWidget(self.table, 1)
        self.empty = QtWidgets.QLabel("当前没有研究生课程数据\n请在上方凭据区域选择用户 JSON 或用户提供 JSON 接口后载入")
        self.empty.setAlignment(QtCore.Qt.AlignCenter)
        self.empty.setObjectName("mutedLabel")
        root.addWidget(self.empty, 1)
        self.courses: list[Course] = []

    def _set_category(self, value: str) -> None:
        self.category = value
        self._refresh()

    def _reset(self) -> None:
        self.search.clear()
        self.category = "培养方案内课程"
        self.category_bar.set_options(["培养方案内课程", "其他课程"], self.category)
        self.advanced_query.reset()
        self.advanced_button.setChecked(False)
        self._refresh()

    def set_data(self, courses: list[Course], loaded: bool) -> None:
        self.courses = [x for x in courses if x.source in {"研究生课程", "研究生"} or "研究生" in x.category]
        self._refresh()

    def _refresh(self) -> None:
        query = self.search.text().strip().lower()
        rows = [x for x in self.courses if not query or query in f"{x.title} {x.class_id}".lower()]
        rows = [
            x for x in rows
            if self._category_for(x) == self.category
            and (not self.hide_selected.isChecked() or x.status not in {"selected", "pending"})
            and (not self.hide_empty.isChecked() or x.remaining > 0)
        ]
        rows = [x for x in rows if self.advanced_query.matches(x)]
        if self.sort_empty.isChecked():
            rows.sort(key=lambda x: x.remaining, reverse=True)
        self.table.setRowCount(len(rows))
        for row, course in enumerate(rows):
            values = [course.code, course.name, self._category_for(course), f"{course.credits:g}", "；".join(f"{DAYS[s.day-1]} {s.period_text()}" for s in course.schedules), STATUS_LABELS.get(course.status, course.status)]
            for col, value in enumerate(values):
                self.table.setItem(row, col, QtWidgets.QTableWidgetItem(value))
        self.table.setVisible(bool(rows))
        self.empty.setVisible(not rows)

    @staticmethod
    def _category_for(course: Course) -> str:
        if "培养方案内课程" in course.tags or course.category == "培养方案内课程":
            return "培养方案内课程"
        return "其他课程"


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("中山大学选课预览 · 本地只读模拟器")
        self.resize(1440, 930)
        self.courses: list[Course] = []
        self.selected_ids: set[str] = set()
        self.loaded = False
        self._build_ui()
        self._refresh_pages()

    def _build_ui(self) -> None:
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        root = QtWidgets.QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._header())
        root.addWidget(self._info_bar())
        root.addWidget(self._credentials())
        nav = QtWidgets.QFrame()
        nav.setObjectName("navBar")
        nav_layout = QtWidgets.QHBoxLayout(nav)
        nav_layout.setContentsMargins(20, 7, 20, 7)
        nav_layout.setSpacing(5)
        self.nav_buttons: dict[str, QtWidgets.QPushButton] = {}
        for label in ["选课", "可选课程预览", "已选课程", "我的收藏", "历史已选课程", "研究生课程"]:
            button = QtWidgets.QPushButton(label)
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.clicked.connect(lambda _=False, value=label: self._navigate(value))
            nav_layout.addWidget(button)
            self.nav_buttons[label] = button
        nav_layout.addStretch()
        nav_layout.addWidget(QtWidgets.QLabel("当前模式：只读预览"))
        root.addWidget(nav)
        self.stack = QtWidgets.QStackedWidget()
        self.registration_page = RegistrationPage()
        self.selection_page = SelectionPage()
        self.preview_page = PreviewPage()
        self.favorites_page = FavoritesPage()
        self.history_page = HistoryPage()
        self.graduate_page = GraduatePage()
        self.stack.addWidget(self.registration_page)
        self.stack.addWidget(self.selection_page)
        self.stack.addWidget(self.preview_page)
        self.stack.addWidget(self.favorites_page)
        self.stack.addWidget(self.history_page)
        self.stack.addWidget(self.graduate_page)
        root.addWidget(self.stack, 1)
        footer = QtWidgets.QFrame()
        footer.setObjectName("footer")
        footer_layout = QtWidgets.QHBoxLayout(footer)
        footer_layout.setContentsMargins(20, 6, 20, 6)
        footer_layout.addWidget(QtWidgets.QLabel("本程序仅用于课程信息预览与本地冲突检查，不代替用户提交选课信息。"))
        footer_layout.addStretch()
        footer_layout.addWidget(QtWidgets.QLabel("数据不会自动从 Chrome 获取"))
        root.addWidget(footer)
        self._navigate("已选课程")

        self.registration_page.togglePreview.connect(self._toggle_preview)
        self.registration_page.showDetails.connect(self._show_details)
        self.registration_page.toggleFavorite.connect(self._toggle_favorite)
        self.selection_page.togglePreview.connect(self._toggle_preview)
        self.preview_page.togglePreview.connect(self._toggle_preview)
        self.selection_page.showDetails.connect(self._show_details)
        self.preview_page.showDetails.connect(self._show_details)
        self.favorites_page.showDetails.connect(self._show_details)
        self.selection_page.toggleFavorite.connect(self._toggle_favorite)
        self.preview_page.toggleFavorite.connect(self._toggle_favorite)
        self.credentials.loaded.connect(self._data_loaded)

    def _header(self) -> QtWidgets.QWidget:
        frame = QtWidgets.QFrame()
        frame.setObjectName("topBar")
        layout = QtWidgets.QHBoxLayout(frame)
        layout.setContentsMargins(20, 10, 20, 10)
        mark = QtWidgets.QLabel("中")
        mark.setObjectName("brandMark")
        layout.addWidget(mark)
        brand = QtWidgets.QVBoxLayout()
        title = QtWidgets.QLabel("中山大学  本科教务系统")
        title.setObjectName("brandTitle")
        subtitle = QtWidgets.QLabel("Undergraduate Academic Affairs Management System")
        subtitle.setObjectName("brandSubtitle")
        brand.addWidget(title)
        brand.addWidget(subtitle)
        layout.addLayout(brand)
        layout.addStretch()
        layout.addWidget(QtWidgets.QLabel("EN/中"))
        user = QtWidgets.QLabel("●  洪茉致")
        user.setObjectName("headerUser")
        layout.addWidget(user)
        layout.addWidget(QtWidgets.QLabel("⇥"))
        return frame

    def _info_bar(self) -> QtWidgets.QWidget:
        frame = QtWidgets.QFrame()
        frame.setObjectName("infoBar")
        layout = QtWidgets.QHBoxLayout(frame)
        layout.setContentsMargins(20, 10, 20, 10)
        layout.addWidget(QtWidgets.QLabel("当前位置： 首页  >  选课"))
        layout.addStretch()
        layout.addWidget(QtWidgets.QLabel("开始时间： 2026-08-20 16:00:00"))
        layout.addSpacing(24)
        layout.addWidget(QtWidgets.QLabel("结束时间： 2026-08-27 09:00:00"))
        return frame

    def _credentials(self) -> CredentialPanel:
        self.credentials = CredentialPanel()
        return self.credentials

    def _navigate(self, label: str) -> None:
        for key, button in self.nav_buttons.items():
            button.setChecked(key == label)
        page_map = {
            "选课": self.registration_page,
            "已选课程": self.selection_page,
            "可选课程预览": self.preview_page,
            "我的收藏": self.favorites_page,
            "历史已选课程": self.history_page,
            "研究生课程": self.graduate_page,
        }
        self.stack.setCurrentWidget(page_map.get(label, self.selection_page))

    def _data_loaded(self, courses: object, source: str) -> None:
        self.courses = courses if isinstance(courses, list) else normalize_courses(courses)
        self.selected_ids = {x.course_id for x in self.courses if x.status in {"selected", "pending"}}
        self.loaded = True
        self._refresh_pages()
        self.statusBar().showMessage(f"已载入 {len(self.courses)} 门课程（{source}）；仅更新本地预览", 5000)

    def _refresh_pages(self) -> None:
        self.registration_page.set_data(self.courses, self.selected_ids, self.loaded)
        self.selection_page.set_data(self.courses, self.selected_ids, self.loaded)
        self.preview_page.set_data(self.courses, self.selected_ids, self.loaded)
        self.favorites_page.set_data(self.courses, self.loaded, self.selected_ids)
        self.graduate_page.set_data(self.courses, self.loaded)

    def _toggle_preview(self, course_id: str) -> None:
        course = next((x for x in self.courses if x.course_id == course_id), None)
        if course is None:
            return
        if course_id in self.selected_ids:
            self.selected_ids.remove(course_id)
            if course.status == "pending":
                course.status = "available"
            self.statusBar().showMessage(f"已从本地预览移除：{course.title}", 3000)
        else:
            conflicts = course_conflicts(course, [x for x in self.courses if x.course_id in self.selected_ids])
            self.selected_ids.add(course_id)
            if course.status == "available":
                course.status = "pending"
            if conflicts:
                names = "、".join(x.title for x in conflicts)
                self.statusBar().showMessage(f"已加入本地预览，但存在时间冲突：{names}", 7000)
            else:
                self.statusBar().showMessage(f"已加入本地预览：{course.title}", 3000)
        self._refresh_pages()

    def _toggle_favorite(self, course_id: str) -> None:
        for course in self.courses:
            if course.course_id == course_id:
                course.favorite = not course.favorite
                break
        self._refresh_pages()

    def _show_details(self, course: Course) -> None:
        dialog = CourseDetailDialog(course, self)
        dialog.exec()


APP_STYLE = """
* { font-family: 'Microsoft YaHei', 'Segoe UI'; font-size: 13px; }
QMainWindow, QWidget { background: #f3f5f8; color: #273241; }
#topBar { background: #168eea; color: white; min-height: 62px; }
#brandMark { background: white; color: #168eea; border-radius: 22px; min-width: 42px; min-height: 42px; max-width: 42px; max-height: 42px; font-size: 24px; font-weight: 800; qproperty-alignment: AlignCenter; }
#brandTitle { color: white; font-size: 20px; font-weight: 700; }
#brandSubtitle { color: rgba(255,255,255,0.78); font-size: 10px; }
#headerUser { color: white; font-size: 14px; }
#infoBar { background: #eef1f5; color: #6d7885; border-bottom: 1px solid #e1e6ec; }
#credentialPanel, #filterBox, #summaryBar, #timetablePanel, #courseListPanel, #infoCard { background: white; border: 1px solid #e3e8ee; border-radius: 4px; }
#credentialPanel { margin: 10px 20px 0 20px; }
#navBar { background: white; border-bottom: 1px solid #e3e8ee; }
#navButton, #segmentButton { border: 0; background: transparent; color: #596473; border-radius: 16px; padding: 7px 16px; }
#navButton:hover, #segmentButton:hover { color: #168eea; background: #eef7ff; }
#navButton:checked, #segmentButton:checked { background: #168eea; color: white; }
#panelTitle, #pageTitle { font-size: 18px; font-weight: 700; color: #273241; }
#pageTitle { font-size: 21px; }
#securityBadge, #lockedBadge { background: #e7f4ff; color: #168eea; border-radius: 12px; padding: 4px 10px; }
#mutedLabel, #metaLabel, #scheduleLine { color: #7c8793; }
#primaryButton { background: #168eea; color: white; border: 1px solid #168eea; border-radius: 3px; padding: 7px 17px; }
#primaryButton:hover { background: #0d7dd5; }
QPushButton { min-height: 28px; border: 1px solid #cfd8e2; background: white; color: #536272; border-radius: 3px; padding: 4px 12px; }
QPushButton:hover { border-color: #168eea; color: #168eea; }
#linkButton { border: 0; color: #168eea; background: transparent; }
QLineEdit, QComboBox, QPlainTextEdit, QSpinBox { background: white; border: 1px solid #ccd6e0; border-radius: 3px; padding: 5px 8px; min-height: 24px; }
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus { border: 1px solid #168eea; }
#advancedBox { background: #f8fafc; border-top: 1px solid #e8edf2; }
#advancedQuery { background: #f8fafc; border: 1px solid #e8edf2; border-radius: 3px; }
#summaryTitle, #summaryTotal { font-weight: 700; }
#summaryPill { color: white; border-radius: 12px; padding: 4px 9px; }
#listCount { color: #7b8793; padding: 4px 3px; }
#courseCard { background: white; border: 1px solid #e1e7ed; border-radius: 4px; }
#courseCard:hover { border-color: #83c4f6; }
#courseTitle { color: #167ac5; font-size: 16px; font-weight: 700; }
#categoryBadge, #statusBadge { color: white; border-radius: 11px; padding: 3px 9px; }
#statusBadge { background: #98a5b2; }
#statusBadge[status='selected'] { background: #34ae76; }
#statusBadge[status='pending'] { background: #168eea; }
#statusBadge[status='withdrawn'], #statusBadge[status='failed'] { background: #d86c71; }
#tagLabel { color: #6d8497; }
#scheduleLine { padding-left: 4px; }
#metricLabel { color: #7d8791; min-width: 88px; }
#conflictLabel { color: #c64151; background: #fff0f1; border: 1px solid #f4c5ca; border-radius: 3px; padding: 5px 8px; }
#okLabel { color: #26965f; background: #effaf4; border: 1px solid #c3ead3; border-radius: 3px; padding: 5px 8px; }
#dayHeader { background: #eef7ff; color: #168eea; font-weight: 700; padding: 7px; }
#periodLabel { background: #f7f9fb; color: #87919c; padding: 8px 3px; }
#timeCell { background: white; border: 1px solid #eef1f4; min-height: 31px; }
#timetableEvent, #timetableEventConflict { border-radius: 4px; }
QTableWidget { background: white; border: 1px solid #e3e8ee; gridline-color: #edf0f3; }
QHeaderView::section { background: #f3f6f9; border: 0; border-bottom: 1px solid #dfe6ec; padding: 8px; color: #566575; font-weight: 700; }
#dialogTitle { color: #167ac5; font-size: 18px; font-weight: 700; }
#footer { background: #168eea; color: white; }
QScrollBar:vertical { width: 9px; background: #f0f3f6; }
QScrollBar::handle:vertical { background: #b8c5d1; border-radius: 4px; min-height: 30px; }
"""


def run_audit() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    window = MainWindow()
    window.credentials.username.setText("audit-user")
    window.credentials.password.setText("audit-password")
    window.credentials.load_button.click()
    app.processEvents()
    if not window.loaded or len(window.courses) < 10:
        raise AssertionError("离线数据没有载入")
    for label, button in window.nav_buttons.items():
        button.click()
        app.processEvents()
    for button in list(window.findChildren(QtWidgets.QPushButton)):
        try:
            if not button.isEnabled():
                continue
            if button.objectName() == "load_button":
                continue
            if button.objectName() == "detailsButton":
                QtCore.QTimer.singleShot(10, lambda: [w.accept() for w in app.topLevelWidgets() if isinstance(w, QtWidgets.QDialog)])
            button.click()
            app.processEvents()
        except RuntimeError:
            # 课程列表重绘时，旧卡片的 C++ 对象可能已经被删除。
            continue
    # 确认本地冲突检查的关键路径：AA1701 与 ISE130 同为周一 9-10。
    window._navigate("可选课程预览")
    aa = next(x for x in window.courses if x.code == "AA1701")
    window._toggle_preview(aa.course_id)
    app.processEvents()
    selected = [x for x in window.courses if x.course_id in window.selected_ids]
    if not course_conflicts(aa, [x for x in selected if x.course_id != aa.course_id]):
        raise AssertionError("冲突检测未识别 AA1701 / ISE130")
    print(f"AUDIT_OK buttons={len(window.findChildren(QtWidgets.QPushButton))} courses={len(window.courses)} selected={len(selected)}")
    window.close()
    return 0


def main() -> int:
    if "--audit" in sys.argv:
        return run_audit()
    app = QtWidgets.QApplication(sys.argv)
    app.setStyleSheet(APP_STYLE)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
