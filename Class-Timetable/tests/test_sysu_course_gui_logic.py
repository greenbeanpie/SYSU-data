"""sysu_course_gui 纯逻辑测试（formatting + session_ops，不启动 Qt 事件循环）。

运行：python tests/test_sysu_course_gui_logic.py
"""

from __future__ import annotations

import os
import sys
import unittest
from types import SimpleNamespace

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from scripts.sysu_course_gui import formatting
from scripts.sysu_course_gui.session_ops import (
    SessionNotConnectedError,
    SessionOps,
)


class FakeResponse:
    def __init__(self, ok=True, code="200", message="", data=None):
        self.ok = bool(ok)
        self.code = code
        self.message = message
        self.data = data


class FakeClient:
    """可编程的 API 客户端桩。"""

    def __init__(self, *, context=None, selected=None, available=None,
                 choose_response=None, confirm_response=None,
                 withdraw_response=None, raise_on=None):
        self.context = context or {"semesterYear": "2026-1",
                                   "electiveCourseStageName": "改补选",
                                   "electiveCourseStageCode": "3",
                                   "chooseCourseStatus": "1",
                                   "retreatCourseStatus": "1",
                                   "startTime": "2026-09-01 13:00:00",
                                   "endTime": "2026-09-12 09:00:00",
                                   "crossMajor": "1"}
        self.selected = selected or []
        self.available = available or []
        self.choose_response = choose_response or FakeResponse(data="选课成功!")
        self.confirm_response = confirm_response or FakeResponse(data="选课成功!")
        self.withdraw_response = withdraw_response or FakeResponse(data="退课成功！")
        self.raise_on = raise_on
        self.calls: list[tuple] = []
        if self.raise_on:
            raise self.raise_on  # 构造即失败，模拟 session_to_client 抛错

    def get_selection_context(self):
        self.calls.append(("get_selection_context",))
        return self.context

    def list_selected(self):
        self.calls.append(("list_selected",))
        return SimpleNamespace(total=len(self.selected), rows=self.selected)

    def list_available_page(self, *, semester_year, selected_type,
                            selected_cate, page_no=1, page_size=10, **kwargs):
        self.calls.append(("list_available_page", semester_year, selected_type,
                           selected_cate, page_no, page_size))
        return SimpleNamespace(total=len(self.available), rows=self.available)

    def choose_course(self, *, clazz_id, selected_type, selected_cate, check=True):
        self.calls.append(("choose_course", clazz_id, selected_type,
                           selected_cate, check))
        return self.choose_response

    def confirm_course(self, *, clazz_id, selected_type, selected_cate):
        self.calls.append(("confirm_course", clazz_id, selected_type, selected_cate))
        return self.confirm_response

    def withdraw_course(self, *, clazz_id, selected_type, course_id=None):
        self.calls.append(("withdraw_course", clazz_id, selected_type, course_id))
        return self.withdraw_response


def make_session(secret="TOP-SECRET-COOKIE-7f3a"):
    import sysu_credential_bridge as bridge
    return bridge.ChromeSession(
        site_base="https://jwxt.sysu.edu.cn/",
        api_url="https://jwxt.sysu.edu.cn/x",
        captured_at="2026-01-01T00:00:00+00:00",
        browser_version="152.0",
        source={"method": "cdp", "host": "127.0.0.1:9222"},
        cookies={"JSESSIONID": secret},
        cookie_meta={"JSESSIONID": {"domain": "jwxt.sysu.edu.cn", "path": "/",
                                    "http_only": True, "secure": True,
                                    "same_site": "Lax", "expires": 0,
                                    "session": True}},
        headers={"User-Agent": "SECRET-UA-001"},
        probe={"mode": "ok", "semester": "2026-1"},
    )


def make_raw_course(**overrides):
    row = {
        "courseId": "C1", "courseNum": "MA189", "courseName": "高等数学一（I）",
        "teachingClassId": "TC1", "teachingClassNum": "01",
        "credit": "5", "examFormName": "笔试",
        "courseCateCode": "11", "courseCategoryName": "",
        "teachingTimePlace": "赖海容;1-8每周星期一第5节-第6节;教一301,"
                             "赖海容;10-10每周星期一第5节-第6节;教一301",
        "scheduleExamTime": "期中,笔试,2026-10-20 09:00;",
        "selectedStatus": "0", "courseSelectedNum": 90, "baseReceiveNum": 100,
        "addReceiveNum": 20, "selectCount": 90, "filterCount": 2,
    }
    row.update(overrides)
    return row


class TestFormatting(unittest.TestCase):
    def test_teaching_multiline_non_continuous_weeks(self):
        raw = make_raw_course()
        display = formatting.display_row(raw)
        text = display["teachingText"]
        self.assertIn("1-8周", text)
        self.assertIn("10周", text)          # 单周段（10-10）独立显示
        self.assertIn("赖海容", text)
        self.assertIn("教一301", text)
        self.assertEqual(text.count("\n"), 1)

    def test_teaching_empty(self):
        raw = make_raw_course(teachingTimePlace="")
        display = formatting.display_row(raw)
        self.assertEqual(display["teachingText"], "")

    def test_exam_format(self):
        raw = make_raw_course()
        display = formatting.display_row(raw)
        self.assertIn("期中（笔试）2026-10-20 09:00", display["examText"])

    def test_remaining_clamped_to_zero(self):
        raw = make_raw_course(courseSelectedNum=120, baseReceiveNum=100)
        display = formatting.display_row(raw)
        self.assertEqual(display["remaining"], 0)

    def test_remaining_uses_select_count_for_selected_rows(self):
        raw = make_raw_course(courseSelectedNum=None)
        del raw["courseSelectedNum"]
        raw["selectCount"] = 120
        raw["baseReceiveNum"] = 100
        display = formatting.display_row(raw)
        self.assertEqual(display["remaining"], 0)

    def test_status_and_labels(self):
        raw = make_raw_course()
        display = formatting.display_row(raw)
        self.assertEqual(display["statusCode"], "0")
        self.assertEqual(display["statusLabel"], "未选")
        self.assertEqual(display["categoryLabel"], "专必")

    def test_selected_summary_fields(self):
        raw = make_raw_course(sumCourse="10", sumCredit="32", gbCount="3")
        summary = formatting.build_selected_summary([raw])
        self.assertIn("课程 10", summary)
        self.assertIn("学分 32", summary)
        self.assertIn("公必 3", summary)

    def test_confirm_text_has_dict_and_truncates(self):
        data = {"message": "已选课程冲突", "details": {"course": "MA189"}}
        text = formatting.format_choose_confirm(data, max_length=50)
        self.assertIn("已选课程冲突", text)
        self.assertIn("截断", text)

    def test_detail_dialog_no_secrets(self):
        display = formatting.display_row(make_raw_course())
        text = formatting.format_course_detail(display)
        for token in ("TOP-SECRET", "JSESSIONID", "SECRET-UA"):
            self.assertNotIn(token, text)


class TestSessionOps(unittest.TestCase):
    def setUp(self):
        self.ops = SessionOps(client_factory=lambda _session: FakeClient(),
                              store_path=None)
        import tempfile
        self.tmp = tempfile.mkdtemp()
        self.ops.store_path = os.path.join(self.tmp, "session.bin")

    def test_requires_connected(self):
        with self.assertRaises(SessionNotConnectedError):
            self.ops.load_selected()

    def test_verify_passes_through_and_maps_context(self):
        self.ops._adopt(make_session(), verify=False)
        self.ops.client = FakeClient()
        result = self.ops.verify()
        self.assertEqual(result["context"]["semester"], "2026-1")
        self.assertTrue(result["context"]["choose_open"])
        self.assertTrue(result["context"]["retreat_open"])

    def test_load_selected_normalises_rows(self):
        self.ops._adopt(make_session(), verify=False)
        self.ops.client = FakeClient(selected=[make_raw_course()])
        result = self.ops.load_selected()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["rows"][0]["courseNum"], "MA189")
        self.assertIn("10周", result["rows"][0]["teachingText"])

    def test_available_page_forwards_params(self):
        self.ops._adopt(make_session(), verify=False)
        self.ops.client = FakeClient(available=[make_raw_course()])
        result = self.ops.load_available_page(
            semester_year="2026-1", selected_type="1", selected_cate="11",
            page_no=2, page_size=10)
        self.assertEqual(result["page_no"], 2)
        self.assertEqual(result["total"], 1)
        (method, semester, s_type, s_cate, page_no, page_size) = \
            self.ops.client.calls[0]
        self.assertEqual((semester, s_type, s_cate, page_no, page_size),
                         ("2026-1", "1", "11", 2, 10))

    def test_choose_precheck_string_is_success(self):
        self.ops._adopt(make_session(), verify=False)
        self.ops.client = FakeClient(choose_response=FakeResponse(data="选课成功!"))
        result = self.ops.choose_precheck(clazz_id="TC1", selected_type="1",
                                          selected_cate="11")
        self.assertEqual(result, {"kind": "success", "message": "选课成功!"})
        self.assertEqual(self.ops.client.calls[0][4], True)  # check=True

    def test_choose_precheck_dict_is_confirm(self):
        self.ops._adopt(make_session(), verify=False)
        self.ops.client = FakeClient(
            choose_response=FakeResponse(data={"message": "课程冲突"}))
        result = self.ops.choose_precheck(clazz_id="TC1", selected_type="1",
                                          selected_cate="11")
        self.assertEqual(result["kind"], "confirm")
        self.assertEqual(result["data"]["message"], "课程冲突")

    def test_choose_confirm_sends_check_false(self):
        self.ops._adopt(make_session(), verify=False)
        self.ops.client = FakeClient(
            confirm_response=FakeResponse(data="选课成功，等待筛选!"))
        result = self.ops.choose_confirm(clazz_id="TC1", selected_type="1",
                                         selected_cate="11")
        self.assertEqual(result["kind"], "success")
        self.assertEqual(self.ops.client.calls[0][0], "confirm_course")

    def test_withdraw_success_and_error(self):
        self.ops._adopt(make_session(), verify=False)
        self.ops.client = FakeClient(withdraw_response=FakeResponse(data="退课成功！"))
        self.assertEqual(self.ops.withdraw(clazz_id="TC1", selected_type="1"),
                         {"kind": "success", "message": "退课成功！"})
        self.ops.client = FakeClient(
            withdraw_response=FakeResponse(ok=False, code="500",
                                           message="系统繁忙"))
        result = self.ops.withdraw(clazz_id="TC1", selected_type="1")
        self.assertEqual(result["kind"], "error")
        self.assertIn("系统繁忙", result["message"])

    def test_no_secrets_in_any_display_output(self):
        secret = "TOP-SECRET-COOKIE-7f3a"
        self.ops._adopt(make_session(secret=secret), verify=False)
        self.ops.client = FakeClient(selected=[make_raw_course()])
        payloads = [
            str(self.ops.session_summary()),
            str(self.ops.context_payload()),
            str(self.ops.load_selected()),
            self.ops.normalize_error(SessionNotConnectedError("x")),
        ]
        rendered = "\n".join(payloads)
        self.assertNotIn(secret, rendered)
        self.assertNotIn("SECRET-UA-001", rendered)

    def test_normalize_error_logged_hint_and_os(self):
        import sysu_course_selection_api as api
        mapped = self.ops.normalize_error(
            api.SysuCourseSelectionError("教务 API HTTP 失败: HTTP 401, payload={}"))
        self.assertIn("会话可能已过期", mapped)
        mapped2 = self.ops.normalize_error(OSError("连接被拒绝"))
        self.assertIn("网络/系统错误", mapped2)
        mapped3 = self.ops.normalize_error(RuntimeError("boom"))
        self.assertIn("未知错误", mapped3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
