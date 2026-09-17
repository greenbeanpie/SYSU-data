"""把 API 行数据渲染为界面显示文本（纯函数，不依赖 Qt，可直接单测）。"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

_SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from sysu_course_selection_api import (  # noqa: E402
    SELECTED_CATEGORY_LABELS,
    STATUS_LABELS,
    normalise_course_row,
)

WEEKDAY_NAMES = ["一", "二", "三", "四", "五", "六", "日"]

# 页面页签 → (label, selectedType, selectedCate)（见 docs/sysu-course-selection-api.md 类型/类别映射）
PRESETS: list[tuple[str, str, str]] = [
    ("本专业·专必", "1", "11"),
    ("本专业·专选", "1", "21"),
    ("本专业·荣誉", "1", "31"),
    ("本专业·公必", "1", "10"),
    ("跨专业", "2", "21"),
    ("体育", "3", "30"),
    ("校级公选", "4", "30"),
    ("公必大英特殊查询", "5", "10"),
]

CATEGORY_CHOICES = ["11", "21", "31", "10", "30"]


def format_teaching(segments: list[Any]) -> str:
    """把 ParsedTeachingSegment 列表渲染为多行文本（非连续周次保留为多段）。"""
    if not segments:
        return ""
    lines = []
    for seg in segments:
        week = f"{seg.week_start}-{seg.week_end}周" if seg.week_start != seg.week_end \
            else f"{seg.week_start}周"
        line = (f"{seg.teacher} | {week} 星期{WEEKDAY_NAMES[seg.day_of_week]} "
                f"第{seg.start_period}-{seg.end_period}节 | {seg.location}")
        lines.append(line)
    return "\n".join(lines)


def format_exams(exams: list[Any]) -> str:
    """把 ParsedExamSchedule 列表渲染为多行文本。"""
    if not exams:
        return ""
    return "\n".join(f"{item.name}（{item.form}）{item.time}" for item in exams)


def display_row(row: dict[str, Any], selected_type: str = "1") -> dict[str, Any]:
    """把一行课程数据归一化为界面展示字段（剩余量已按页面规则截断为 0）。"""
    if not isinstance(row, dict):
        raise ValueError(f"课程行必须是对象: {row!r}")
    norm = normalise_course_row(row, selected_type)
    raw_status = str(row.get("selectedStatus", row.get("status", "")))
    return {
        "courseNum": str(row.get("courseNum", "")),
        "courseName": str(row.get("courseName", "")),
        "teachingClassId": str(row.get("teachingClassId", "")),
        "teachingClassNum": str(row.get("teachingClassNum", "")),
        "credit": str(row.get("credit", "")),
        "examFormName": str(row.get("examFormName", "")),
        "categoryLabel": selected_category_label_for(row),
        "teachingText": format_teaching(norm.get("scheduleSegments", [])),
        "examText": format_exams(norm.get("examSchedules", [])),
        "remaining": int(norm.get("remainingVacancies", 0) or 0),
        "statusCode": raw_status,
        "statusLabel": str(norm.get("statusLabel",
                                    STATUS_LABELS.get(raw_status, ""))),
        "raw": dict(row),
    }


def selected_category_label_for(row: dict[str, Any]) -> str:
    label = row.get("courseCategoryName")
    if label:
        return str(label)
    return str(SELECTED_CATEGORY_LABELS.get(str(row.get("courseCateCode", "")), ""))


def build_selected_summary(rows: list[dict[str, Any]]) -> str:
    """从已选列表行自带的汇总字段生成文本（无则按行数估算）。"""
    if not rows:
        return "暂无已选课程"
    first = rows[0]
    parts = []
    for key, label in (("sumCourse", "课程"), ("sumCredit", "学分"),
                       ("gbCount", "公必"), ("gxCount", "公选"),
                       ("zbCount", "专必"), ("zxCount", "专选")):
        value = first.get(key)
        if value not in (None, ""):
            parts.append(f"{label} {value}")
    if parts:
        return " / ".join(parts)
    return f"共 {len(rows)} 门"


def format_choose_confirm(data: dict[str, Any], max_length: int = 4000) -> str:
    """把预检返回的二次确认对象整理为可读文本。"""
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if len(text) > max_length:
        text = text[:max_length] + "\n……（内容过长已截断）"
    return "服务器返回以下二次确认信息：\n\n" + text


def format_course_detail(display: dict[str, Any]) -> str:
    """课程详情对话框文本（不含任何凭据信息）。"""
    raw = display.get("raw", {})
    lines = [
        f"课程代码：{display.get('courseNum', '')}",
        f"课程名称：{display.get('courseName', '')}",
        f"教学班号：{display.get('teachingClassNum', '')}"
        f"（ID {display.get('teachingClassId', '')}）",
        f"学分：{display.get('credit', '')}    "
        f"考试形式：{display.get('examFormName', '')}",
        f"类别：{display.get('categoryLabel', '')}    "
        f"状态：{display.get('statusLabel', '')}",
        f"余量：{display.get('remaining', '')}",
    ]
    for key, label in (("baseReceiveNum", "普通名额"), ("addReceiveNum", "跨专业名额"),
                       ("courseSelectedNum", "已选人数"), ("filterCount", "筛选人数"),
                       ("selectCount", "选课人数")):
        value = raw.get(key)
        if value is not None and value != "":
            lines.append(f"{label}：{value}")
    lines.append("上课安排：")
    teaching = display.get("teachingText", "").strip()
    lines.append(teaching if teaching else "（页面未提供）")
    lines.append("考试安排：")
    exam = display.get("examText", "").strip()
    lines.append(exam if exam else "（无）")
    return "\n".join(lines)
