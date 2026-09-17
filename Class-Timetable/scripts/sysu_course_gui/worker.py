"""后台任务线程：串行执行所有网络/会话操作，绝不阻塞 GUI。"""

from __future__ import annotations

import queue
import threading
from typing import Any, Callable, Optional

from PySide6.QtCore import QThread, Signal

from .session_ops import SessionOps

_SENTINEL = object()


class TaskWorker(QThread):
    """串行任务队列（网络请求互相顺序依赖，且 requests.Session 非线程安全）。"""

    succeeded = Signal(int, object)   # (task_id, result)
    failed = Signal(int, str)         # (task_id, normalized message)
    progress = Signal(str)            # 进度/提示文本

    def __init__(self, ops: SessionOps, parent: Optional[Any] = None) -> None:
        super().__init__(parent)
        self._ops = ops
        self._queue: "queue.Queue[Any]" = queue.Queue()
        self._counter = 0
        self._lock = threading.Lock()
        self._cancel = threading.Event()

    # ------------------------------------------------------------- 提交任务

    def submit(self, fn: Callable[..., Any], **kwargs: Any) -> int:
        with self._lock:
            self._counter += 1
            task_id = self._counter
        self._queue.put((task_id, fn, kwargs))
        return task_id

    def request_cancel(self) -> None:
        """请求取消当前长任务（如等待登录的 Chrome 提取）。"""
        self._cancel.set()

    def should_stop(self) -> bool:
        return self._cancel.is_set()

    # ------------------------------------------------------------- 线程主体

    def run(self) -> None:  # noqa: D102
        while True:
            item = self._queue.get()
            if item is _SENTINEL:
                break
            task_id, fn, kwargs = item
            self._cancel.clear()
            try:
                result = fn(**kwargs)
            except Exception as exc:  # noqa: BLE001 —— 界面层统一显示
                self.failed.emit(task_id, self._ops.normalize_error(exc))
            else:
                self.succeeded.emit(task_id, result)

    def stop(self, wait_ms: int = 5000) -> None:
        if self.isRunning():
            self._queue.put(_SENTINEL)
            self.wait(wait_ms)
