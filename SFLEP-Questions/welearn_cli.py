#!/usr/bin/env python3
"""welearn.sflep.com 无头后端链路命令行工具。

复用 welearn_client.WeLearnClient（books / course_info / scoAddr / 题目解析 / 判分 / 提交）。

认证（三选一，优先级从高到低）：
  --cookie '...'            直接传 Cookie 串
  --cookie-file F           文件内容为 Cookie 串
  --auth-file F             json {"cookie": "..."}（默认脚本旁 .welearn_auth.json）
  或环境变量 WELEARN_COOKIE。

示例：
  python3 welearn_cli.py books
  python3 welearn_cli.py units --cid 294
  python3 welearn_cli.py questions --cid 294 --sco ITEM-fc54ab93-6c91-46eb-86df-505bb2df7fd0 --key
  python3 welearn_cli.py questions --sco ITEM-…              # 省略 cid：逐书反查
  python3 welearn_cli.py questions --task "D. Collaborate"   # 省略 sco：任务名反查
  python3 welearn_cli.py solve  --cid 294 --sco ITEM-… --submit --exit
  python3 welearn_cli.py submit --cid 294 --sco ITEM-… --answers "fundamental,enhanced,…"
  python3 welearn_cli.py exit   --cid 294 --sco ITEM-…

cid 与 sco 不等价（课程级 vs 任务级，1:N；服务器校验 (cid,scoid) 组合），
但客户端可互推：省略 --cid 用 sco 反查；省略 --sco 用 --task 名称反查。

答案传法（submit/solve）：
  --auto             用题目自带答案键（等价于全对）
  --answers a,b,c    按"非示例题"顺序逗号分隔；多选/多空题给单个值时视为单元素
  --answers-file F   JSON：list（按非示例题顺序）或 dict（键为非示例题的 1-based 序号）
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from welearn_client import (
    WeLearnClient, auto_answer, build_payload, grade, SCORM_TYPE, flatten_questions,
)

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_AUTH = os.path.join(HERE, ".welearn_auth.json")


def resolve_cookie(args) -> str:
    if getattr(args, "cookie", None):
        return args.cookie
    if getattr(args, "cookie_file", None):
        return open(args.cookie_file, encoding="utf-8").read().strip()
    path = args.auth_file or DEFAULT_AUTH
    if os.path.exists(path):
        try:
            return json.load(open(path, encoding="utf-8")).get("cookie", "")
        except Exception:
            return ""
    return os.environ.get("WELEARN_COOKIE", "")


def make_client(args) -> WeLearnClient:
    cookie = resolve_cookie(args)
    if not cookie:
        sys.exit("错误：未提供 auth（--cookie/--cookie-file/--auth-file/WELEARN_COOKIE）")
    return WeLearnClient(cookie, base=getattr(args, "base", None) or __import__("welearn_client").WELearn)


def ensure_vars(client: WeLearnClient, cid: int) -> dict:
    if "userid" not in client.vars or not client.vars.get("classid"):
        vars_, _units = client.course_info(cid)
    else:
        vars_ = client.vars
    return vars_


def flatten(data: dict) -> list[dict]:
    return flatten_questions(data)


def task_meta(client: WeLearnClient, cid: int, sco: str) -> dict | None:
    for u in units_of(client, cid):
        for t in u["tasks"]:
            if t["sco"] == sco:
                return t
    return None


def guard_locked(args, client: WeLearnClient, cid: int, sco: str, name_hint: str = ""):
    """老师锁定（练习未开放）的任务默认拒绝，--include-locked 才放行。"""
    meta = task_meta(client, cid, sco)
    if meta and meta.get("locked") and not getattr(args, "include_locked", False):
        sys.exit(f"错误：任务 {meta['name']} 被老师锁定（练习未开放）；"
                 f"确认要强行做请加 --include-locked")


def guard_done(args, client: WeLearnClient, cid: int, sco: str):
    """已完成（目录带用时/得分）的任务默认拒绝，--include-done 才放行。"""
    meta = task_meta(client, cid, sco)
    if meta and meta.get("done") and not getattr(args, "include_done", False):
        sys.exit(f"错误：任务 {meta['name']} 已完成；确认要重做请加 --include-done")


_CACHE: dict[int, list] = {}


def units_of(client: WeLearnClient, cid: int) -> list[dict]:
    if cid not in _CACHE:
        _CACHE[cid] = client.course_info(cid)[1]
    return _CACHE[cid]


def resolve_anchor(args, client: WeLearnClient) -> tuple[int, str]:
    """把 (cid, sco) 解析成全：缺 cid 用 sco 反查；缺 sco 用 --task 名称反查。"""
    if args.sco:
        if args.cid:
            return args.cid, args.sco
        for b in client.books():
            for u in units_of(client, b["cid"]):
                if any(t["sco"] == args.sco for t in u["tasks"]):
                    return b["cid"], args.sco
        sys.exit(f"错误：所有书本中都找不到 sco={args.sco}")
    if args.task:
        cids = [args.cid] if args.cid else [b["cid"] for b in client.books()]
        hits = []
        for cid in cids:
            for u in units_of(client, cid):
                for t in u["tasks"]:
                    if args.task.lower() in t["name"].lower():
                        hits.append((cid, u["name"], t))
        if not hits:
            sys.exit(f"错误：--task '{args.task}' 无匹配任务")
        if len(hits) > 1:
            sys.exit(f"错误：--task '{args.task}' 匹配 {len(hits)} 个：" +
                     "; ".join(f"cid={c} {u}/{t['name']}" for c, u, t in hits))
        cid, uname, t = hits[0]
        if not t["sco"]:
            sys.exit(f"错误：任务 {uname}/{t['name']} 无 sco（需网页端打开）")
        print(f"(解析: --task '{args.task}' -> cid={cid} {uname} / {t['name']} sco={t['sco']})")
        return cid, t["sco"]
    sys.exit("错误：需要 --sco 或 --task 之一（--cid 可省略，自动反查）")


def fetch_questions(client: WeLearnClient, cid: int, sco: str):
    vars_ = ensure_vars(client, cid)
    data_url, route, html, parsed = client.fetch_sco(cid, int(vars_["classid"]), sco)
    return vars_, parsed, data_url, route, html


def answers_for(args, qs: list[dict]) -> list:
    """返回与"非示例题"一一对应的 learner 值列表。"""
    target = [q for q in qs if q.get("type") != "example"]
    if getattr(args, "auto", False):
        return [auto_answer(q) for q in target]
    raw = []
    if getattr(args, "answers", None):
        raw = [x.strip() for x in args.answers.split(",")]
    elif getattr(args, "answers_file", None):
        d = json.load(open(args.answers_file, encoding="utf-8"))
        if isinstance(d, dict):
            raw = [d.get(str(i + 1), "") for i in range(len(target))]
        else:
            raw = [str(x) for x in d]
    else:
        sys.exit("错误：submit/solve 需要 --auto / --answers / --answers-file 之一")
    out = []
    for i, q in enumerate(target):
        v = raw[i] if i < len(raw) else ""
        n_blank = len(q.get("answers") or [])
        if q.get("type") == "multi_select" or n_blank > 1:
            out.append([x.strip() for x in str(v).split("+") if x.strip()] or [v])
        else:
            out.append(v)
    return out


def grade_all(qs: list[dict], answers: list) -> list[dict]:
    rows = []
    ti = 0
    for q in qs:
        if q.get("type") == "example":
            continue
        val = answers[ti]
        ok, resp = grade(q, val)
        rows.append({"number": q.get("number"), "type": q.get("type"),
                     "question": str(q.get("question", ""))[:70], "given": val,
                     "expected": q.get("answers") or ([q["answer"]] if q.get("answer") else []),
                     "ok": ok, "response": resp})
        ti += 1
    return rows


def print_rows(rows: list[dict]) -> None:
    for r in rows:
        mark = "OK " if r["ok"] else "FAIL"
        print(f"  [{mark}] #{r['number']} ({r['type']}) {r['question']}")
        print(f"         given={r['given']!r} expected={r['expected']!r}")


def do_submit(client: WeLearnClient, vars_: dict, cid: int, sco: str, rows: list[dict], elapsed: int = 60) -> dict:
    inter = [{"type": SCORM_TYPE.get(r["type"], "fill_in"), "learner_response": r["response"], "ok": r["ok"]}
             for r in rows]
    total, correct = len(inter), sum(1 for i in inter if i["ok"])
    payload = build_payload(sco, inter, total, correct, elapsed)
    client.start_sco(cid, int(vars_["classid"]), int(vars_["userid"]), sco)
    return client.submit(cid, int(vars_["classid"]), int(vars_["userid"]), sco, payload)


# ---------------------------------------------------------------- commands


def cmd_books(args):
    books = make_client(args).books()
    if args.json:
        print(json.dumps(books, ensure_ascii=False, indent=1))
    else:
        for b in books:
            print(f"cid={b['cid']:<6} progress={b.get('progress', 0)}%  {b['name']}")


def cmd_units(args):
    c = make_client(args)
    vars_, units = c.course_info(args.cid)
    if args.json:
        print(json.dumps({"vars": vars_, "units": units}, ensure_ascii=False, indent=1))
        return
    print(f"vars: {vars_}")
    for u in units:
        print(f"{u['name']}  [{u['done']}/{u['total']}]")
        for t in u["tasks"]:
            lock = "🔒" if t.get("locked") else "  "
            print(f"    - {lock} {t['name']:<38} sco={t['sco'] or '(需网页端)'}")


def cmd_questions(args):
    c = make_client(args)
    cid, sco = resolve_anchor(args, c)
    vars_, data, data_url, route, html = fetch_questions(c, cid, sco)
    sp, reason = WeLearnClient.is_speaking(html, data)
    if sp:
        print(f"⚠ 朗读/口语交互类（{reason}）：无可判分题，刷课/提交默认跳过（--keep-speaking 保留）")
    media = WeLearnClient.extract_media(html, data_url)
    if media:
        print("媒体（客户端可听/看）:")
        for m in media:
            print(f"  [{m['kind']}] {m['url']}")
    if args.json:
        print(json.dumps({"data_url": data_url, "route": route, "data": data}, ensure_ascii=False, indent=1))
        return
    print(f"data_url: {data_url}\nroute: {route}")
    for sec in data.get("sections", []):
        print(f"== {sec.get('name', '')} ==")
        if sec.get("direction"):
            print(f"   {sec['direction']}")
        for q in sec.get("questions", []):
            print(f"  #{q.get('number')} [{q.get('type')}] {q.get('question', '')}")
            opts = q.get("options")
            if opts:
                print(f"     options: {opts}")
            if args.key:
                print(f"     key: {q.get('answers') or q.get('answer')}")


def cmd_submit(args):
    c = make_client(args)
    cid, sco = resolve_anchor(args, c)
    guard_locked(args, c, cid, sco)
    guard_done(args, c, cid, sco)
    try:
        vars_, data, data_url, route, html = fetch_questions(c, cid, sco)
    except RuntimeError as e:
        if "scoAddr" in str(e):
            print("非 SCO 课件：跳过（视频/材料页等）")
            return
        raise
    sp, reason = WeLearnClient.is_speaking(html, data)
    if sp and not args.keep_speaking:
        print(f"朗读/口语交互类（{reason}）：跳过（--keep-speaking 可强行判分提交）")
        return
    qs = flatten(data)
    tq = [q for q in qs if q.get("type") != "example"
          and (args.keep_speaking or not WeLearnClient.is_speaking_question(q))]
    answers = answers_for(args, tq)
    rows = grade_all(tq, answers)
    print_rows(rows)
    correct = sum(1 for r in rows if r["ok"])
    print(f"local grade: {correct}/{len(rows)}")
    resp = do_submit(c, vars_, cid, sco, rows)
    if args.json:
        print(json.dumps({"rows": rows, "response": resp}, ensure_ascii=False, indent=1))
    else:
        print("server:", json.dumps(resp, ensure_ascii=False))
    if args.fill_time:
        secs = c.estimate_seconds(html, sco)
        rt = c.update_time(cid, int(vars_["userid"]), sco, secs)
        print(f"fill-time: {secs}s -> {json.dumps(rt, ensure_ascii=False)}")
    if args.exit:
        crate = str(round(correct / len(rows) * 100)) if rows else "0"
        r2 = c.submit_exit(cid, int(vars_["userid"]), sco, "1", crate,
                           "passed", "completed", "0")
        print("exit:", json.dumps(r2, ensure_ascii=False))


def cmd_solve(args):
    c = make_client(args)
    cid, sco = resolve_anchor(args, c)
    guard_locked(args, c, cid, sco)
    guard_done(args, c, cid, sco)
    try:
        vars_, data, data_url, route, html = fetch_questions(c, cid, sco)
    except RuntimeError as e:
        if "scoAddr" in str(e):
            print("非 SCO 课件：跳过（视频/材料页等）")
            return
        raise
    sp, reason = WeLearnClient.is_speaking(html, data)
    if sp and not args.keep_speaking:
        print(f"朗读/口语交互类（{reason}）：跳过（--keep-speaking 可强行判分）")
        if args.json:
            print(json.dumps({"speaking": True, "reason": reason, "data_url": data_url},
                             ensure_ascii=False))
        return
    qs = flatten(data)
    tq = [q for q in qs if q.get("type") != "example"
          and (args.keep_speaking or not WeLearnClient.is_speaking_question(q))]
    answers = answers_for(args, tq)
    rows = grade_all(tq, answers)
    print_rows(rows)
    correct = sum(1 for r in rows if r["ok"])
    print(f"local grade: {correct}/{len(rows)}")
    if args.fill_time:
        secs = c.estimate_seconds(html, sco)
        rt = c.update_time(cid, int(vars_["userid"]), sco, secs)
        print(f"fill-time: {secs}s -> {json.dumps(rt, ensure_ascii=False)}")
    if args.submit:
        resp = do_submit(c, vars_, cid, sco, rows)
        print("server:", json.dumps(resp, ensure_ascii=False))
        if args.exit:
            crate = str(round(correct / len(rows) * 100)) if rows else "0"
            print("exit:", json.dumps(
                c.submit_exit(cid, int(vars_["userid"]), sco, "1", crate,
                              "passed", "completed", "0"), ensure_ascii=False))
    if args.json:
        print(json.dumps({"data_url": data_url, "rows": rows}, ensure_ascii=False, indent=1))


def cmd_exit(args):
    c = make_client(args)
    if not args.sco and not args.task:
        sys.exit("错误：exit 需要 --sco 或 --task")
    cid, sco = resolve_anchor(args, c)
    vars_ = ensure_vars(c, cid)
    r = c.submit_exit(cid, int(vars_["userid"]), sco, args.progress,
                      args.crate, args.status, args.cstatus, args.trycount)
    print(json.dumps(r, ensure_ascii=False))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cookie", help="Cookie 串")
    ap.add_argument("--cookie-file", help="含 Cookie 串的文件")
    ap.add_argument("--auth-file", help=f"json auth 文件（默认 {DEFAULT_AUTH}）")
    ap.add_argument("--base", help="站点基地址（默认 https://welearn.sflep.com；测试可指 mock）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("books", help="书本(课程)列表")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_books)

    p = sub.add_parser("units", help="单元/任务列表")
    p.add_argument("--cid", type=int, required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_units)

    p = sub.add_parser("questions", help="题目/教学内容")
    p.add_argument("--cid", type=int, help="课程 id（可省略，用 sco/task 反查）")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--sco", help="ITEM-<guid>")
    g.add_argument("--task", help="任务名子串（大小写不敏感），反查 sco")
    p.add_argument("--key", action="store_true", help="显示答案键")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_questions)

    for name, fn, help_txt in (("submit", cmd_submit, "判分+提交(setscoinfo)"),
                               ("solve", cmd_solve, "判分(+可选--submit提交)")):
        p = sub.add_parser(name, help=help_txt)
        p.add_argument("--cid", type=int, help="课程 id（可省略，用 sco/task 反查）")
        g2 = p.add_mutually_exclusive_group()
        g2.add_argument("--sco", help="ITEM-<guid>")
        g2.add_argument("--task", help="任务名子串，反查 sco")
        p.add_argument("--include-locked", action="store_true",
                       help="允许对老师锁定（练习未开放）的任务作答/提交")
        p.add_argument("--keep-speaking", action="store_true",
                       help="保留朗读/口语交互题（默认跳过）")
        p.add_argument("--include-done", action="store_true",
                       help="重做已完成任务（默认跳过）")
        p.add_argument("--fill-time", action="store_true",
                       help="按内容推算秒数刷学习时长")
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument("--auto", action="store_true", help="用答案键")
        g.add_argument("--answers", help="逗号分隔答案")
        g.add_argument("--answers-file", help="JSON list/dict")
        p.add_argument("--exit", action="store_true", help="再记录完成度")
        p.add_argument("--json", action="store_true")
        p.set_defaults(fn=fn)

    p = sub.add_parser("exit", help="记录完成度(savescoinfo160928)")
    p.add_argument("--cid", type=int, help="课程 id（可省略）")
    g3 = p.add_mutually_exclusive_group()
    g3.add_argument("--sco", help="ITEM-<guid>")
    g3.add_argument("--task", help="任务名子串，反查 sco")
    p.add_argument("--progress", default="1")
    p.add_argument("--crate", default="100")
    p.add_argument("--status", default="passed")
    p.add_argument("--cstatus", default="completed")
    p.add_argument("--trycount", default="0")
    p.set_defaults(fn=cmd_exit)

    args = ap.parse_args()
    try:
        args.fn(args)
    except Exception as e:  # noqa: BLE001
        sys.exit(f"错误：{type(e).__name__}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())