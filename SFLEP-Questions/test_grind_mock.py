#!/usr/bin/env python3
"""刷课功能 mock 测试：**不使用真实账号**。

起本地 mock welearn 服务器（mock_welearn_server），GUI 后端链路指向它跑完：
books → course_info → scoAddr → 课件解析 → 判分 → setscoinfo / savescoinfo160928，
并断言 mock 服务器收到的提交报文。另测 dry-run 不产生提交。
运行：python3 test_grind_mock.py
"""
from __future__ import annotations

import json
import os
import sys
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mock_welearn_server as M

M.PORT = 8899
open(M.SUBMIT_LOG, "w").close()
srv = M.serve()
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{M.PORT}"

from PyQt6.QtWidgets import QApplication  # noqa: E402
from welearn_app import MainWindow, run_grind  # noqa: E402
from welearn_client import WeLearnClient  # noqa: E402

app = QApplication([])
w = MainWindow("mock-cookie", base=BASE)

books = w.client.books()
print("1) books        :", [(b["cid"], b["name"]) for b in books])
assert [b["cid"] for b in books] == [999]

vars_, units = w.client.course_info(999)
print("2) vars/units   :", vars_, [u["name"] for u in units])
targets = [dict(t, unit=u["name"], cid=999) for u in units for t in u["tasks"]]
print("3) targets      :", [(t["name"], t["sco"]) for t in targets])

rows = run_grind(w.client, targets, mode="auto", delay=0, do_exit=True, dry=False)
for r in rows:
    print("4) grind row    :", r)
assert len(rows) == 7
graded = [r for r in rows if r["score"]]
assert len(graded) == 2
assert {r["sco"]: r["score"] for r in graded} == {"ITEM-babe-02": "10/10",
                                                  "ITEM-f00d-01": "3/3"}
assert all("setscoinfo:0" in r["ret"] and "exit:0" in r["ret"] for r in graded)
done_row = [r for r in rows if r["note"].startswith("已完成")]
assert len(done_row) == 1 and done_row[0]["sco"] == "ITEM-cafe-01"
locked_row = [r for r in rows if r["note"].startswith("锁定")]
assert len(locked_row) == 1 and locked_row[0]["sco"] == "ITEM-dead-01"
speak_row = [r for r in rows if r["note"].startswith("朗读/口语交互")]
assert len(speak_row) == 1 and speak_row[0]["sco"] == "ITEM-feed-01"
nosco_row = [r for r in rows if not r["sco"]][0]
assert nosco_row["note"].startswith("无 sco")

log = [json.loads(l) for l in open(M.SUBMIT_LOG, encoding="utf-8")]
sets = [l for l in log if l["action"] == "setscoinfo"]
exits = [l for l in log if l["action"] == "savescoinfo160928"]
print("5) mock log     : setscoinfo x%d, savescoinfo160928 x%d" % (len(sets), len(exits)))
assert len(sets) == 2 and len(exits) == 2
by_sco = {l["scoid"]: l["data"] for l in sets}
assert "fundamental" in by_sco["ITEM-babe-02"]
assert "fill_in" in by_sco["ITEM-f00d-01"] and "[INTERACTIONINFO]" in by_sco["ITEM-f00d-01"]
assert "to clarify" in by_sco["ITEM-f00d-01"]
assert all(l["cid"] == "999" for l in sets)

n0 = len(log)
sets0 = sum(1 for l in log if l["action"] == "setscoinfo")
ex0 = sum(1 for l in log if l["action"] == "savescoinfo160928")
rows2 = run_grind(w.client, [targets[1]], mode="auto", delay=0, do_exit=True, dry=True)
assert rows2[0]["score"] == "10/10" and rows2[0]["note"].startswith("dry-run")
log2 = [json.loads(l) for l in open(M.SUBMIT_LOG, encoding="utf-8")]
assert sum(1 for l in log2 if l["action"] == "setscoinfo") == sets0
assert sum(1 for l in log2 if l["action"] == "savescoinfo160928") == ex0
print("6) dry-run      : 判分 10/10，setscoinfo/exit 计数不变（%d/%d）✔" % (sets0, ex0))

# 屏幕作答模式：用"错误答案"验证判分会失败且仍提交
w.cur = {"cid": 999, "classid": 888, "uid": 777, "sco": "ITEM-cafe-01", "name": "Task One"}
bad = ["WRONG"] * 10
rows3 = run_grind(w.client, [targets[1]], mode="screen", delay=0, do_exit=False,
                  dry=False, answers_override=bad)
assert rows3[0]["score"] == "0/10"
log2 = [json.loads(l) for l in open(M.SUBMIT_LOG, encoding="utf-8")]
print("7) screen 错答  :", rows3[0]["score"], "提交 ret:", rows3[0]["ret"])
assert rows3[0]["ret"] == "setscoinfo:0"

# 8) 锁定任务：默认跳过（步骤4已验），include_locked 才强行做
rows4 = run_grind(w.client, [targets[2]], mode="auto", delay=0, do_exit=False,
                  dry=False, include_locked=True)
assert rows4[0]["score"] == "10/10" and rows4[0]["ret"] == "setscoinfo:0"
print("8) include_locked: 锁定任务强行做 10/10 并提交 ✔")

# 9) 朗读/口语交互：默认跳过（步骤4已验），skip_speaking=False 才强行判分提交
feed_t = [t for t in targets if t["name"] == "Speaking Task"][0]
rows5 = run_grind(w.client, [feed_t], mode="auto", delay=0, do_exit=False,
                  dry=False, skip_speaking=False)
assert rows5[0]["score"] == "0/0" and "无可判分题" in rows5[0]["note"]
assert rows5[0]["ret"] == "setscoinfo:0"
print("9) keep-speaking : 口语任务强行判分 0/0 并提交 ✔")

# 10) include_done：已完成任务强行重做
rows6 = run_grind(w.client, [targets[0]], mode="auto", delay=0, do_exit=False,
                  dry=False, include_done=True)
assert rows6[0]["score"] == "10/10"
print("10) include_done : 已完成任务强行重做 10/10 ✔")

# 11) 提交限流：相邻两次 POST 间隔 >= rate_limit
import time as _t
c2 = WeLearnClient("x", base=f"http://127.0.0.1:{M.PORT}", rate_limit=0.4)
c2.submit(999, 888, 777, "ITEM-babe-02", "{}")   # 首次不限流
t1 = _t.monotonic()
c2.submit(999, 888, 777, "ITEM-babe-02", "{}")
t2 = _t.monotonic()
c2.submit(999, 888, 777, "ITEM-babe-02", "{}")
t3 = _t.monotonic()
assert t2 - t1 >= 0.39 and t3 - t2 >= 0.39, (t2 - t1, t3 - t2)
print("11) rate-limit   : 相邻提交间隔 %.2fs/%.2fs (>=0.4) ✔" % (t2 - t1, t3 - t2))

# 12) 刷时长：keepsco 报文入日志，行内 time 非空
rows7 = run_grind(w.client, [targets[1]], mode="auto", delay=0, do_exit=False,
                  dry=False, fill_time=True)
assert rows7[0]["time"], rows7[0]
log3 = [json.loads(l) for l in open(M.SUBMIT_LOG, encoding="utf-8")]
keep = [l for l in log3 if l["action"].startswith("keepsco_with_getticket_with_updatecmitime")]
assert keep and int(keep[-1]["session_time"]) > 0
print("12) fill-time    : %s session_time=%s ✔" % (keep[-1]["scoid"], keep[-1]["session_time"]))

# 13) 非 SCO 课件（scoAddr ret -1）优雅跳过
nosco_t = [t for t in targets if t["name"] == "NoSco Task"]
assert nosco_t, [t["name"] for t in targets]
rows8 = run_grind(w.client, [nosco_t[0]], mode="auto", delay=0, do_exit=False)
assert rows8[0]["note"].startswith("非 SCO 课件")
print("13) non-sco      : %s" % rows8[0]["note"])

srv.shutdown()
print("MOCK TEST OK（全程未触真实账号）")