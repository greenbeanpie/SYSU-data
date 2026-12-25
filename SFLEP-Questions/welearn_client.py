#!/usr/bin/env python3
"""welearn.sflep.com 后端链路（无头）：API 客户端 + 判分 + 提交报文构造。

被 welearn_app.py（GUI）与 welearn_cli.py（命令行）共用。
对应接口见 welearn_api.md：
  books / course_info / units_stat / scoAddr(sco_data_url) / sco_content
  POST /Ajax/SCO.aspx  action=setscoinfo|setccidata|… （提交）
  POST /Ajax/SCO.aspx  action=savescoinfo160928      （记录完成度）
"""
from __future__ import annotations

import json
import os
import random
import re
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

WELearn = "https://welearn.sflep.com"


class AuthExpiredError(RuntimeError):
    """Cookie 失效：站点返回 SSO 跳转 HTML 而非 JSON。"""


class WeLearnClient:
    """welearn.sflep.com API 客户端（Cookie 认证）。"""

    def __init__(self, cookie: str, base: str = WELearn, rate_limit: float | None = None):
        self.base = base
        self.rate_limit = float(rate_limit if rate_limit is not None
                                else os.environ.get("WELEARN_RATE", 3.0))
        self._last_post = 0.0
        self.s = requests.Session()
        self.s.headers.update({
            "Cookie": cookie.strip(),
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) welearn-app/1.0",
            # 站点校验请求来源：缺 Referer 会返回 {"ret":1001,"mess":"request_source_error"}
            "Referer": base + "/student/index.aspx",
            "Accept": "application/json, text/javascript, */*; q=0.01",
        })
        self.vars: dict[str, str] = {}   # courseid/classid/userid… 从页面解析

    # -- 基础 --
    def _throttle(self):
        """提交类 POST 限流：相邻两次至少间隔 rate_limit 秒（默认 3s/req）。"""
        if self.rate_limit <= 0:
            self._last_post = time.monotonic()
            return
        now = time.monotonic()
        wait = self.rate_limit - (now - self._last_post)
        if wait > 0:
            time.sleep(wait)
        self._last_post = time.monotonic()

    def get(self, url: str, **kw) -> requests.Response:
        last = None
        for attempt in range(3):   # 站点偶发 chunked 断流，重试两次
            try:
                r = self.s.get(url, timeout=30, **kw)
                r.raise_for_status()
                return r
            except (requests.exceptions.ChunkedEncodingError,
                    requests.exceptions.ConnectionError) as e:
                last = e
                time.sleep(1.0 + attempt)
        raise last

    def json_of(self, r):
        """r.json()，Cookie 过期（SSO 跳转页）时抛 AuthExpiredError。"""
        try:
            return r.json()
        except ValueError:
            t = r.text or ""
            if len(t.strip()) < 2000 and ("prelogin.aspx" in t or "loginSSO" in t
                                          or t.lstrip()[:1] == "<"):
                raise AuthExpiredError(
                    "Cookie 已过期（站点返回 SSO 跳转页）：请重新粘贴 Cookie") from None
            raise

    def books(self) -> list[dict]:
        r = self.get(self.base + "/ajax/authCourse.aspx",
                     params={"action": "grecentc", "nocache": str(time.time())})
        d = self.json_of(r)
        if d.get("ret") != 0:
            raise RuntimeError(f"books: {d}")
        return d.get("list", [])

    def course_info(self, cid: int) -> tuple[dict, list[dict]]:
        """返回 (页面变量, 单元列表[{name, unit_id, done, total, tasks:[{name, sco}]}])。"""
        r = self.get(f"{self.base}/student/course_info.aspx", params={"cid": cid})
        html = r.text
        if len(html.strip()) < 2000 and ("loginSSO()" in html or "prelogin.aspx" in html):
            raise AuthExpiredError(
                "Cookie 已过期（站点返回 SSO 跳转页）：请重新粘贴 Cookie")
        vars_ = {k: v for k, v in re.findall(
            r"var (courseid|classid|userid|useracc|username)\s*=\s*'?([^';\n]*)'?", html)}
        vars_["courseid"] = str(cid)
        self.vars.update(vars_)
        soup = BeautifulSoup(html, "html.parser")
        units = []
        for panel in soup.select("#accordion-test-2 > div.panel"):
            title_el = panel.select_one(".panel-title")
            title = re.sub(r"\s+", " ", title_el.get_text(" ")).strip() if title_el else ""
            if not title or "课程说明" in title:
                continue
            m = re.match(r"(.*?)\s*已完成：\s*(\d+)\s*/\s*(\d+)", title)
            name, done, total = (m.group(1).strip(), int(m.group(2)), int(m.group(3))) if m else (title, 0, 0)
            tasks = []
            seen = set()
            for li in panel.select("li"):
                oc = li.get("onclick") or ""
                if not oc:
                    a = li.select_one("a[onclick]")
                    oc = a.get("onclick") if a else ""
                cls = li.get("class") or ""
                locked = (("test_ban" in cls) or ("list-disabled" in cls) or
                          ("未开放" in (li.get("title") or "")))
                g = re.search(r"ITEM-[0-9A-Za-z-]+", oc or "") or \
                    re.search(r"(ITEM-[0-9A-Za-z-]+)", li.get("id") or "")
                raw_text = re.sub(r"\s+", " ", li.get_text(" "))
                # 完成判定：正用时（"用时 00:00"=开过未完成，211 全如此）
                # 或正分数，且非锁定。294 口径 253、211 口径 0 均吻合。
                mt = re.search(r"用时\s*(\d+):(\d+)", raw_text)
                mf = re.search(r"(\d+)\s*分", raw_text)
                t_done = bool((mt and (int(mt.group(1)) or int(mt.group(2)))) or
                              (mf and int(mf.group(1)) > 0)) and not locked
                tname = raw_text.split(" 开始学习")[0].strip()
                if tname and (g.group(0) if g else tname) not in seen:
                    seen.add(g.group(0) if g else tname)
                    tasks.append({"name": tname, "sco": g.group(0) if g else None,
                                  "locked": locked, "done": t_done})
            units.append({"name": name, "unit_id": (re.search(r"#collapse_(ITEM-[0-9a-fA-F-]+)",
                          (panel.select_one(".panel-title a") or {}).get("href", "") or "") or [None, ""])[1] or None,
                          "done": done, "total": total, "tasks": tasks})
        return vars_, units

    def units_stat(self, cid: int, uid: int) -> list[dict]:
        r = self.get(self.base + "/ajax/StudyStat.aspx",
                     params={"action": "courseunits", "cid": cid, "uid": uid, "nocache": "1"})
        return self.json_of(r).get("info", [])

    def sco_data_url(self, cid: int, classid: int, sco: str) -> tuple[str, str]:
        """(data html URL, 课件路由)。iframe 地址由 POST action=scoAddr 下发。"""
        r = self.s.post(self.base + "/Ajax/SCO.aspx", params={"uid": self.vars.get("userid", "")},
                        data={"action": "scoAddr", "cid": str(cid), "scoid": sco,
                              "nocache": str(time.time())}, timeout=30)
        r.raise_for_status()
        d = self.json_of(r)
        if d.get("ret") != 0 or not d.get("addr"):
            raise RuntimeError(f"scoAddr: {d}")
        addr = d["addr"].split("|")[0]
        if addr.startswith("//"):
            addr = "https:" + addr
        m = re.match(r"(.*?/)index\.html#/([^?]+)", addr)
        if not m:
            raise RuntimeError(f"无法解析课件地址: {addr}")
        base_dir, route = m.group(1), m.group(2)      # base_dir=…/<book>/ ; route="1/1-1-3"
        parts = route.split("/")
        unit, section = parts[0], "/".join(parts[1:]) if len(parts) > 1 else parts[0]
        data_url = f"{base_dir}data/{unit}/{section}.html".replace(" ", "%20")
        return data_url, route

    def sco_content(self, data_url: str):
        from extract_sflep_questions import parse_questions
        html = self.get(data_url).text
        return parse_questions(html, data_url)

    def fetch_sco(self, cid: int, classid: int, sco: str) -> tuple[str, str, str, dict]:
        """一次取齐 (data_url, route, 原始 html, 解析结果)。"""
        data_url, route = self.sco_data_url(cid, classid, sco)
        html = self.get(data_url).text
        from extract_sflep_questions import parse_questions
        return data_url, route, html, parse_questions(html, data_url)

    @staticmethod
    def is_speaking(html: str, parsed: dict) -> tuple[bool, str]:
        """朗读/口语交互类判定：无可判分题且为自由应答/音频交互页，或含录音/口语标记。"""
        n = sum(len(s.get("questions", [])) for s in parsed.get("sections", []))
        if re.search(r"<et-(recording|speak|record)\b|read aloud|recite|朗读|口语", html, re.I):
            return True, "录音/口语标记"
        if n == 0 and "<et-blank block>" in html:
            return True, "自由应答/交互页（0 可判分题）"
        # 纯 et-audio/et-video 的 0 题页 = 材料/阅读页，不是口语交互
        return False, ""

    @staticmethod
    def is_speaking_question(item: dict) -> bool:
        return bool(re.search(r"read aloud|record|speak|recite|朗读|口语|oral",
                              str(item.get("question", "")), re.I))

    # -- 提交 --
    def start_sco(self, cid, classid, uid, sco) -> dict:
        """站点开任务先调 startsco160928 创建/激活 sco 对象；
        缺它直接 setscoinfo 会 ret=3002 对象不存在。"""
        self._throttle()
        form = {"action": "startsco160928", "cid": str(cid), "scoid": sco,
                "uid": str(uid), "classid": str(classid), "tid": "-1",
                "nocache": str(time.time())}
        r = self.s.post(f"{self.base}/Ajax/SCO.aspx", params={"uid": str(uid)},
                        data=form, timeout=30)
        r.raise_for_status()
        return self.json_of(r)

    def submit(self, cid, classid, uid, sco, data_payload: str, action="setscoinfo") -> dict:
        self._throttle()
        form = {"action": action, "cid": str(cid), "scoid": sco, "uid": str(uid),
                "tid": "-1", "data": data_payload, "isend": "true",
                "nocache": str(time.time())}
        r = self.s.post(f"{self.base}/Ajax/SCO.aspx", params={"uid": str(uid)}, data=form, timeout=30)
        r.raise_for_status()
        return self.json_of(r)

    def submit_exit(self, cid, uid, sco, progress="1", crate="100", status="passed",
                    cstatus="completed", trycount="0", endcaltime=None) -> dict:
        self._throttle()
        form = {"action": "savescoinfo160928", "cid": str(cid), "scoid": sco, "uid": str(uid),
                "progress": progress, "crate": crate, "tid": "-1", "status": status,
                "cstatus": cstatus, "trycount": trycount,
                "endcaltime": endcaltime or str(int(time.time())), "nocache": str(time.time())}
        r = self.s.post(f"{self.base}/Ajax/SCO.aspx", params={"uid": str(uid)}, data=form, timeout=30)
        r.raise_for_status()
        try:
            return self.json_of(r)
        except ValueError:
            return {"ret": 0, "raw": r.text[:200]}

    def update_time(self, cid, uid, sco, session_time, total_time=None,
                    timelimitsec="0", endcaltime=None) -> dict:
        """刷学习时长：站点 KeepLearnTimeAndCheckToken 的合并接口。"""
        self._throttle()
        form = {"action": "keepsco_with_getticket_with_updatecmitime",
                "uid": str(uid), "cid": str(cid), "scoid": sco,
                "session_time": str(session_time),
                "total_time": str(total_time if total_time is not None else session_time),
                "timelimitsec": str(timelimitsec),
                "endcaltime": str(endcaltime if endcaltime is not None else int(time.time())),
                "nocache": str(time.time())}
        r = self.s.post(f"{self.base}/Ajax/SCO.aspx", params={"uid": str(uid)},
                        data=form, timeout=30)
        r.raise_for_status()
        try:
            return self.json_of(r)
        except ValueError:
            return {"ret": 0, "raw": r.text[:200]}

    @staticmethod
    def estimate_seconds(html: str, name: str = "") -> int:
        """按内容类型推算学习秒数：视频 > 听力 > 其他，叠加随机抖动。"""
        low = html.lower()
        if "<et-video" in low or ".mp4" in low or "watch" in name.lower():
            return 600 + random.randint(0, 240)
        if "<et-audio" in low or ".mp3" in low:
            return 300 + random.randint(0, 180)
        return 180 + random.randint(0, 120)

    @staticmethod
    def extract_media(html: str, base_url: str) -> list[dict]:
        """提取课件页内可播放媒体（相对路径按 base_url 解析）。"""
        out = []
        for m in re.finditer(r"<et-(audio|video)\b[^>]*src=\"([^\"]+)\"", html):
            out.append({"kind": m.group(1), "url": urljoin(base_url, m.group(2))})
        for m in re.finditer(
                r"<(?:source|video|audio)\b[^>]*src=\"([^\"]+\.(?:mp4|mp3|m4a|webm|ogg))\"", html):
            kind = "video" if m.group(1).lower().endswith((".mp4", ".webm")) else "audio"
            out.append({"kind": kind, "url": urljoin(base_url, m.group(1))})
        seen, uniq = set(), []
        for it in out:
            if it["url"] not in seen:
                seen.add(it["url"])
                uniq.append(it)
        return uniq


def flatten_questions(data: dict) -> list[dict]:
    """sections → 题目平铺列表。"""
    return [q for sec in data.get("sections", []) for q in sec.get("questions", [])]


# ---------------------------------------------------------------- 判分 / 报文


def norm(s) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().casefold()


def grade(item: dict, learner) -> tuple[bool, str]:
    """判分。learner 可为字符串或列表（多空/多选）。返回 (是否正确, learner_response)。"""
    t = item.get("type")
    expected = item.get("answers") or ([item["answer"]] if item.get("answer") else [])
    if t in ("true_false", "true_false_not_mentioned"):
        got = norm(learner[0] if isinstance(learner, list) and learner else learner)[:1]
        ok = bool(expected) and norm(expected[0])[:1] == got
        return ok, got.upper()
    if t == "free_response":
        got = str(learner if not isinstance(learner, list)
                  else (learner[0] if learner else "")).strip()
        return bool(got), got
    if t == "multi_select":
        got = sorted(norm(x) for x in (learner if isinstance(learner, list) else [learner]))
        exp = sorted(norm(x) for x in expected)
        resp = ", ".join(str(x) for x in (learner if isinstance(learner, list) else [learner]))
        return (got == exp and bool(exp)), resp
    if isinstance(learner, list):
        got = [norm(x) for x in learner]
        exp = [norm(x) for x in expected]
        return (got == exp and bool(exp)), " | ".join(str(x) for x in learner)
    got = norm(learner)
    ok = any(norm(e) == got for e in expected) if expected else False
    return ok, str(learner)


SCORM_TYPE = {"fill_blank": "fill_in", "free_response": "fill_in",
              "multi_select": "choice", "phrase_choice": "choice",
              "indexed_choice": "choice", "true_false": "true-false",
              "true_false_not_mentioned": "true-false"}


def build_payload(scoid: str, interactions: list[dict], total: int, correct: int, elapsed: int) -> str:
    """构造 setscoinfo 的 data 字段：cmi/adl/cci JSON + [INTERACTIONINFO] 摘要段。"""
    inter = [{"id": f"{scoid.removeprefix('ITEM-')}_{i}", "type": it["type"], "weighting": "1",
              "learner_response": it["learner_response"], "result": "correct" if it["ok"] else "incorrect"}
             for i, it in enumerate(interactions)]
    cmi = {"completion_status": "completed", "interactions": inter, "launch_data": "",
           "progress_measure": "1",
           "score": {"scaled": str(round(correct / total * 100)) if total else "0", "raw": str(correct)},
           "session_time": 0, "total_time": elapsed, "mode": "normal", "success_status": "unknown"}
    cci = {"service": {"new_words": [], "notes": []}, "retry_count": "0",
           "submit_time": str(int(time.time() * 1000))}
    body = json.dumps({"cmi": cmi, "adl": {}, "cci": cci}, ensure_ascii=False)
    info = "[INTERACTIONINFO]" + "$$".join(
        f"{i}[]false[]false[]{it['learner_response']}[]{'correct' if it['ok'] else 'incorrect'}"
        for i, it in enumerate(interactions))
    return body + info


def auto_answer(item: dict):
    """用题目自带答案键生成 learner 值（--auto 模式）。"""
    t = item.get("type")
    val = item.get("answers") or ([item["answer"]] if item.get("answer") else [])
    if t in ("true_false", "true_false_not_mentioned"):
        return [str(val[0])[0].upper()] if val else ""
    if t == "free_response":
        ans = str(val[0]) if val else ""
        m = re.search(r"\(e\.g\.\s*(.+?)\)\s*$", ans)
        if m:
            return m.group(1)
        return re.sub(r"^Answers will vary\.\s*", "", ans) or "answer"
    if isinstance(val, list):
        return val
    return val[0] if val else ""