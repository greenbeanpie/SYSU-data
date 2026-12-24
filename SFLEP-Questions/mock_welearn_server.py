#!/usr/bin/env python3
"""本地 mock welearn 服务器：让刷课/提交链路可以**不碰真实账号**地端到端测试。

端点与真实站点同形：
  GET  /ajax/authCourse.aspx?action=grecentc   → 1 本 mock 书 (cid=999)
  GET  /student/course_info.aspx?cid=999       → mock 目录手风琴（2 单元 3 任务，1 个无 sco）
  POST /Ajax/SCO.aspx                          → scoAddr / setscoinfo / savescoinfo160928 …
  GET  /cw/data/<path>.html                    → 真实课件 html 的本地副本（MOCK_DATA_DIR）
所有 POST 表单追加记录到 MOCK_SUBMIT_LOG（jsonl），供测试断言。
"""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get("MOCK_PORT", "8899"))
DATA_DIR = os.environ.get("MOCK_DATA_DIR", "/tmp/mock_cw")
SUBMIT_LOG = os.environ.get("MOCK_SUBMIT_LOG", "/tmp/mock_submits.log")
BASE = f"http://127.0.0.1:{PORT}"

BOOKS = [{"cid": 999, "cover": "x.jpg", "name": "Mock 视听说课程", "progress": 0}]

COURSE_HTML = """<html><body>
<script>var courseid =999; var classid =888; var userid =777; var useracc='mock@x'; var username='mock';</script>
<div id="accordion-test-2">
<div class="panel panel-default">
<div class="panel-heading"><h4 class="panel-title"><a data-toggle="collapse" href="#collapse_ITEM-mock-u1">Unit 1 Mock 已完成：0 /2</a></h4></div>
<div class="panel-body"><ul>
<li onclick="javascript:StartSCO('ITEM-cafe-01');">Task One 开始学习 用时 05:00 考核</li>
<li onclick="javascript:StartSCO('ITEM-babe-02');">Task Two 开始学习 用时 考核</li>
<li id="liSCO_ITEM-dead-01" class="stu_testlist_2 test_ban" data-toggle="tooltip" title="练习未开放" onclick="javascript:void(0);">Locked Task 开始学习 用时 考核</li>
<li onclick="javascript:StartSCO('ITEM-feed-01');">Speaking Task 开始学习 用时 考核</li>
<li onclick="javascript:StartSCO('ITEM-f00d-01');">Free Task 开始学习 用时 考核</li>
<li onclick="javascript:StartSCO('ITEM-ff00-01');">NoSco Task 开始学习 用时 考核</li>
</ul></div></div>
<div class="panel panel-default">
<div class="panel-heading"><h4 class="panel-title"><a data-toggle="collapse" href="#collapse_ITEM-mock-u2">Unit 2 Mock 已完成：0 /1</a></h4></div>
<div class="panel-body"><ul>
<li>Task Three 开始学习 用时 考核</li>
</ul></div></div>
</div></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, body: str, ctype: str = "text/html; charset=utf-8"):
        b = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        p = urlparse(self.path)
        if p.path == "/ajax/authCourse.aspx":
            self._send(json.dumps({"ret": 0, "list": BOOKS}), "application/json")
        elif p.path == "/student/course_info.aspx":
            self._send(COURSE_HTML)
        elif p.path.startswith("/cw/"):
            rel = p.path[len("/cw/data/"):]
            alias = {"1/1-3.html": "gradable.html", "1/1-1.html": "speaking.html",
                     "1/1-2.html": "free.html"}
            f = os.path.join(DATA_DIR, "data/1", alias.get(rel, rel))
            if os.path.exists(f):
                self._send(open(f, encoding="utf-8").read())
            else:
                self._send("not found", "text/plain")
        else:
            self._send("not found", "text/plain")

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode("utf-8", "replace")).items()}
        with open(SUBMIT_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(form, ensure_ascii=False) + "\n")
        a = form.get("action")
        if a == "scoAddr":
            routes = {"ITEM-cafe-01": "1/1-3", "ITEM-babe-02": "1/1-3",
                      "ITEM-dead-01": "1/1-3", "ITEM-feed-01": "1/1-1",
                      "ITEM-f00d-01": "1/1-2"}
            if form.get("scoid") == "ITEM-ff00-01":
                self._send(json.dumps({"ret": -1}), "application/json")
                return
            route = routes.get(form.get("scoid"), "1/1-3")
            self._send(json.dumps({"ret": 0,
                                   "addr": f"{BASE}/cw/index.html#/{route}|mock breadcrumb"}),
                       "application/json")
        elif a in ("setscoinfo", "setccidata", "setnewword", "setadldata"):
            self._send(json.dumps({"ret": 0, "info": "true", "lasttime": "mock"}),
                       "application/json")
        elif a == "savescoinfo160928":
            self._send(json.dumps({"ret": 0, "info": "true"}), "application/json")
        elif a.startswith("keepsco_with_getticket_with_updatecmitime"):
            self._send(json.dumps({"ret": 0, "seconds": "0", "isAutoCommit": "false"}),
                       "application/json")
        else:
            self._send(json.dumps({"ret": 0}), "application/json")

    def log_message(self, *a):  # noqa: D102
        pass


def serve() -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    return srv


if __name__ == "__main__":
    srv = serve()
    print(f"mock welearn on {BASE}  data={DATA_DIR} log={SUBMIT_LOG}")
    srv.serve_forever()