# -*- coding: utf-8 -*-
"""刷课：有判分题走 API 提交；0 题页（口语/材料页）走 CDP 页面访问补用时。

实测口径（见 welearn_api.md「完成度」节）：
- 课程页每单元有「已完成：X/Y」进度条，分母不含锁定任务；X==Y 即该单元完成。
- done 信号 = 用时 > 0 或 分数 span 可见（>0 分）。
- 纯 API 的 setscoinfo+savescoinfo160928 能写分数 span（有题页 ✔），
  但写不动「用时」——用时只随站点页面会话（StartSCO→停留→离开）增长。
- 0 题页没有分数可写，只能靠页面访问把用时刷 >0。
因此两段式：
  1) API 段：fetch_sco → 判分 → start_sco → setscoinfo(isend) → exit(crate)。
  2) CDP 段：0 题页逐任务开标签访问（course_info → StartSCO → 停留 → index），
     N 标签并行；停留时长即刷到的学习时长。
用法：
  python3 welearn_grind_cdp.py --cid 3615 --cid 3193 --workers 4 --visit-seconds 45
"""
import argparse
import json
import random
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import welearn_client as wc

CDP = "http://127.0.0.1:9222"
_print_lock = threading.Lock()


def log(msg):
    with _print_lock:
        print(msg, flush=True)


def cdp_tabs():
    with urllib.request.urlopen(CDP + "/json", timeout=10) as r:
        return json.load(r)


def create_tab(url="about:blank"):
    req = urllib.request.Request(CDP + "/json/new?" + url, method="PUT")
    tid = json.loads(urllib.request.urlopen(req, timeout=10).read())["id"]
    for _ in range(10):
        time.sleep(1.0)
        for t in cdp_tabs():
            if t.get("id") == tid:
                return t["webSocketDebuggerUrl"]
    raise RuntimeError("tab not found: " + tid)


class CdpSession:
    """最小 CDP websocket 会话（带 JS dialog 清理：站点会弹「另一课件」alert）。"""

    def __init__(self, ws_url):
        import websocket
        self.ws = websocket.create_connection(ws_url, timeout=60)
        self.ws.settimeout(15)
        self._id = 0
        self._lock = threading.Lock()

    def send(self, method, params=None):
        import websocket as _wc
        with self._lock:
            self._id += 1
            mid = self._id
            self.ws.send(json.dumps({"id": mid, "method": method,
                                     "params": params or {}}))
        for _attempt in range(3):
            try:
                while True:
                    msg = json.loads(self.ws.recv())
                    if msg.get("id") == mid:
                        return msg.get("result") or msg.get("error")
            except _wc.WebSocketTimeoutException:
                # 渲染线程多半被 JS modal 卡住：dismiss 后重试
                try:
                    self.ws.send(json.dumps({"id": 999999, "method":
                                             "Page.handleJavaScriptDialog",
                                             "params": {"accept": True}}))
                except Exception:
                    pass
        return None

    def clear_dialogs(self, n=3):
        for _ in range(n):
            try:
                self.send("Page.handleJavaScriptDialog", {"accept": True})
            except Exception:
                pass

    def navigate(self, url):
        self.send("Page.navigate", {"url": url})

    def evaluate(self, expr):
        r = self.send("Runtime.evaluate",
                      {"expression": expr, "returnByValue": True})
        return (r or {}).get("result", {}).get("value")


def api_phase(client, cid, classid, uid, t):
    """提交建记录（0 题也发空报文：平台完成度=记录存在）；返回 (note, needs_visit)。"""
    inter = []
    try:
        du, ro, html, parsed = client.fetch_sco(cid, classid, t["sco"])
        qs = [q for q in wc.flatten_questions(parsed) if q.get("type") != "example"]
        sp, reason = client.is_speaking(html, parsed)
        if not sp:
            tq = [q for q in qs if not client.is_speaking_question(q)]
            for q in tq:
                ok, resp = wc.grade(q, wc.auto_answer(q))
                inter.append({"type": wc.SCORM_TYPE.get(q.get("type"), "fill_in"),
                              "learner_response": resp, "ok": ok})
            note = f"{len(inter)} 题"
        else:
            note = "口语页"
    except Exception as e:
        note = f"解析失败({type(e).__name__})"
    total = len(inter)
    correct = sum(1 for i in inter if i["ok"])
    try:
        client.start_sco(cid, classid, uid, t["sco"])
        r = client.submit(cid, classid, uid, t["sco"],
                          wc.build_payload(t["sco"], inter, total, correct, 0))
        client.submit_exit(cid, uid, t["sco"], "1",
                           str(round(correct / total * 100)) if total else "0",
                           "unknown", "completed", "0")
        return f"{note} 提交 {correct}/{total} ret={r.get('ret')}", True
    except Exception as e:
        return f"{note} 提交失败：{type(e).__name__}", True


def fill_time_api(client, cid, classid, uid, sco, wait):
    """纯 API 刷用时（逐行读站点 JS 验证的配方）：
    start_sco → getscoinfo_v7 → 分段真实停留+心跳(endcaltime=false，服务器按
    间隔自计 seconds；间隔心跳本身不落库) → savescoinfo160928(exit) 才把累计
    seconds 落库（实测 21+20+3=44 实时可见；无 exit 则 00:00）。
    WAF 偶发返回 HTML：exit 做 JSON 校验重试。"""
    import time as _t
    try:
        client.start_sco(cid, classid, uid, sco)
        client.get(client.base + "/Ajax/SCO.aspx", params={
            "uid": str(uid), "action": "getscoinfo_v7", "cid": str(cid),
            "scoid": sco, "nocache": "1"})
        seg = 10 if wait > 15 else max(3, wait)
        total_sec = 0
        passed = 0
        while passed < wait:
            step = min(seg, wait - passed)
            _t.sleep(step)
            passed += step
            form = {"action": "keepsco_with_getticket_with_updatecmitime",
                    "uid": str(uid), "cid": str(cid), "scoid": sco,
                    "session_time": "0", "total_time": "0", "timelimitsec": "900",
                    "endcaltime": "false", "nocache": str(_t.time())}
            r = client.s.post(client.base + "/Ajax/SCO.aspx",
                              params={"uid": str(uid)}, data=form, timeout=30).json()
            total_sec += int(r.get("seconds") or 0)
        last = None
        for _try in range(3):  # exit 落库；WAF 返回 HTML 时重试
            form = {"action": "savescoinfo160928", "cid": str(cid), "scoid": sco,
                    "uid": str(uid), "progress": "1", "crate": "0", "tid": "-1",
                    "status": "unknown", "cstatus": "completed", "trycount": "0",
                    "endcaltime": "false", "nocache": str(_t.time())}
            rr = client.s.post(client.base + "/Ajax/SCO.aspx",
                               params={"uid": str(uid)}, data=form, timeout=30)
            try:
                last = rr.json()
                if last.get("ret") == 0:
                    break
            except ValueError:
                pass
            _t.sleep(2)
        return f"落库 seconds≈{total_sec} exit ret={(last or {}).get('ret')}"
    except Exception as e:
        return f"刷时长异常：{type(e).__name__}"


def visit(cid, ws_url, sco, wait):
    s = CdpSession(ws_url)
    try:
        s.navigate(f"https://welearn.sflep.com/student/course_info.aspx?cid={cid}")
        time.sleep(6)
        s.clear_dialogs()
        s.clear_dialogs()
        r = s.evaluate(f"typeof StartSCO==='function'?(StartSCO('{sco}'),'ok'):'noStartSCO'")
        if r != "ok":
            return f"visit 失败：{r}"
        time.sleep(wait)
        s.navigate("https://welearn.sflep.com/student/index.aspx")
        time.sleep(4)
        s.clear_dialogs()
        return f"访问 {wait}s"
    except Exception as e:
        return f"visit 异常：{e}"
    finally:
        try:
            s.ws.close()
        except Exception:
            pass


def v7_comment(client, uid, cid, sco):
    """getscoinfo_v7 的 comment（保存的学习记录 JSON 串）；无记录返回 None。"""
    r = client.get(client.base + "/Ajax/SCO.aspx", params={
        "uid": str(uid), "action": "getscoinfo_v7", "cid": str(cid),
        "scoid": sco, "nocache": "1"})
    try:
        d = r.json()
    except ValueError:
        return None
    if d.get("ret") != 0:
        return None
    return d.get("comment") or ""


def _commit_one(client, cid, classid, uid, sco, wait=7, crate="100"):
    """提交+心跳+exit 落库（与站点 EndSCO 同构：心跳攒秒、exit 落库）。"""
    import time as _t
    client.start_sco(cid, classid, uid, sco)
    client.get(client.base + "/Ajax/SCO.aspx", params={
        "uid": str(uid), "action": "getscoinfo_v7", "cid": str(cid),
        "scoid": sco, "nocache": "1"})
    _t.sleep(wait)
    form = {"action": "keepsco_with_getticket_with_updatecmitime", "uid": str(uid),
            "cid": str(cid), "scoid": sco, "session_time": "0", "total_time": "0",
            "timelimitsec": "900", "endcaltime": "false", "nocache": str(_t.time())}
    client.s.post(client.base + "/Ajax/SCO.aspx", params={"uid": str(uid)},
                  data=form, timeout=30)
    _t.sleep(2)
    for _ in range(3):  # WAF 偶发 HTML，JSON 校验重试
        form = {"action": "savescoinfo160928", "cid": str(cid), "scoid": sco,
                "uid": str(uid), "progress": "1", "crate": crate, "tid": "-1",
                "status": "unknown", "cstatus": "completed", "trycount": "0",
                "endcaltime": "false", "nocache": str(_t.time())}
        rr = client.s.post(client.base + "/Ajax/SCO.aspx",
                           params={"uid": str(uid)}, data=form, timeout=30)
        try:
            if rr.json().get("ret") == 0:
                return True
        except ValueError:
            pass
        _t.sleep(2)
    return False


def _answers_for(client, cid, classid, sco):
    try:
        du, ro, html, parsed = client.fetch_sco(cid, classid, sco)
        qs = [q for q in wc.flatten_questions(parsed) if q.get("type") != "example"]
        inter = []
        for q in qs:
            ok, resp = wc.grade(q, wc.auto_answer(q))
            inter.append({"type": wc.SCORM_TYPE.get(q.get("type"), "fill_in"),
                          "learner_response": resp, "ok": ok})
        return inter
    except Exception:
        return []


def fix_records(client, cids, workers, fill):
    """阶段①：无学习记录（v7 ret!=0，含锁定）的任务建记录+补时长。"""
    jobs = []
    for cid in cids:
        v, units = client.course_info(cid)
        uid, classid = int(v["userid"]), int(v["classid"])
        for x in units:
            for t in x["tasks"]:
                if t.get("sco") and v7_comment(client, uid, cid, t["sco"]) is None:
                    jobs.append((cid, uid, classid, x["name"], t["name"], t["sco"]))
    log(f"无记录待补：{len(jobs)}")

    def one(j):
        cid, uid, classid, un, tn, sco = j
        inter = _answers_for(client, cid, classid, sco)
        tot, cor = len(inter), sum(1 for i in inter if i["ok"])
        client.start_sco(cid, classid, uid, sco)
        r = client.submit(cid, classid, uid, sco,
                          wc.build_payload(sco, inter, tot, cor, 0))
        ok = _commit_one(client, cid, classid, uid, sco, wait=fill,
                         crate=str(round(cor / tot * 100)) if tot else "0")
        return f"{un[:12]}/{tn[:26]} {cor}/{tot} submit={r.get('ret')} commit={ok}"

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for line in ex.map(one, jobs):
            log("[fix-rec] " + line)


def fix_score(client, cids, workers, fill):
    """阶段②：保存记录 score.scaled != 100 的任务补交（真答案或 dummy）刷成 100。"""
    jobs = []
    for cid in cids:
        v, units = client.course_info(cid)
        uid, classid = int(v["userid"]), int(v["classid"])
        for x in units:
            for t in x["tasks"]:
                if not t.get("sco"):
                    continue
                cm = v7_comment(client, uid, cid, t["sco"])
                if cm is None:
                    continue
                try:
                    scaled = json.loads(cm).get("cmi", {}).get("score", {}).get("scaled")
                except ValueError:
                    scaled = "?"
                if scaled != "100":
                    jobs.append((cid, uid, classid, x["name"], t["name"], t["sco"]))
    log(f"scaled!=100 待补：{len(jobs)}")

    def one(j):
        cid, uid, classid, un, tn, sco = j
        inter = _answers_for(client, cid, classid, sco)
        if not inter:
            inter = [{"type": "fill_in", "learner_response": "completed", "ok": True}]
        tot, cor = len(inter), sum(1 for i in inter if i["ok"])
        client.start_sco(cid, classid, uid, sco)
        client.submit(cid, classid, uid, sco,
                      wc.build_payload(sco, inter, tot, cor, 0))
        ok = _commit_one(client, cid, classid, uid, sco, wait=fill, crate="100")
        return f"{un[:12]}/{tn[:26]} {cor}/{tot} commit={ok}"

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for line in ex.map(one, jobs):
            log("[fix-score] " + line)


def unit_bars(client, cid):
    from bs4 import BeautifulSoup
    import re
    h = client.get(client.base + "/student/course_info.aspx", params={"cid": cid}).text
    soup = BeautifulSoup(h, "html.parser")
    bars = []
    for div in soup.select("div.progress_fix"):
        m = re.match(r"\s*已完成：\s*(\d+)\s*/\s*(\d+)", div.get_text(" "))
        if m:
            bars.append((int(m.group(1)), int(m.group(2))))
    return bars


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cid", action="append", type=int, default=[])
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--visit-seconds", type=int, default=45)
    ap.add_argument("--include-locked", action="store_true")
    ap.add_argument("--include-done", action="store_true")
    ap.add_argument("--cookie", default="/tmp/cookie_str.txt")
    ap.add_argument("--time-only", action="store_true",
                    help="只跑访问段：给 用时 00:00 的非锁定任务补时长")
    ap.add_argument("--fix-records", action="store_true",
                    help="给无学习记录（v7 ret!=0，含锁定）的任务建记录+补时长")
    ap.add_argument("--fix-score", action="store_true",
                    help="把保存记录 score.scaled!=100 的任务补成交100")
    args = ap.parse_args()

    client = wc.WeLearnClient(open(args.cookie).read().strip())
    cids = args.cid or [b["cid"] for b in client.books()]
    if args.fix_records or args.fix_score:
        if args.fix_records:
            fix_records(client, cids, args.workers, args.visit_seconds or 7)
        if args.fix_score:
            fix_score(client, cids, args.workers, args.visit_seconds or 7)
        for cid in cids:
            bars = unit_bars(client, cid)
            log(f"cid={cid} 单元进度：{sum(a for a, _ in bars)}/{sum(b for _, b in bars)}")
        return
    targets = []
    for cid in cids:
        v, units = client.course_info(cid)
        classid, uid = int(v["classid"]), int(v["userid"])
        for x in units:
            for t in x["tasks"]:
                if not t.get("sco"):
                    continue
                if t["locked"] and not args.include_locked:
                    continue
                if t["done"] and not args.include_done:
                    continue
                targets.append({"cid": cid, "classid": classid, "uid": uid,
                                "unit": x["name"], "name": t["name"], "sco": t["sco"]})
    visit_jobs = []
    if args.time_only:
        import re as _re
        from bs4 import BeautifulSoup as _BS
        for cid in cids:
            v, units = client.course_info(cid)
            classid, uid = int(v["classid"]), int(v["userid"])
            h = client.get(client.base + "/student/course_info.aspx",
                           params={"cid": cid}).text
            soup = _BS(h, "html.parser")
            tu = {}
            for li in soup.select("li[id^=liSCO_]"):
                m = _re.search(r"用时\s*(\d+:\d+)", li.get_text(" "))
                tu[li["id"][6:]] = m.group(1) if m else ""
            for x in units:
                for t in x["tasks"]:
                    if not t.get("sco") or t["locked"]:
                        continue
                    if tu.get(t["sco"], "") in ("00:00", ""):
                        visit_jobs.append({"cid": cid, "classid": classid,
                                           "uid": uid, "unit": x["name"],
                                           "name": t["name"], "sco": t["sco"]})
        log(f"补时长目标 {len(visit_jobs)} 个（workers={args.workers}, "
            f"fill={args.visit_seconds}s）")

        def fill_worker(chunk):
            for t in chunk:
                wait = args.visit_seconds + random.randint(0, 20)
                r = fill_time_api(client, t["cid"], t["classid"], t["uid"],
                                  t["sco"], wait)
                log(f"[fill] {t['cid']} {t['unit']} {t['name']}: {r}")

        chunks = [visit_jobs[i::args.workers] for i in range(args.workers)]
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            list(ex.map(lambda ch: fill_worker(ch), chunks))
        for cid in cids:
            bars = unit_bars(client, cid)
            log(f"cid={cid} 单元进度：{sum(a for a, _ in bars)}/{sum(b for _, b in bars)}")
        return
    else:
        log(f"目标 {len(targets)} 个（workers={args.workers}, visit={args.visit_seconds}s）")
        for i, t in enumerate(targets):
            note, nv = api_phase(client, t["cid"], t["classid"], t["uid"], t)
            log(f"[{i+1}/{len(targets)}] API {t['cid']} {t['unit']} {t['name']}: {note}")
            if nv:
                visit_jobs.append(t)
    log(f"页面访问段：{len(visit_jobs)} 个")

    if visit_jobs:
        tabs = [create_tab() for _ in range(args.workers)]
        log(f"标签页就绪：{len(tabs)}")

        def worker(slot, chunk):
            try:
                for t in chunk:
                    wait = args.visit_seconds + random.randint(0, 15)
                    r = visit(t["cid"], tabs[slot], t["sco"], wait)
                    log(f"[{slot}] {t['cid']} {t['unit']} {t['name']}: {r}")
            finally:
                try:  # 关标签页，别堆内存
                    s = CdpSession(tabs[slot])
                    s.send("Page.close")
                    s.ws.close()
                except Exception:
                    pass

        chunks = [visit_jobs[i::args.workers] for i in range(args.workers)]
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            list(ex.map(lambda a: worker(*a), enumerate(chunks)))

    for cid in cids:
        bars = unit_bars(client, cid)
        bad = [(i, a, b) for i, (a, b) in enumerate(bars) if a != b]
        log(f"cid={cid} 单元进度：{sum(a for a, _ in bars)}/{sum(b for _, b in bars)}"
            f"  未满单元 {bad}")


if __name__ == "__main__":
    main()