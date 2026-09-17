"""Qt 应用入口。"""

from __future__ import annotations

import sys
from typing import Optional

from PySide6.QtWidgets import QApplication

from .main_window import MainWindow


def main(argv: Optional[list[str]] = None) -> int:
    app = QApplication(sys.argv if argv is None else list(argv))
    app.setApplicationName("sysu-course-gui")
    window = MainWindow()
    window.show()
    return app.exec()


__all__ = ["main"]
