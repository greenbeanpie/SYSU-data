"""主窗口：连接页 + 可选课程页 + 已选课程页。

线程模型：所有网络/会话操作通过 TaskWorker 串行执行；GUI 线程只负责
展示与弹窗。跨线程只传递不含凭据值的字典/字符串。
"""

from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from . import dialogs
from .formatting import CATEGORY_CHOICES, PRESETS, format_course_detail
from .session_ops import SessionOps
from .worker import TaskWorker

_ROLE_ROW = Qt.ItemDataRole.UserRole


def _label(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    return label


# ---------------------------------------------------------------------------
# 连接页
# ---------------------------------------------------------------------------

class ConnectionPage(QWidget):
    extractRequested = Signal()
    loadRequested = Signal()
    saveRequested = Signal()
    verifyRequested = Signal()
    forgetRequested = Signal()
    cancelRequested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)

        context_box = QGroupBox("选课上下文")
        grid = QGridLayout(context_box)
        self._context_labels: dict[str, QLabel] = {}
        for row, (key, title) in enumerate((
                ("semester", "学期"), ("stage", "阶段"),
                ("choose", "选课开放"), ("retreat", "退课开放"),
                ("time", "时间窗口"), ("cross", "跨专业"))):
            grid.addWidget(_label(title), row, 0)
            label = _label("—")
            grid.addWidget(label, row, 1)
            self._context_labels[key] = label
        layout.addWidget(context_box)

        session_box = QGroupBox("会话（隐去 Cookie 值与请求头值）")
        box = QVBoxLayout(session_box)
        self._session_text = QTextEdit()
        self._session_text.setReadOnly(True)
        self._session_text.setMinimumHeight(150)
        box.addWidget(self._session_text)
        self._store_path_label = _label("")
        box.addWidget(self._store_path_label)
        self._hint_label = _label("")
        box.addWidget(self._hint_label)
        layout.addWidget(session_box)

        buttons = QHBoxLayout()
        self.btn_extract = QPushButton("从 Chrome 提取会话…")
        self.btn_load = QPushButton("读取本地保存的会话")
        self.btn_save = QPushButton("保存当前会话（DPAPI 加密）")
        self.btn_verify = QPushButton("验证会话")
        self.btn_forget = QPushButton("忘记会话")
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setVisible(False)
        for button in (self.btn_extract, self.btn_load, self.btn_save,
                       self.btn_verify, self.btn_forget, self.btn_cancel):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        layout.addStretch(1)

        self.btn_extract.clicked.connect(self.extractRequested)
        self.btn_load.clicked.connect(self.loadRequested)
        self.btn_save.clicked.connect(self.saveRequested)
        self.btn_verify.clicked.connect(self.verifyRequested)
        self.btn_forget.clicked.connect(self.forgetRequested)
        self.btn_cancel.clicked.connect(self.cancelRequested)

    # -- 状态更新 -----------------------------------------------------------

    def set_context(self, context: Optional[dict[str, Any]]) -> None:
        if not context:
            for label in self._context_labels.values():
                label.setText("—")
            return
        self._context_labels["semester"].setText(str(context.get("semester") or "—"))
        self._context_labels["stage"].setText(
            f"{context.get('stage') or '—'}（code {context.get('stage_code') or '—'}）")
        self._context_labels["choose"].setText("是" if context.get("choose_open") else "否")
        self._context_labels["retreat"].setText("是" if context.get("retreat_open") else "否")
        self._context_labels["time"].setText(
            f"{context.get('start_time') or '—'} ~ {context.get('end_time') or '—'}")
        self._context_labels["cross"].setText(
            "是" if str(context.get("cross_major")) == "1" else "否")

    def set_summary(self, summary: Optional[dict[str, Any]]) -> None:
        if not summary:
            self._session_text.setPlainText("尚未连接会话。")
            return
        lines = [
            f"来源：{summary.get('source')}",
            f"站点：{summary.get('site_base')}",
            f"捕获时间：{summary.get('captured_at')}",
            f"Chrome：{summary.get('browser_version')}",
            f"Cookie 数量：{summary.get('cookie_count')}",
        ]
        cookies = summary.get("cookies") or []
        if cookies:
            lines.append("Cookie 清单（名称 | 域 | 路径 | 属性）：")
            for item in cookies:
                lines.append(f"  {item['name']} | {item['domain']} | "
                             f"{item['path']} | {item['flags']}")
        self._session_text.setPlainText("\n".join(lines))

    def set_store_path(self, path: Optional[str], exists: bool = False) -> None:
        text = f"本地会话文件：{path or '（未设置）'}"
        if path and exists:
            text += "（已存在，可直接「读取本地保存的会话」）"
        self._store_path_label.setText(text)

    def set_hint(self, text: str) -> None:
        self._hint_label.setText(text)

    def set_busy(self, busy: bool, extracting: bool = False) -> None:
        for button in (self.btn_extract, self.btn_load, self.btn_save,
                       self.btn_verify, self.btn_forget):
            button.setEnabled(not busy)
        self.btn_cancel.setVisible(busy and extracting)


# ---------------------------------------------------------------------------
# 可选课程页
# ---------------------------------------------------------------------------

class AvailablePage(QWidget):
    refreshRequested = Signal()
    loadMoreRequested = Signal()
    chooseRequested = Signal(dict)
    detailRequested = Signal(dict)

    COLUMNS = ["课程代码", "课程名称", "教学班号", "学分", "考试形式",
               "上课安排", "余量", "状态", "操作"]

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(_label("页签："))
        self.preset_combo = QComboBox()
        for label, _type, _cate in PRESETS:
            self.preset_combo.addItem(label)
        top.addWidget(self.preset_combo)
        top.addWidget(_label("类别："))
        self.cate_combo = QComboBox()
        self.cate_combo.addItems(CATEGORY_CHOICES)
        top.addWidget(self.cate_combo)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        top.addWidget(_label("搜索（仅限已加载）："))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("课程代码或名称…")
        self.search_edit.textChanged.connect(self._apply_filter)
        top.addWidget(self.search_edit, 1)
        self.btn_refresh = QPushButton("刷新")
        self.btn_more = QPushButton("加载更多")
        top.addWidget(self.btn_refresh)
        top.addWidget(self.btn_more)
        layout.addLayout(top)

        self.info_label = _label("未连接会话。")
        layout.addWidget(self.info_label)

        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.cellDoubleClicked.connect(self._on_double_clicked)
        layout.addWidget(self.table)

        self._rows: list[dict[str, Any]] = []
        self._total = 0
        self._actions_enabled = False
        self.busy = False

        self.btn_refresh.clicked.connect(self.refreshRequested)
        self.btn_more.clicked.connect(self.loadMoreRequested)

    def current_pair(self) -> tuple[str, str, str]:
        index = self.preset_combo.currentIndex()
        _label_, selected_type, selected_cate = PRESETS[index]
        return _label_, selected_type, self.cate_combo.currentText()

    def _on_preset_changed(self) -> None:
        _, _, selected_cate = PRESETS[self.preset_combo.currentIndex()]
        self.cate_combo.setCurrentText(selected_cate)

    def _display_row(self, row: dict[str, Any]) -> list[QTableWidgetItem]:
        values = [row.get("courseNum", ""), row.get("courseName", ""),
                  row.get("teachingClassNum", ""), row.get("credit", ""),
                  row.get("examFormName", ""), row.get("teachingText", ""),
                  str(row.get("remaining", "")), row.get("statusLabel", "")]
        items = []
        for value in values:
            item = QTableWidgetItem(str(value))
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            items.append(item)
        return items

    def _make_button(self, row: dict[str, Any], text: str, handler: Signal) -> QPushButton:
        button = QPushButton(text)
        button.setEnabled(self._actions_enabled and not self.busy)
        button.clicked.connect(lambda _=False, r=row: handler.emit(r))
        return button

    def set_action_enabled(self, enabled: bool) -> None:
        self._actions_enabled = enabled
        self._update_buttons()

    def _update_buttons(self) -> None:
        for row_index in range(self.table.rowCount()):
            widget = self.table.cellWidget(row_index, len(self.COLUMNS) - 1)
            if widget is not None:
                widget.setEnabled(self._actions_enabled and not self.busy)

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.btn_refresh.setEnabled(not busy)
        self.btn_more.setEnabled(not busy and self.has_more())
        self._update_buttons()

    def has_more(self) -> bool:
        return len(self._rows) < self._total

    def replace(self, result: dict[str, Any]) -> None:
        self._rows = list(result.get("rows", []))
        self._total = int(result.get("total", len(self._rows)))
        self._rebuild()

    def append(self, result: dict[str, Any]) -> None:
        self._rows.extend(result.get("rows", []))
        self._total = int(result.get("total", self._total))
        self._rebuild()

    def clear(self) -> None:
        self._rows = []
        self._total = 0
        self._rebuild()

    def _rebuild(self) -> None:
        self.table.setRowCount(0)
        self.table.setRowCount(len(self._rows))
        for row_index, row in enumerate(self._rows):
            items = self._display_row(row)
            items[0].setData(_ROLE_ROW, row)
            for col, item in enumerate(items):
                self.table.setItem(row_index, col, item)
            button = self._make_button(row, "选课", self.chooseRequested)
            self.table.setCellWidget(row_index, len(self.COLUMNS) - 1, button)
        self.table.resizeRowsToContents()
        label, selected_type, selected_cate = self.current_pair()
        self.info_label.setText(
            f"已加载 {len(self._rows)} / 总数 {self._total}"
            f"（页签：{label}，类型 {selected_type}，类别 {selected_cate}）")
        self._apply_filter()
        self.btn_more.setEnabled(self._actions_enabled and not self.busy
                                 and self.has_more())

    def _apply_filter(self) -> None:
        text = self.search_edit.text().strip().casefold()
        for row_index in range(self.table.rowCount()):
            row = self._rows[row_index]
            match = (not text
                     or text in str(row.get("courseName", "")).casefold()
                     or text in str(row.get("courseNum", "")).casefold())
            self.table.setRowHidden(row_index, not match)

    def _on_double_clicked(self, row: int, _column: int) -> None:
        row_data = self._rows[row] if 0 <= row < len(self._rows) else None
        if row_data:
            self.detailRequested.emit(row_data)


# ---------------------------------------------------------------------------
# 已选课程页
# ---------------------------------------------------------------------------

class SelectedPage(QWidget):
    refreshRequested = Signal()
    withdrawRequested = Signal(dict)
    detailRequested = Signal(dict)

    COLUMNS = ["课程代码", "课程名称", "教学班号", "学分", "类别",
               "上课安排", "考试安排", "余量", "状态", "操作"]

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新")
        top.addWidget(self.btn_refresh)
        top.addStretch(1)
        layout.addLayout(top)

        self.summary_label = _label("未连接会话。")
        layout.addWidget(self.summary_label)

        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.cellDoubleClicked.connect(self._on_double_clicked)
        layout.addWidget(self.table)

        self._rows: list[dict[str, Any]] = []
        self._actions_enabled = False
        self.busy = False
        self.btn_refresh.clicked.connect(self.refreshRequested)

    def set_action_enabled(self, enabled: bool) -> None:
        self._actions_enabled = enabled
        self._update_buttons()

    def _update_buttons(self) -> None:
        for row_index in range(self.table.rowCount()):
            widget = self.table.cellWidget(row_index, len(self.COLUMNS) - 1)
            if widget is not None:
                widget.setEnabled(self._actions_enabled and not self.busy)

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.btn_refresh.setEnabled(not busy)
        self._update_buttons()

    def replace(self, result: dict[str, Any]) -> None:
        self._rows = list(result.get("rows", []))
        self.summary_label.setText(str(result.get("summary", "")))
        self.table.setRowCount(0)
        self.table.setRowCount(len(self._rows))
        for row_index, row in enumerate(self._rows):
            values = [row.get("courseNum", ""), row.get("courseName", ""),
                      row.get("teachingClassNum", ""), row.get("credit", ""),
                      row.get("categoryLabel", ""), row.get("teachingText", ""),
                      row.get("examText", ""), str(row.get("remaining", "")),
                      row.get("statusLabel", "")]
            items = []
            for value in values:
                item = QTableWidgetItem(str(value))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                items.append(item)
            items[0].setData(_ROLE_ROW, row)
            for col, item in enumerate(items):
                self.table.setItem(row_index, col, item)
            button = QPushButton("退课")
            button.setEnabled(self._actions_enabled and not self.busy)
            button.clicked.connect(lambda _=False, r=row: self.withdrawRequested.emit(r))
            self.table.setCellWidget(row_index, len(self.COLUMNS) - 1, button)
        self.table.resizeRowsToContents()

    def clear(self) -> None:
        self._rows = []
        self.summary_label.setText("未连接会话。")
        self.table.setRowCount(0)

    def _on_double_clicked(self, row: int, _column: int) -> None:
        row_data = self._rows[row] if 0 <= row < len(self._rows) else None
        if row_data:
            self.detailRequested.emit(row_data)


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self, ops: Optional[SessionOps] = None,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("中大选课客户端")
        self.resize(1200, 760)

        self._ops = ops or SessionOps()
        self._worker = TaskWorker(self._ops, parent=self)
        self._worker.succeeded.connect(self._on_succeeded)
        self._worker.failed.connect(self._on_failed)
        self._worker.progress.connect(
            lambda text: self.statusBar().showMessage(text, 8000))
        self._worker.start()

        self._pending: dict[int, str] = {}
        self._pending_args: dict[int, dict[str, Any]] = {}
        self._busy_count = 0
        self._connected = False
        self._context: Optional[dict[str, Any]] = None

        self._build_ui()
        self._refresh_connection_page()
        self._update_action_states()

    # ------------------------------------------------------------- 界面构建

    def _build_ui(self) -> None:
        self.tabs = QTabWidget()
        self.connection_page = ConnectionPage()
        self.available_page = AvailablePage()
        self.selected_page = SelectedPage()
        self.tabs.addTab(self.connection_page, "连接与会话")
        self.tabs.addTab(self.available_page, "可选课程")
        self.tabs.addTab(self.selected_page, "已选课程")
        self.setCentralWidget(self.tabs)

        self.connection_page.extractRequested.connect(self._on_extract)
        self.connection_page.loadRequested.connect(self._on_load_store)
        self.connection_page.saveRequested.connect(self._on_save_store)
        self.connection_page.verifyRequested.connect(self._on_verify)
        self.connection_page.forgetRequested.connect(self._on_forget)
        self.connection_page.cancelRequested.connect(self._on_cancel_extract)

        self.available_page.refreshRequested.connect(self._on_refresh_available)
        self.available_page.loadMoreRequested.connect(self._on_load_more)
        self.available_page.chooseRequested.connect(self._on_choose)
        self.available_page.detailRequested.connect(self._on_detail)

        self.selected_page.refreshRequested.connect(self._on_refresh_selected)
        self.selected_page.withdrawRequested.connect(self._on_withdraw)
        self.selected_page.detailRequested.connect(self._on_detail)

        self._refresh_connection_page()

    def _refresh_connection_page(self) -> None:
        self.connection_page.set_store_path(self._ops.store_path,
                                            self._ops.store_exists())
        self.connection_page.set_summary(self._ops.session_summary())
        self.connection_page.set_context(self._ops.context_payload())
        if not self._ops.is_connected():
            self.connection_page.set_hint(
                "请先从本机 Chrome 提取会话，或读取之前加密保存的本地会话。")

    # ------------------------------------------------------------- 任务提交

    def _submit(self, action: str, fn, **kwargs: Any) -> None:
        task_id = self._worker.submit(fn, **kwargs)
        self._pending[task_id] = action
        self._pending_args[task_id] = dict(kwargs)
        if action in ("refresh_available", "refresh_selected", "load_more"):
            self.statusBar().showMessage("正在加载列表…", 5000)
        self._set_busy(True)

    def _set_busy(self, busy: bool) -> None:
        if busy:
            self._busy_count += 1
        else:
            self._busy_count = max(0, self._busy_count - 1)
        is_busy = self._busy_count > 0
        self.available_page.set_busy(is_busy)
        self.selected_page.set_busy(is_busy)
        self.connection_page.set_busy(is_busy,
                                      extracting=self._pending_extract_active())

    def _pending_extract_active(self) -> bool:
        return "extract" in self._pending.values()

    # ------------------------------------------------------------- 回调入口

    def _on_extract(self) -> None:
        if not dialogs.confirm(
                self,
                "将从本机 Chrome 提取教务会话。\n"
                "若 Chrome 未开启调试端口，会先关闭并重启 Chrome（当前所有 "
                "Chrome 窗口都会被关闭），并打开教务站点。\n"
                "流程只与本机 127.0.0.1 通信，凭据不会上传。继续吗？",
                title="从 Chrome 提取会话"):
            return
        self._submit("extract", self._ops.extract_from_chrome)
        self.statusBar().showMessage(
            "正在从 Chrome 提取会话…（如提示登录，请在 Chrome 中完成；"
            "可点「取消」中止等待）", 15000)

    def _on_cancel_extract(self) -> None:
        self._worker.request_cancel()
        self.statusBar().showMessage("正在取消提取…", 5000)

    def _on_load_store(self) -> None:
        self._submit("load_store", self._ops.load_from_store)

    def _on_save_store(self) -> None:
        self._submit("save_store", self._ops.save_to_store)

    def _on_verify(self) -> None:
        self._submit("verify", self._ops.verify)

    def _on_forget(self) -> None:
        if not dialogs.confirm(self, "将从内存中清除当前会话（本地加密文件不受影响）。继续吗？"):
            return
        self._submit("forget", self._ops.forget)

    def _on_refresh_available(self) -> None:
        if not self._can_load():
            return
        label, selected_type, selected_cate = self.available_page.current_pair()
        self._submit("refresh_available", self._ops.load_available_page,
                     semester_year=self._context["semester"],
                     selected_type=selected_type, selected_cate=selected_cate,
                     page_no=1, page_size=10)

    def _on_load_more(self) -> None:
        if not self._can_load():
            return
        label, selected_type, selected_cate = self.available_page.current_pair()
        page_no = (self.available_page.table.rowCount() // 10) + 1
        if self.available_page.has_more():
            self._submit("load_more", self._ops.load_available_page,
                         semester_year=self._context["semester"],
                         selected_type=selected_type,
                         selected_cate=selected_cate,
                         page_no=page_no, page_size=10)

    def _on_refresh_selected(self) -> None:
        if not self._connected:
            return
        self._submit("refresh_selected", self._ops.load_selected)

    def _on_choose(self, row: dict[str, Any]) -> None:
        if not self._connected:
            dialogs.error(self, "尚未连接会话。")
            return
        _, selected_type, selected_cate = self.available_page.current_pair()
        self._submit("choose_precheck", self._ops.choose_precheck,
                     clazz_id=str(row.get("teachingClassId", "")),
                     selected_type=selected_type,
                     selected_cate=selected_cate)

    def _on_withdraw(self, row: dict[str, Any]) -> None:
        if not self._connected:
            dialogs.error(self, "尚未连接会话。")
            return
        if not dialogs.confirm(
                self,
                f"确认退课：{row.get('courseName', '')} "
                f"（教学班 {row.get('teachingClassNum', '')}）？",
                title="退课确认"):
            return
        self._submit("withdraw", self._ops.withdraw,
                     clazz_id=str(row.get("teachingClassId", "")),
                     selected_type="1")

    def _on_detail(self, row: dict[str, Any]) -> None:
        dialogs.info(self, format_course_detail(row), title="课程详情")

    # ------------------------------------------------------------- 任务结果

    def _on_succeeded(self, task_id: int, result: object) -> None:
        action = self._pending.pop(task_id, None)
        args = self._pending_args.pop(task_id, None) or {}
        if action == "extract" or action == "load_store":
            payload = result if isinstance(result, dict) else {}
            self._apply_connected(payload)
        elif action == "save_store":
            dialogs.info(self, f"会话已加密保存到：\n{result}", title="保存成功")
        elif action == "verify":
            payload = result if isinstance(result, dict) else {}
            context = payload.get("context") or {}
            dialogs.info(
                self,
                f"会话有效。学期 {context.get('semester')}，"
                f"阶段 {context.get('stage')}，已选 {payload.get('selected_total', 0)} 个教学班。",
                title="会话验证通过")
            self._apply_connected({"context": context,
                                   "summary": self._ops.session_summary(),
                                   "store_path": self._ops.store_path})
        elif action == "forget":
            self._apply_disconnected()
            self.statusBar().showMessage("已清除内存中的会话。", 5000)
        elif action == "refresh_selected":
            payload = result if isinstance(result, dict) else {}
            self.selected_page.replace(payload)
            self.statusBar().showMessage(
                f"已选课程加载完成：{len(payload.get('rows', []))} 行。", 5000)
        elif action == "refresh_available":
            self.available_page.replace(result if isinstance(result, dict) else {})
        elif action == "load_more":
            self.available_page.append(result if isinstance(result, dict) else {})
        elif action == "choose_precheck" or action == "choose_confirm":
            payload = result if isinstance(result, dict) else {}
            self._handle_choose_result(payload, args, first_stage=action == "choose_precheck")
        elif action == "withdraw":
            payload = result if isinstance(result, dict) else {}
            dialogs.info(self, str(payload.get("message", "")), title="退课")
            self._refresh_lists()
        self._set_busy(False)
        self._update_action_states()

    def _on_failed(self, task_id: int, message: str) -> None:
        action = self._pending.pop(task_id, None)
        self._pending_args.pop(task_id, None)
        if "取消" in message:
            self.statusBar().showMessage("操作已取消。", 5000)
        else:
            dialogs.error(self, message, title="操作失败")
        self._set_busy(False)
        self._update_action_states()

    # ------------------------------------------------------------- 业务处理

    def _apply_connected(self, payload: dict[str, Any]) -> None:
        self._connected = True
        self._context = payload.get("context") or {}
        self.connection_page.set_context(self._context)
        self.connection_page.set_summary(payload.get("summary") or self._ops.session_summary())
        self.connection_page.set_hint("")
        self.statusBar().showMessage(
            f"会话已连接：学期 {self._context.get('semester')}，"
            f"阶段 {self._context.get('stage')}。", 8000)
        self._refresh_lists()

    def _apply_disconnected(self) -> None:
        self._connected = False
        self._context = None
        self.connection_page.set_context(None)
        self.connection_page.set_summary(None)
        self.available_page.clear()
        self.selected_page.clear()
        self._update_action_states()

    def _can_load(self) -> bool:
        if not self._connected or not self._context:
            dialogs.error(self, "尚未连接会话，请先在「连接」页提取或读取会话。")
            return False
        if not self._context.get("semester"):
            dialogs.error(self, "选课上下文缺少学期信息。")
            return False
        return True

    def _handle_choose_result(self, payload: dict[str, Any], args: dict[str, Any],
                              *, first_stage: bool) -> None:
        kind = payload.get("kind", "error")
        if kind == "success":
            dialogs.info(self, str(payload.get("message", "")), title="选课")
            self._refresh_lists()
        elif kind == "confirm" and first_stage:
            if dialogs.confirm_choose(self, payload.get("data") or {}):
                self._submit("choose_confirm", self._ops.choose_confirm, **args)
        else:
            dialogs.error(self, str(payload.get("message", "")), title="选课")

    def _refresh_lists(self) -> None:
        if not self._connected:
            return
        self._on_refresh_selected()
        self._on_refresh_available()

    def _current_pair(self) -> tuple[str, str]:
        _, selected_type, selected_cate = self.available_page.current_pair()
        return selected_type, selected_cate

    def _update_action_states(self) -> None:
        choose_open = bool(self._connected and self._context
                           and self._context.get("choose_open"))
        retreat_open = bool(self._connected and self._context
                            and self._context.get("retreat_open"))
        self.available_page.set_action_enabled(choose_open)
        self.selected_page.set_action_enabled(retreat_open)
        self.available_page.btn_refresh.setEnabled(self._connected)
        self.selected_page.btn_refresh.setEnabled(self._connected)

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._worker.stop()
        super().closeEvent(event)
