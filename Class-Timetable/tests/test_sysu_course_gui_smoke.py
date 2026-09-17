"""GUI 冒烟测试（离屏平台，不显示窗口，不访问网络）。

运行：python tests/test_sysu_course_gui_smoke.py
"""

from __future__ import annotations

import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


class TestGuiSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError as exc:  # pragma: no cover
            raise unittest.SkipTest(f"PySide6 不可用: {exc}")
        cls.App = QApplication
        if QApplication.instance() is None:
            cls._owns_app = True
            cls.app = QApplication([])
        else:
            cls._owns_app = False
            cls.app = QApplication.instance()

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "_owns_app", False):
            cls.app.quit()

    def test_main_window_constructs_with_three_tabs(self):
        from scripts.sysu_course_gui.main_window import MainWindow
        from scripts.sysu_course_gui.session_ops import SessionOps

        window = MainWindow(ops=SessionOps())
        self.addCleanup(window.close)
        self.assertEqual(window.tabs.count(), 3)
        self.assertEqual(window.tabs.tabText(0), "连接与会话")
        self.assertEqual(window.tabs.tabText(1), "可选课程")
        self.assertEqual(window.tabs.tabText(2), "已选课程")
        # 未连接时刷新按钮禁用
        self.assertFalse(window.available_page.btn_refresh.isEnabled())
        self.assertFalse(window.selected_page.btn_refresh.isEnabled())

    def test_available_page_render_and_search_filter(self):
        from scripts.sysu_course_gui import formatting
        from scripts.sysu_course_gui.main_window import AvailablePage

        page = AvailablePage()
        self.addCleanup(page.close)
        rows = [formatting.display_row({
            "courseId": "C1", "courseNum": "MA189", "courseName": "高等数学一（I）",
            "teachingClassId": "TC1", "teachingClassNum": "01",
            "credit": "5", "examFormName": "笔试", "courseCateCode": "11",
            "teachingTimePlace": "赖海容;1-8每周星期一第5节-第6节;教一301",
            "scheduleExamTime": "", "selectedStatus": "0",
            "courseSelectedNum": 90, "baseReceiveNum": 100,
        })]
        rows.append(formatting.display_row({
            "courseId": "C2", "courseNum": "AR034", "courseName": "五线谱读谱视唱",
            "teachingClassId": "TC2", "teachingClassNum": "02",
            "credit": "1", "examFormName": "考察", "courseCateCode": "21",
            "teachingTimePlace": "", "scheduleExamTime": "", "selectedStatus": "0",
            "courseSelectedNum": 5, "baseReceiveNum": 60,
        }))
        page.replace({"total": 2, "rows": rows})
        self.assertEqual(page.table.rowCount(), 2)
        self.assertEqual(page._rows[0]["courseNum"], "MA189")
        page.search_edit.setText("MA189")
        self.assertFalse(page.table.isRowHidden(0))
        self.assertTrue(page.table.isRowHidden(1))
        page.search_edit.setText("不存在的课")
        self.assertTrue(page.table.isRowHidden(0))
        self.assertTrue(page.table.isRowHidden(1))
        page.search_edit.setText("")
        self.assertFalse(page.table.isRowHidden(0))
        # 未连接/未开放时按钮禁用
        page.set_action_enabled(True)
        button = page.table.cellWidget(0, len(page.COLUMNS) - 1)
        self.assertTrue(button.isEnabled())
        page.set_action_enabled(False)
        self.assertFalse(button.isEnabled())

    def test_store_connect_flow(self):
        """端到端（离屏，无网络）：DPAPI 存储 -> 连接 -> 两列表自动刷新。"""
        import tempfile
        import time

        import sysu_credential_bridge as bridge
        from scripts.sysu_course_gui.main_window import MainWindow
        from scripts.sysu_course_gui.session_ops import SessionOps
        from test_sysu_course_gui_logic import FakeClient, make_raw_course, make_session

        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "session.bin")
        bridge.save_persisted_session(make_session("FAKE-SECRET-VALUE-77"), path)

        ops = SessionOps(
            client_factory=lambda _s: FakeClient(
                selected=[make_raw_course()],
                available=[make_raw_course()]),
            store_path=path,
        )
        window = MainWindow(ops=ops)
        self.addCleanup(window.close)
        window._on_load_store()

        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and not window._connected:
            self.app.processEvents()
            time.sleep(0.05)
        self.assertTrue(window._connected, "连接流程未完成")
        self.assertEqual(
            window.connection_page._context_labels["semester"].text(), "2026-1")

        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and                 window.available_page.table.rowCount() == 0:
            self.app.processEvents()
            time.sleep(0.05)
        self.assertEqual(window.available_page.table.rowCount(), 1)
        self.assertEqual(window.selected_page.table.rowCount(), 1)

        text = window.connection_page._session_text.toPlainText()
        self.assertNotIn("FAKE-SECRET-VALUE-77", text)  # Cookie 值不得出现
        self.assertIn("JSESSIONID", text)               # 名称允许（脱敏清单）


    def test_choose_withdraw_flow(self):
        """选课两阶段 + 退课（弹窗打桩，无网络）。"""
        import tempfile
        import time

        import sysu_credential_bridge as bridge
        from scripts.sysu_course_gui import dialogs
        from scripts.sysu_course_gui.main_window import MainWindow
        from scripts.sysu_course_gui.session_ops import SessionOps
        from test_sysu_course_gui_logic import (
            FakeClient, FakeResponse, make_raw_course, make_session,
        )

        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "session.bin")
        bridge.save_persisted_session(make_session("FAKE-SECRET-VALUE-77"), path)

        fake = FakeClient(
            selected=[make_raw_course()],
            available=[make_raw_course()],
            choose_response=FakeResponse(data={"message": "课程时间冲突"}),
            confirm_response=FakeResponse(data="选课成功，等待筛选!"),
            withdraw_response=FakeResponse(data="退课成功！"),
        )
        ops = SessionOps(client_factory=lambda _s: fake, store_path=path)
        window = MainWindow(ops=ops)
        self.addCleanup(window.close)

        # 打桩所有弹窗（不阻塞测试进程）
        def noop(*_a, **_k):
            return True
        dialogs.info = noop
        dialogs.error = noop
        dialogs.confirm = noop
        dialogs.confirm_choose = noop

        def wait_until(predicate, timeout=8.0):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                self.app.processEvents()
                if predicate():
                    return True
                time.sleep(0.05)
            return False

        window._on_load_store()
        self.assertTrue(wait_until(lambda: window._connected))
        self.assertTrue(wait_until(
            lambda: window.available_page.table.rowCount() > 0
            and window.selected_page.table.rowCount() > 0))

        # 选课：预检返回对象 -> 确认 -> 二次提交
        row = window.available_page._rows[0]
        window._on_choose(row)
        self.assertTrue(wait_until(lambda: any(
            c[0] == "choose_course" and c[4] is True for c in fake.calls)))
        self.assertTrue(wait_until(lambda: any(
            c[0] == "confirm_course" for c in fake.calls)))

        # 退课：确认 -> 成功
        selected_row = window.selected_page._rows[0]
        window._on_withdraw(selected_row)
        self.assertTrue(wait_until(lambda: any(
            c[0] == "withdraw_course" for c in fake.calls)))
        withdraw_call = next(c for c in fake.calls if c[0] == "withdraw_course")
        self.assertEqual(withdraw_call[1], "TC1")
        self.assertEqual(withdraw_call[3], None)



if __name__ == "__main__":
    unittest.main(verbosity=2)
