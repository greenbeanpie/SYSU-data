"""对话框封装（确认/提示/错误/选课二次确认）。"""

from __future__ import annotations

from typing import Any, Optional

from PySide6.QtWidgets import QMessageBox

from .formatting import format_choose_confirm


def confirm(parent: Optional[Any], text: str, title: str = "确认") -> bool:
    box = QMessageBox(QMessageBox.Icon.Question, title, text, parent=parent)
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    box.setDefaultButton(QMessageBox.StandardButton.No)
    box.button(QMessageBox.StandardButton.Yes).setText("是")
    box.button(QMessageBox.StandardButton.No).setText("否")
    return box.exec() == QMessageBox.StandardButton.Yes


def info(parent: Optional[Any], text: str, title: str = "提示") -> None:
    box = QMessageBox(QMessageBox.Icon.Information, title, text, parent=parent)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.button(QMessageBox.StandardButton.Ok).setText("确定")
    box.exec()


def error(parent: Optional[Any], text: str, title: str = "错误") -> None:
    box = QMessageBox(QMessageBox.Icon.Warning, title, text, parent=parent)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.button(QMessageBox.StandardButton.Ok).setText("确定")
    box.exec()


def confirm_choose(parent: Optional[Any], data: dict[str, Any]) -> bool:
    """选课预检返回对象：展示二次确认内容，用户确认才继续。"""
    return confirm(parent, format_choose_confirm(data), title="选课二次确认")
