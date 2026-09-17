"""会话与任务逻辑（不依赖 Qt，可单测）。

SessionOps 封装：
- 凭据获取/加密存储（复用 sysu_credential_bridge）；
- API 客户端构造（复用 python API 模块）；
- 已选/可选课程读取、选课两阶段、退课；
- 错误信息归一化。

安全约定：本模块所有返回值都是"可展示的字符串/字典"，绝不包含 Cookie 值或
请求头值；Cookie 只存在于内存中的 ChromeSession/客户端对象里。
"""

from __future__ import annotations

import os
import sys
from typing import Any, Callable, Optional

_SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import sysu_course_selection_api as api  # noqa: E402
import sysu_credential_bridge as bridge  # noqa: E402

from . import formatting  # noqa: E402


class SessionOpsError(RuntimeError):
    """会话/操作层的可读错误。"""


class SessionNotConnectedError(SessionOpsError):
    """尚未建立可用会话。"""


class SessionOps:
    """由 TaskWorker 在后台线程中调用的会话与选课操作集合。"""

    def __init__(self, *, client_factory: Optional[Callable[[Any], Any]] = None,
                 store_path: Optional[str] = None) -> None:
        self._client_factory = client_factory or bridge.session_to_client
        self.store_path = store_path or bridge.default_store_path()
        self.session: Optional[bridge.ChromeSession] = None
        self.client: Any = None
        self.context: Optional[dict[str, Any]] = None

    # ------------------------------------------------------------------ 状态

    def is_connected(self) -> bool:
        return self.client is not None and self.context is not None

    def session_summary(self) -> Optional[dict[str, Any]]:
        """脱敏会话摘要（名称/域/属性，无值），未连接时为 None。"""
        return self.session.redacted_summary() if self.session else None

    def context_payload(self) -> Optional[dict[str, Any]]:
        return self._context_payload(self.context) if self.context else None

    @staticmethod
    def _context_payload(context: dict[str, Any]) -> dict[str, Any]:
        return {
            "semester": context.get("semesterYear"),
            "stage": context.get("electiveCourseStageName"),
            "stage_code": context.get("electiveCourseStageCode"),
            "choose_open": str(context.get("chooseCourseStatus")) == "1",
            "retreat_open": str(context.get("retreatCourseStatus")) == "1",
            "start_time": context.get("startTime"),
            "end_time": context.get("endTime"),
            "cross_major": context.get("crossMajor"),
        }

    # -------------------------------------------------------------- 会话接入

    def _adopt(self, session: bridge.ChromeSession, *, verify: bool = True) -> None:
        """接入会话：构造客户端并做一次只读上下文校验。"""
        self.session = session
        self.client = self._client_factory(session)
        self.context = None
        if verify:
            context = self.client.get_selection_context()
            if not isinstance(context, dict):
                raise SessionOpsError("选课上下文格式异常。")
            self.context = context

    def _connected_payload(self) -> dict[str, Any]:
        return {
            "summary": self.session_summary(),
            "context": self.context_payload(),
            "store_path": self.store_path,
        }

    def extract_from_chrome(self, *, site: str = bridge.DEFAULT_SITE,
                            wait_login: float = 180.0,
                            should_stop: Optional[Callable[[], bool]] = None,
                            yes: bool = True) -> dict[str, Any]:
        """从本机 Chrome 提取会话（可能重启浏览器，见 bridge 说明）。

        yes=True 表示调用方已经向用户确认过"关闭并重启 Chrome"。
        """
        session = bridge.extract_session(site=site, wait_login=wait_login,
                                         should_stop=should_stop, yes=yes)
        self._adopt(session)
        return self._connected_payload()

    def load_from_store(self) -> dict[str, Any]:
        session = bridge.load_persisted_session(self.store_path)
        self._adopt(session)
        return self._connected_payload()

    def save_to_store(self) -> str:
        self._require_connected()
        return bridge.save_persisted_session(self.session, self.store_path)

    def forget(self) -> None:
        self.session = None
        self.client = None
        self.context = None

    def store_exists(self) -> bool:
        return os.path.isfile(self.store_path)

    def verify(self) -> dict[str, Any]:
        """重验会话：刷新上下文并统计已选数量（只读）。"""
        self._require_connected()
        context = self.client.get_selection_context()
        if not isinstance(context, dict):
            raise SessionOpsError("选课上下文格式异常。")
        self.context = context
        selected = self.client.list_selected()
        rows = selected.rows if hasattr(selected, "rows") else []
        return {"context": self._context_payload(context), "selected_total": len(rows)}

    # ---------------------------------------------------------------- 课程

    def _require_connected(self) -> None:
        if self.client is None:
            raise SessionNotConnectedError("尚未连接会话，请先在「连接」页提取或读取会话。")

    def load_selected(self) -> dict[str, Any]:
        """读取全部已选教学班（页面规则：pageNo=1 递增 pageSize）。"""
        self._require_connected()
        page = self.client.list_selected()
        rows = page.rows if hasattr(page, "rows") else []
        return {
            "total": getattr(page, "total", len(rows)),
            "rows": [formatting.display_row(r) for r in rows],
            "summary": formatting.build_selected_summary(rows),
        }

    def load_available_page(self, *, semester_year: str, selected_type: str,
                            selected_cate: str, page_no: int = 1,
                            page_size: int = 10) -> dict[str, Any]:
        """读取一页可选教学班（"加载更多"由界面逐页追加）。"""
        self._require_connected()
        page = self.client.list_available_page(
            semester_year=semester_year, selected_type=selected_type,
            selected_cate=selected_cate, page_no=page_no, page_size=page_size,
        )
        rows = page.rows if hasattr(page, "rows") else []
        return {
            "total": getattr(page, "total", len(rows)),
            "page_no": page_no,
            "rows": [formatting.display_row(r, selected_type) for r in rows],
        }

    def choose_precheck(self, *, clazz_id: str, selected_type: str,
                        selected_cate: str) -> dict[str, Any]:
        """选课预检（check=true）。"""
        self._require_connected()
        response = self.client.choose_course(
            clazz_id=clazz_id, selected_type=selected_type,
            selected_cate=selected_cate, check=True,
        )
        return self._choose_result(response)

    def choose_confirm(self, *, clazz_id: str, selected_type: str,
                       selected_cate: str) -> dict[str, Any]:
        """选课二次确认（check=false）。"""
        self._require_connected()
        response = self.client.confirm_course(
            clazz_id=clazz_id, selected_type=selected_type,
            selected_cate=selected_cate,
        )
        return self._choose_result(response)

    def withdraw(self, *, clazz_id: str, selected_type: str,
                 course_id: Optional[str] = None) -> dict[str, Any]:
        """退课。已选列表按页面最小请求体（clazzId+selectedType）。"""
        self._require_connected()
        response = self.client.withdraw_course(
            clazz_id=clazz_id, selected_type=selected_type, course_id=course_id,
        )
        if getattr(response, "ok", False):
            return {"kind": "success",
                    "message": str(response.data or "退课成功！")}
        return {"kind": "error",
                "message": f"退课失败：code={response.code} {response.message}"}

    @staticmethod
    def _choose_result(response: Any) -> dict[str, Any]:
        if not getattr(response, "ok", False):
            return {"kind": "error",
                    "message": f"选课失败：code={response.code} {response.message}"}
        data = response.data
        if isinstance(data, str):
            return {"kind": "success", "message": data}
        if isinstance(data, dict):
            return {"kind": "confirm", "data": data}
        return {"kind": "success", "message": str(data or "")}

    # ------------------------------------------------------------ 错误归一

    def normalize_error(self, exc: BaseException) -> str:
        """把底层异常转换为不泄露凭据的用户可读信息。"""
        if isinstance(exc, SessionNotConnectedError):
            return str(exc)
        if isinstance(exc, bridge.BridgeError):
            return str(exc)
        if isinstance(exc, (api.SysuCourseSelectionError, api.ResponseFormatError)):
            text = str(exc)
            lower = text.lower()
            if any(marker in lower for marker in
                   ("401", "登录", "session", "unauthorized", "失效", "过期")):
                return text + "\n\n提示：会话可能已过期，请到「连接」页重新提取或读取会话。"
            return text
        if isinstance(exc, TimeoutError):
            return "网络请求超时，请稍后重试。"
        if isinstance(exc, OSError):
            return f"网络/系统错误：{exc}"
        return f"未知错误：{exc!r}"


__all__ = ["SessionOps", "SessionOpsError", "SessionNotConnectedError"]
