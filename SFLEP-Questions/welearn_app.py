#!/usr/bin/env python3
"""welearn.sflep.com 桌面客户端（PyQt6）。

功能对应 welearn_api.md 的四类接口：
 1. 获取书本          GET  /ajax/authCourse.aspx?action=grecentc
  2. 书本中章节课程    GET  /student/course_info.aspx?cid=（目录手风琴）+ /ajax/StudyStat.aspx?action=courseunits
  3. 题目/教学内容     GET  /student/StudyCourse.aspx?...&sco= → iframe 课件 → centercourseware data/<unit>/<section>.html
  4. 提交题目          POST /Ajax/SCO.aspx?uid=  action=setscoinfo（SCORM cmi interactions）

认证：不实现登录流程，由用户回传 auth 信息（浏览器 Cookie 串）。
  DevTools → Network → 任意 welearn 请求 → Request Headers → cookie，整行粘贴即可。
  也可编辑本目录 .welearn_auth.json {"cookie": "..."}。

运行：python3 welearn_app.py
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup
from PyQt6.QtCore import Qt, QThread, pyqtSignal as Signal
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QSlider, QSpinBox,
    QTextEdit,
    QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget,
)

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from welearn_client import (  # noqa: E402
    WELearn, WeLearnClient, grade, build_payload, SCORM_TYPE, auto_answer,
    flatten_questions,
)

AUTH_FILE = os.path.join(_HERE, ".welearn_auth.json")

# ---------------------------------------------------------------- GUI 组件


class Call(QThread):
    ok = Signal(object)
    bad = Signal(str)

    def __init__(self, fn, *a, **kw):
        super().__init__()
        self.fn, self.a, self.kw = fn, a, kw

    def run(self):
        try:
            self.ok.emit(self.fn(*self.a, **self.kw))
        except Exception as e:  # noqa: BLE001
            self.bad.emit(f"{type(e).__name__}: {e}")


class AuthDialog(QDialog):
    def __init__(self, initial: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("回传 Auth 信息（Cookie）")
        self.resize(760, 320)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            "将浏览器中 welearn.sflep.com 的 Cookie 整行粘贴到下方：\n"
            "DevTools → Network → 任意 welearn 请求 → Request Headers → cookie 的值。\n"
            "（至少包含 .AspNet.Cookies 与 ASP.NET_SessionId）"))
        self.edit = QPlainTextEdit()
        self.edit.setPlainText(initial)
        lay.addWidget(self.edit)
        row = QHBoxLayout()
        b1 = QPushButton("从文件加载…")
        b1.clicked.connect(self._from_file)
        b2 = QPushButton("确定")
        b2.clicked.connect(self.accept)
        b3 = QPushButton("取消")
        b3.clicked.connect(self.reject)
        row.addWidget(b1)
        row.addStretch(1)
        row.addWidget(b2)
        row.addWidget(b3)
        lay.addLayout(row)

    def _from_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "选择 cookie 文件")
        if p:
            self.edit.setPlainText(open(p, encoding="utf-8").read().strip())

    def cookie(self) -> str:
        return self.edit.toPlainText().strip()


def _opt_list(item):
    o = item.get("options")
    if isinstance(o, dict):
        return [f"{k}. {v}" for k, v in o.items()]
    if isinstance(o, list):
        return [str(x) for x in o]
    return []


class QuestionBlock(QGroupBox):
    """一道题的输入控件 + 取值/判分。"""

    def __init__(self, item: dict):
        t = item.get("type") or "unknown"
        super().__init__(f"{item.get('number', '?')}. [{t}]")
        self.item = item
        self.kind = t
        lay = QVBoxLayout(self)
        qtext = re.sub(r"\s+", " ", str(item.get("question", ""))).strip()
        lay.addWidget(QLabel(qtext))
        self.widgets: list = []
        self.blanks: list = []
        if t == "example":
            lay.addWidget(QLabel("（示例，不计入答案）"))
            self.mode = "none"
            return
        opts = _opt_list(item)
        if t == "fill_blank":
            self.mode = "fill"
            n = max(1, len(item.get("answers") or []))
            for i in range(n):
                row = QHBoxLayout()
                row.addWidget(QLabel(f"空{i + 1}:"))
                le = QLineEdit()
                lay.addLayout(row)
                row.addWidget(le)
                self.widgets.append(le)
            if opts:
                lay.addWidget(QLabel("可选词：" + "、".join(opts)))
        elif t == "free_response":
            self.mode = "fill"
            te = QTextEdit()
            te.setFixedHeight(48)
            lay.addWidget(te)
            self.widgets.append(te)
            if opts:
                lay.addWidget(QLabel("参考答案：" + "、".join(opts)))
        elif t in ("multi_select",):
            self.mode = "multi"
            for o in opts:
                cb = QCheckBox(o)
                lay.addWidget(cb)
                self.widgets.append(cb)
        elif t in ("true_false", "true_false_not_mentioned"):
            self.mode = "tf"
            labels = [("True", "T"), ("False", "F")] + ([("Not mentioned", "N")] if t.endswith("not_mentioned") else [])
            for lab, code in labels:
                rb = QRadioButton(lab)
                rb.setProperty("code", code)
                lay.addWidget(rb)
                self.widgets.append(rb)
        elif opts:
            self.mode = "single"
            for o in opts:
                rb = QRadioButton(o)
                lay.addWidget(rb)
                self.widgets.append(rb)
        else:
            self.mode = "line"
            le = QLineEdit()
            lay.addWidget(le)
            self.widgets.append(le)

    def collect(self):
        m = self.mode
        if m == "fill":
            return [(w.toPlainText() if hasattr(w, "toPlainText") else w.text()).strip()
                    for w in self.widgets]
        if m == "multi":
            return [w.text() for w in self.widgets if w.isChecked()]
        if m == "tf":
            for w in self.widgets:
                if w.isChecked():
                    return w.property("code")
            return ""
        if m == "single":
            for w in self.widgets:
                if w.isChecked():
                    return w.text()
            return ""
        if m == "line":
            return self.widgets[0].text().strip()
        return None


DISCLAIMER = ("【免责警告】\n"
              "1. 写入：本功能会代你向服务器提交（action=setscoinfo，及可选的 savescoinfo160928），"
              "得分、完成度、学习时长将写入你的账号；\n"
              "2. 判分：由客户端按课件自带答案键本地判分，可能与平台服务端/人工判分不一致；\n"
              "3. 刷课检测：站点会监测学习行为（时长异常可能锁定数分钟），高频自动提交存在被锁定/作废风险；\n"
              "4. 失效：cookie 过期、站点改版、网络波动等可能导致失败，结果以服务器响应为准；\n"
              "5. 作者对使用本功能造成的账号状态变化不承担责任，请自行控制频率。")


def run_grind(client, targets, mode="auto", delay=0.0, do_exit=True, dry=False,
              answers_override=None, include_locked=False, skip_speaking=True,
              fill_time=False, skip_done=True, include_done=False, on_progress=None):
    """刷课主循环：逐任务 取题→判分→(可选)提交→(可选)刷时长。返回逐任务结果列表。

    跳过顺序：无 sco → 锁定(未 include_locked，默认跳过) → 已完成(未 include_done) → 口语交互(未关 skip_speaking)。
    完成判定 = 用时/分数标记 且 非锁定（与平台口径 253=278-25 一致）。
    - skip_done=True（默认）：已完成（目录带"用时 M:SS"/"NN 分"）的任务跳过。
    - fill_time=True：未被跳过且非 dry 时按推算秒数刷学习时长。
    """
    rows = []
    for i, t in enumerate(targets):
        rec = {"unit": t.get("unit", ""), "name": t.get("name", ""), "sco": t.get("sco"),
               "score": "", "ret": "", "note": "", "time": ""}
        try:
            if not t.get("sco"):
                rec["note"] = "无 sco（需网页端）"
            elif t.get("locked") and not include_locked:
                rec["note"] = "锁定（练习未开放）"
            elif t.get("done") and not include_done:
                rec["note"] = "已完成（跳过）"
            else:
                if ("userid" not in client.vars or not client.vars.get("classid")
                        or client.vars.get("courseid") != str(t["cid"])):
                    client.course_info(t["cid"])
                try:
                    data_url, _route, raw_html, parsed = client.fetch_sco(
                        t["cid"], int(client.vars["classid"]), t["sco"])
                except RuntimeError as e:
                    if "scoAddr" in str(e):
                        rec["note"] = "非 SCO 课件（跳过）"
                    else:
                        raise
                else:
                    qs = flatten_questions(parsed)
                    sp, reason = client.is_speaking(raw_html, parsed)
                    if sp and skip_speaking:
                        rec["note"] = f"朗读/口语交互（跳过：{reason}）"
                    else:
                        tq = [q for q in qs if q.get("type") != "example"
                              and not (skip_speaking and client.is_speaking_question(q))]
                        vals = answers_override if (mode == "screen" and answers_override) \
                            else [auto_answer(q) for q in tq]
                        graded = []
                        for q, v in zip(tq, vals):
                            ok, resp = grade(q, v)
                            graded.append({"type": q.get("type"), "response": resp, "ok": ok})
                        total = len(graded)
                        correct = sum(1 for g in graded if g["ok"])
                        rec["score"] = f"{correct}/{total}"
                        if total == 0:
                            rec["note"] = "无可判分题"
                        if dry:
                            rec["note"] = (rec["note"] + " dry-run（未提交）").strip()
                        else:
                            inter = [{"type": SCORM_TYPE.get(g["type"], "fill_in"),
                                      "learner_response": g["response"], "ok": g["ok"]} for g in graded]
                            payload = build_payload(t["sco"], inter, total, correct, 60)
                            client.start_sco(t["cid"], int(client.vars["classid"]),
                                             int(client.vars["userid"]), t["sco"])
                            r = client.submit(t["cid"], int(client.vars["classid"]),
                                              int(client.vars["userid"]), t["sco"], payload)
                            rec["ret"] = f"setscoinfo:{r.get('ret')}"
                            if do_exit:
                                crate = str(round(correct / total * 100)) if total else "0"
                                r2 = client.submit_exit(t["cid"], int(client.vars["userid"]), t["sco"],
                                                        "1", crate, "passed", "completed", "0")
                                rec["ret"] += f" exit:{r2.get('ret')}"
                        if fill_time and not dry:
                            secs = client.estimate_seconds(raw_html, t.get("name", ""))
                            rt = client.update_time(t["cid"], int(client.vars["userid"]),
                                                    t["sco"], secs)
                            rec["time"] = f"{secs}s (ret:{rt.get('ret')})"
        except Exception as e:  # noqa: BLE001
            rec["note"] = f"{type(e).__name__}: {e}"
        rows.append(rec)
        if on_progress:
            on_progress(i + 1, len(targets), rec)
        if delay:
            time.sleep(delay)
    return rows


class GrindWorker(QThread):
    progress = Signal(int, int, dict)
    done = Signal(object)

    def __init__(self, client, scope, cid, cur, mode, delay, do_exit, dry, override,
                 include_locked=False, skip_speaking=True, fill_time=False,
                 include_done=False):
        super().__init__()
        self.client, self.scope, self.cid, self.cur = client, scope, cid, cur
        self.mode, self.delay, self.do_exit, self.dry, self.override = \
            mode, delay, do_exit, dry, override
        self.include_locked = include_locked
        self.skip_speaking = skip_speaking
        self.fill_time = fill_time
        self.include_done = include_done

    def _targets(self):
        c = self.client
        if self.scope == "current":
            return [dict(self.cur)] if self.cur else []
        if self.scope == "book":
            _, units = c.course_info(self.cid)
            return [dict(t, unit=u["name"], cid=self.cid) for u in units for t in u["tasks"]]
        out = []
        for b in c.books():
            _, units = c.course_info(b["cid"])
            out += [dict(t, unit=u["name"], cid=b["cid"]) for u in units for t in u["tasks"]]
        return out

    def run(self):
        rows = run_grind(self.client, self._targets(), self.mode, self.delay,
                         self.do_exit, self.dry, self.override,
                         include_locked=self.include_locked,
                         skip_speaking=self.skip_speaking,
                         fill_time=self.fill_time,
                         include_done=self.include_done,
                         on_progress=lambda i, n, r: self.progress.emit(i, n, r))
        self.done.emit(rows)


class GrindDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("刷课题目（自动作答＋提交）")
        self.setModal(True)
        lay = QVBoxLayout(self)
        warn = QLabel(DISCLAIMER)
        warn.setWordWrap(True)
        warn.setStyleSheet("color:#b00020; font-weight:bold;")
        lay.addWidget(warn)
        form = QFormLayout()
        # 单选组而非 combo/spinbox：AT-SPI 的 Toggle 在 radio/checkbox 上可靠生效
        self.delay_vals = (0, 2, 5, 10)
        self.rb_scope = []
        g = QVBoxLayout()
        for i, t in enumerate(["当前选中的任务", "当前书本全部任务", "全部书本所有任务"]):
            rb = QRadioButton(t)
            rb.setChecked(i == 0)
            self.rb_scope.append(rb)
            g.addWidget(rb)
        sc = QWidget()
        sc.setLayout(g)
        self.rb_mode = []
        g2 = QVBoxLayout()
        for i, t in enumerate(["课件答案键（自动）", "保留当前屏上作答（仅当前任务）"]):
            rb = QRadioButton(t)
            rb.setChecked(i == 0)
            self.rb_mode.append(rb)
            g2.addWidget(rb)
        md = QWidget()
        md.setLayout(g2)
        self.rb_delay = []
        g3 = QHBoxLayout()
        for i, v in enumerate(self.delay_vals):
            rb = QRadioButton(f"{v}s")
            rb.setChecked(v == 2)
            self.rb_delay.append(rb)
            g3.addWidget(rb)
        dl = QWidget()
        dl.setLayout(g3)
        self.do_exit = QCheckBox("每任务后记录完成度（savescoinfo160928）")
        self.do_exit.setChecked(True)
        self.dry = QCheckBox("干跑预览（只判分不提交）")
        self.inc_locked = QCheckBox("包含锁定章节（test_ban，默认跳过）")
        self.skip_sp = QCheckBox("跳过朗读/口语交互题（默认开）")
        self.skip_sp.setChecked(True)
        self.fill_time = QCheckBox("顺带刷学习时长（按内容推算秒数＋随机）")
        self.inc_done = QCheckBox("包含已完成任务（默认跳过）")
        form.addRow("范围:", sc)
        form.addRow("答案来源:", md)
        form.addRow("每任务间隔:", dl)
        form.addRow("", self.do_exit)
        form.addRow("", self.dry)
        form.addRow("", self.inc_locked)
        form.addRow("", self.skip_sp)
        form.addRow("", self.fill_time)
        form.addRow("", self.inc_done)
        lay.addLayout(form)
        row = QHBoxLayout()
        b1 = QPushButton("开始")
        b1.clicked.connect(self.accept)
        b2 = QPushButton("取消")
        b2.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(b1)
        row.addWidget(b2)
        lay.addLayout(row)

    def params(self):
        return (["current", "book", "all"][next(i for i, r in enumerate(self.rb_scope)
                                                if r.isChecked())],
                ["auto", "screen"][next(i for i, r in enumerate(self.rb_mode)
                                        if r.isChecked())],
                next(v for v, r in zip(self.delay_vals, self.rb_delay) if r.isChecked()),
                self.do_exit.isChecked(), self.dry.isChecked(),
                self.inc_locked.isChecked(), self.skip_sp.isChecked(),
                self.fill_time.isChecked(), self.inc_done.isChecked())


class ResultsDialog(QDialog):
    def __init__(self, rows, parent=None):
        super().__init__(parent)
        self.setWindowTitle("刷课结果")
        lay = QVBoxLayout(self)
        tbl = QTableWidget(len(rows), 5)
        tbl.setHorizontalHeaderLabels(["单元", "任务", "本地判分", "服务器响应/备注", "刷时长"])
        for i, r in enumerate(rows):
            tbl.setItem(i, 0, QTableWidgetItem(r.get("unit", "")))
            tbl.setItem(i, 1, QTableWidgetItem(r.get("name", "")))
            tbl.setItem(i, 2, QTableWidgetItem(r.get("score") or "-"))
            note = (r.get("ret") or "") + (("  " + r["note"]) if r.get("note") else "")
            tbl.setItem(i, 3, QTableWidgetItem(note))
            tbl.setItem(i, 4, QTableWidgetItem(r.get("time") or "-"))
        tbl.resizeColumnsToContents()
        lay.addWidget(tbl)
        b = QPushButton("关闭")
        b.clicked.connect(self.accept)
        lay.addWidget(b)


try:
    from PyQt6.QtCore import QUrl, Qt as QtCoreQt
    from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PyQt6.QtMultimediaWidgets import QVideoWidget
    HAVE_QTMM = True
except Exception:  # pragma: no cover
    HAVE_QTMM = False


class MediaPanel(QWidget):
    """客户端内听/看课件媒体：QtMultimedia 内嵌播放；缺模块时回退 ffplay 子进程。"""

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.items = items or []
        self.proc = None
        self._paused = False
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"媒体播放（{len(self.items)} 项，{'内嵌' if HAVE_QTMM else 'ffplay'}）:"))
        self.sel = QComboBox()
        for it in self.items:
            self.sel.addItem(f"[{it['kind']}] {it['url'].rsplit('/', 1)[-1]}", it["url"])
        lay.addWidget(self.sel)
        row = QHBoxLayout()
        self.b_play = QPushButton("播放")
        self.b_pause = QPushButton("暂停/恢复")
        self.b_stop = QPushButton("停止")
        for b in (self.b_play, self.b_pause, self.b_stop):
            row.addWidget(b)
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(70)
        row.addWidget(QLabel("音量"))
        row.addWidget(self.vol, 1)
        lay.addLayout(row)
        self.vbox = QWidget()
        self.vlay = QVBoxLayout(self.vbox)
        self.vw = None
        lay.addWidget(self.vbox)
        self.vbox.hide()
        self.status = QLabel("")
        lay.addWidget(self.status)
        if HAVE_QTMM:
            self.mp = QMediaPlayer()
            self.ao = QAudioOutput()
            self.mp.setAudioOutput(self.ao)
            self.ao.setVolume(0.7)
            self.vol.valueChanged.connect(lambda v: self.ao.setVolume(v / 100))
            self.mp.mediaStatusChanged.connect(
                lambda s: self.status.setText(
                    {1: "加载中", 2: "缓冲", 3: "已缓冲", 4: "可播放", 5: "结束", 6: "无效媒体"}.get(
                        int(s), str(s))))
        self.b_play.clicked.connect(self.play)
        self.b_pause.clicked.connect(self.pause)
        self.b_stop.clicked.connect(self.stop)

    def _cur(self):
        return self.items[self.sel.currentIndex()]

    def play(self):
        it = self._cur()
        url = it["url"]
        if HAVE_QTMM:
            self.mp.setSource(QUrl(url))
            if it["kind"] == "video":
                self.vbox.show()
                if self.vw is None:
                    self.vw = QVideoWidget(self.vbox)
                    self.vlay.addWidget(self.vw)
                self.mp.setVideoOutput(self.vw)
            else:
                self.vbox.hide()
                if self.vw is not None:
                    self.mp.setVideoOutput(None)
            self._paused = False
            self.mp.play()
        else:
            import subprocess
            cmd = (["ffplay", "-autoexit", "-loglevel", "error", url] if it["kind"] == "video"
                   else ["ffplay", "-nodisp", "-autoexit", "-loglevel", "error", url])
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
            self._paused = False
            self.status.setText(f"ffplay 播放中 pid={self.proc.pid}")

    def pause(self):
        if HAVE_QTMM:
            if self.mp.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self.mp.pause()
                self._paused = True
                self.status.setText("已暂停")
            elif self._paused:
                self.mp.play()
                self._paused = False
                self.status.setText("已恢复")
        elif self.proc:
            import signal
            sig = signal.SIGCONT if self._paused else signal.SIGSTOP
            self.proc.send_signal(sig)
            self._paused = not self._paused
            self.status.setText("已暂停" if self._paused else "已恢复")

    def stop(self):
        if HAVE_QTMM:
            self.mp.stop()
            self._paused = False
            self.status.setText("已停止")
        elif self.proc:
            self.proc.terminate()
            self.proc = None
            self.status.setText("已停止")


class MainWindow(QMainWindow):
    def __init__(self, cookie: str, base: str | None = None):
        super().__init__()
        self.client = WeLearnClient(cookie, base) if base else WeLearnClient(cookie)
        self.last_units: list = []
        self.last_books: list = []
        self.blocks: list[QuestionBlock] = []
        self.cur: dict = {}
        self.t0 = 0
        self.setWindowTitle("welearn.sflep.com 客户端")
        self.resize(1200, 800)
        self.tree = _Tree()
        self.tree.setMinimumWidth(320)
        self.cur_book = None
        # 右容器
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.page = QWidget()
        self.page_lay = QVBoxLayout(self.page)
        self.page_lay.setContentsMargins(10, 10, 10, 10)
        self.page_lay.addStretch(1)
        self.placeholder = QLabel(
            "从左侧树选择 书本 → 单元 → 任务 加载题目\n\n"
            "· 树前缀：✔ 已完成（刷课默认跳过） 🔒 锁定（默认跳过）\n"
            "· 朗读/口语交互类任务无判分题，刷课默认跳过")
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setStyleSheet("color:#909090; font-size:14px;")
        self.page_lay.addWidget(self.placeholder)
        self.page_lay.addStretch(1)
        self.scroll.setWidget(self.page)
        # 底栏
        self.jump = QComboBox()
        self.jump.setMaximumWidth(200)
        self.jump.setToolTip("跳转到任务（无障碍/键盘可操作，行号不漂移）")
        self.jump_metas: list = []
        self.jump.currentIndexChanged.connect(self._jump_changed)
        self.btn_submit = QPushButton("提交 (setscoinfo)")
        self.btn_exit = QPushButton("记录完成度 (savescoinfo160928)")
        self.status = QLabel("")
        bar = QHBoxLayout()
        self.btn_grind = QPushButton("自动刷课…")
        bar.addWidget(self.jump, 1)
        bar.addWidget(self.btn_submit)
        bar.addWidget(self.btn_exit)
        bar.addWidget(self.btn_grind)
        bar.addWidget(self.status, 1)
        root = QWidget()
        rl = QHBoxLayout(root)
        rl.addWidget(self.tree, 1)
        right = QVBoxLayout()
        right.addWidget(self.scroll, 1)
        right.addLayout(bar)
        rl.addLayout(right, 3)
        self.setCentralWidget(root)
        # 菜单
        mb = self.menuBar()
        fm = mb.addMenu("文件(&F)")
        fm.addAction("重新输入 Auth…", self.reauth)
        fm.addAction("退出", self.close)
        self.btn_submit.clicked.connect(self.do_submit)
        self.btn_exit.clicked.connect(self.do_exit)
        self.btn_grind.clicked.connect(self.open_grind)
        self.tree.book_activated.connect(self.load_units)
        self.tree.task_activated.connect(self.load_task)
        self._worker = None
        self.refresh_books()

    # -- auth --
    def reauth(self):
        d = AuthDialog(self.client.s.headers.get("Cookie", ""), self)
        if d.exec():
            self.client.s.headers["Cookie"] = d.cookie()
            json.dump({"cookie": d.cookie()}, open(AUTH_FILE, "w", encoding="utf-8"))
            self.refresh_books()

    def run_async(self, fn, on_ok, on_bad=None, *a, **kw):
        w = Call(fn, *a, **kw)
        w.ok.connect(on_ok)

        def fail(msg):
            if msg.startswith("Cookie 已过期"):
                self.status.setText(msg)
                d = AuthDialog(self.client.s.headers.get("Cookie", ""), self)
                if d.exec():
                    self.client.s.headers["Cookie"] = d.cookie()
                    json.dump({"cookie": d.cookie()}, open(AUTH_FILE, "w", encoding="utf-8"))
                    self.refresh_books()
                return
            self.status.setText("错误: " + msg)
            if callable(on_bad):
                on_bad(msg)

        w.bad.connect(fail)
        self._worker = w
        self.status.setText("加载中…")
        w.start()

    # -- 书本 / 单元 --
    def refresh_books(self):
        self.tree.clear()
        self.run_async(self.client.books, self._books)

    def _books(self, books):
        self.last_books = books
        for b in books:
            node = self.tree.add_book(f"{b['name']}  (cid={b['cid']}, {b.get('progress', 0)}%)", b["cid"])
        self.status.setText(f"书本 {len(books)} 本")

    def load_units(self, cid):
        if getattr(self, "_busy_book", None) == cid:
            return
        node = self.tree.node(cid)
        if self.cur_book == cid and node and node.childCount():
            return
        self._busy_book = cid
        self.cur_book = cid
        if node:
            node.takeChildren()

        def bad(_msg):
            self._busy_book = None

        def ok(res):
            self._busy_book = None
            vars_, units = res
            self.last_units = units
            for u in units:
                tnode = self.tree.add_unit(node, f"{u['name']}  ({u['done']}/{u['total']})", u)
                for t in u["tasks"]:
                    pre = ("🔒 " if t.get("locked") else "") + ("✔ " if t.get("done") else "")
                    self.tree.add_task(tnode, pre + t["name"]
                                       + ("" if t["sco"] else "  [需网页端]"), t)
            # 自动展开：无障碍树（AT-SPI）只暴露展开节点，折叠时不可操作
            node.setExpanded(True)
            for i in range(node.childCount()):
                node.child(i).setExpanded(True)
            self.jump.blockSignals(True)
            self.jump.clear()
            self.jump.addItem("跳转任务…", None)
            self.jump_metas = [None]
            for u in units:
                for t in u["tasks"]:
                    pre = ("🔒 " if t.get("locked") else "") + ("✔ " if t["done"] else "")
                    self.jump.addItem(f"{u['name'][:14]} · {pre}{t['name']}"
                                      + ("" if t["sco"] else "  [需网页端]"), t)
                    self.jump_metas.append(t)
            self.jump.blockSignals(False)
            self.status.setText(f"cid={cid} uid={vars_.get('userid')} 单元 {len(units)}")

        self.run_async(self.client.course_info, ok, bad, cid)

    # -- 题目 --
    def _jump_changed(self, idx):
        if 0 <= idx < len(self.jump_metas):
            meta = self.jump_metas[idx]
            if meta:
                self.load_task(meta)

    def load_task(self, task):
        cid = self.cur_book or int(self.client.vars.get("courseid") or 0)
        classid = int(self.client.vars.get("classid") or 0)   # 211 等课 classid=0 合法
        uid = int(self.client.vars.get("userid") or 0)
        if not (cid and uid and task.get("sco")):
            self.status.setText("缺少 cid/uid/sco，请先点书本展开单元")
            return
        if getattr(self, "_busy_task", None) == task["sco"]:
            return
        self._busy_task = task["sco"]
        self.cur = {"cid": cid, "classid": classid, "uid": uid, "sco": task["sco"], "name": task["name"]}

        def bad(_msg):
            self._busy_task = None

        def ok(res):
            self._busy_task = None
            data_url, route, raw_html, parsed = res
            self.render_questions(parsed)
            sp, reason = WeLearnClient.is_speaking(raw_html, parsed)
            self.t0 = int(time.time())
            head = ("🔒 锁定（练习未开放）· " if task.get("locked") else "") \
                + (f"⚠ 朗读/口语交互（{reason}；刷课默认跳过）· " if sp else "")
            self.status.setText(head + f"{task['name']} · {data_url}")
            if sp:
                lbl = QLabel(f"⚠ 本任务为朗读/口语交互类（{reason}），无可判分题；刷课默认跳过。")
                lbl.setWordWrap(True)
                lbl.setStyleSheet(
                    "background:#fff3cd; border:1px solid #e0c060; border-radius:6px;"
                    " padding:8px; color:#7a5c00;")
                self.page_lay.insertWidget(0, lbl)
            if not self.blocks and not sp:
                info = QLabel("该任务页为材料/阅读页（无判分题），刷课跳过。")
                info.setAlignment(Qt.AlignmentFlag.AlignCenter)
                info.setStyleSheet("color:#909090;")
                self.page_lay.addWidget(info)
            media = WeLearnClient.extract_media(raw_html, data_url)
            if media:
                self.page_lay.insertWidget(0, MediaPanel(media))

        self.run_async(self.client.fetch_sco, ok, bad, cid, classid, task["sco"])

    def render_questions(self, data):
        while self.page_lay.count():
            it = self.page_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.blocks = []
        for sec in data.get("sections", []):
            gb = QGroupBox(sec.get("name", "") or "题目")
            lay = QVBoxLayout(gb)
            if sec.get("direction"):
                lay.addWidget(QLabel(str(sec["direction"])))
            for item in sec.get("questions", []):
                qb = QuestionBlock(item)
                lay.addWidget(qb)
                self.blocks.append(qb)
            self.page_lay.addWidget(gb)
        self.status.setText(f"题目 {len(self.blocks)} 道")

    # -- 提交 --
    def _collect_interactions(self):
        out = []
        for qb in self.blocks:
            if qb.mode == "none":
                continue
            val = qb.collect()
            ok, resp = grade(qb.item, val)
            out.append({"type": SCORM_TYPE.get(qb.kind, "fill_in"), "learner_response": resp, "ok": ok})
        return out

    def do_submit(self):
        if not self.blocks or not self.cur:
            self.status.setText("先选择一个任务")
            return
        inter = self._collect_interactions()
        total, correct = len(inter), sum(1 for i in inter if i["ok"])
        payload = build_payload(self.cur["sco"], inter, total, correct,
                                int(time.time()) - self.t0)
        self.status.setText(f"本地判分 {correct}/{total}，提交中…")

        def ok(d):
            self.status.setText(f"提交响应: {json.dumps(d, ensure_ascii=False)}")

        def do():
            self.client.start_sco(self.cur["cid"], self.cur["classid"],
                                  self.cur["uid"], self.cur["sco"])
            return self.client.submit(self.cur["cid"], self.cur["classid"],
                                      self.cur["uid"], self.cur["sco"], payload)
        self.run_async(do, ok, None)

    def do_exit(self):
        if not self.cur:
            self.status.setText("先选择一个任务")
            return

        def ok(d):
            self.status.setText(f"完成度响应: {json.dumps(d, ensure_ascii=False)}")

        inter = self._collect_interactions()
        total, correct = len(inter), sum(1 for i in inter if i["ok"])
        crate = str(round(correct / total * 100)) if total else "0"
        self.run_async(self.client.submit_exit, ok, None, self.cur["cid"], self.cur["uid"],
                       self.cur["sco"], "1", crate, "passed", "completed", "0")

    # -- 刷课 --
    def open_grind(self):
        d = GrindDialog(self)
        if not d.exec():
            return
        scope, mode, delay, do_exit, dry, inc_locked, skip_sp, fill_t, inc_done = d.params()
        override = None
        if mode == "screen":
            override = [qb.collect() for qb in self.blocks if qb.mode != "none"]
        QMessageBox.warning(self, "免责警告确认", DISCLAIMER)
        w = GrindWorker(self.client, scope, self.cur_book, self.cur, mode,
                        delay, do_exit, dry, override, include_locked=inc_locked,
                        skip_speaking=skip_sp, fill_time=fill_t,
                        include_done=inc_done)
        w.progress.connect(self._grind_progress)
        w.done.connect(self._grind_done)
        self._grind_w = w
        self.status.setText("刷课中…")
        w.start()

    def _grind_progress(self, i, n, rec):
        self.status.setText(
            f"刷课 {i}/{n}: {rec['name']} 判分={rec['score'] or '-'} {rec['note']}")

    def _grind_done(self, rows):
        ResultsDialog(rows, self).exec()
        self.status.setText(f"刷课结束: {len(rows)} 个任务")


class _Tree(QTreeWidget):
    """书本 → 单元 → 任务 的树。"""

    book_activated = Signal(object)
    task_activated = Signal(object)

    def __init__(self):
        super().__init__()
        self.setColumnCount(2)
        self.setHeaderLabels(["书本 / 单元 / 任务", "加载"])
        self._map = {}
        self.itemClicked.connect(self._clicked)
        # 无障碍/AT-SPI 驱动入口：Toggle 展开与选择变更也触发加载
        self.itemExpanded.connect(self._expanded)
        self.itemSelectionChanged.connect(self._selected)
        self.itemChanged.connect(self._item_changed)

    def _expanded(self, item):
        meta = self._map.get(id(item))
        if meta and meta[0] == "book":
            self.book_activated.emit(meta[1])

    def _selected(self):
        items = self.selectedItems()
        if not items:
            return
        if getattr(self, "_mouse_sel", False):
            self._mouse_sel = False
            return          # 鼠标路径：_clicked 已触发
        item = items[0]
        meta = self._map.get(id(item))
        if meta and meta[0] == "book":
            self.book_activated.emit(meta[1])
            return
        # a11y 路径：选择落在漂移行上，按 +2 补偿反推意图
        target = self._intended(item)
        meta = self._map.get(id(target)) if target is not None else None
        if meta and meta[0] == "task":
            self.task_activated.emit(meta[1])

    def clear(self):
        super().clear()
        self._map = {}

    def add_book(self, label, cid):
        it = QTreeWidgetItem([label])
        self._map[id(it)] = ("book", cid)
        self.addTopLevelItem(it)
        return it

    def add_unit(self, parent, label, meta):
        it = QTreeWidgetItem([label])
        self._map[id(it)] = ("unit", meta)
        parent.addChild(it)
        return it

    def add_task(self, parent, label, meta):
        it = QTreeWidgetItem([label, ""])
        self._map[id(it)] = ("task", meta)
        parent.addChild(it)
        # 确定性无障碍入口：列0 复选框（check state 走 a11y Toggle，
        # 不受 Qt 单元格行号漂移影响）；勾选即加载该任务
        it.setCheckState(1, Qt.CheckState.Unchecked)
        return it

    def _item_changed(self, item, column):
        if column != 1:
            return
        if item.checkState(0) != Qt.CheckState.Checked:
            return
        meta = self._map.get(id(item))
        if meta and meta[0] == "task":
            self.task_activated.emit(meta[1])

    def node(self, cid):
        for i in range(self.topLevelItemCount()):
            it = self.topLevelItem(i)
            meta = self._map.get(id(it))
            if meta and meta[0] == "book" and meta[1] == cid:
                return it
        return None

    def _clicked(self, item, _col):
        self._mouse_sel = True
        meta = self._map.get(id(item))
        if not meta:
            return
        if meta[0] == "book":
            self.book_activated.emit(meta[1])
        elif meta[0] == "task":
            self.task_activated.emit(meta[1])

    def _named_flat(self):
        out = []
        def rec(it):
            if self._map.get(id(it)):
                out.append(it)
            for i in range(it.childCount()):
                rec(it.child(i))
        for i in range(self.topLevelItemCount()):
            rec(self.topLevelItem(i))
        return out

    def _intended(self, item):
        """a11y Toggle 的落点比意图行靠前（实测 DFS 位置 −2）：补偿 +2。"""
        meta = self._map.get(id(item))
        if meta and meta[0] != "task":
            return item          # 书/单元意图即加载书本
        flat = self._named_flat()
        try:
            idx = flat.index(item)
        except ValueError:
            return None
        return flat[idx + 2] if idx + 2 < len(flat) else None


def main():
    app = QApplication(sys.argv)
    cookie = ""
    if os.path.exists(AUTH_FILE):
        try:
            cookie = json.load(open(AUTH_FILE, encoding="utf-8")).get("cookie", "")
        except Exception:
            cookie = ""
    if not cookie:
        d = AuthDialog()
        if not d.exec():
            return 1
        cookie = d.cookie()
    json.dump({"cookie": cookie}, open(AUTH_FILE, "w", encoding="utf-8"))
    w = MainWindow(cookie, os.environ.get("WELEARN_BASE") or None)
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())