#!/usr/bin/env python3
"""真实环境提交测试（会写入真实账号，故次数受控）。

约束：每一类题目（题型）提交次数 ≤3，建议 1/2 次。
  阶段1 发现：只读扫描任务，收集 题型→任务 映射；
  阶段2 普通提交：对每类选 1 个任务走 CLI 普通提交（--auto --exit）；
  阶段3 刷课：run_grind 跑 [口语任务(跳过), 锁定任务(跳过), 1 个可判分任务(提交)]；
  阶段4 汇总：每类提交次数与服务器响应，断言 ≤3。
说明：普通提交与刷课在 build_payload + WeLearnClient.submit 上高度复用，
  刷课额外覆盖 锁定/口语跳过 与逐任务循环逻辑。
运行：python3 test_real_submit.py [--dry-discover]
"""
from __future__ import annotations

import json
import subprocess
import sys
import time

from welearn_client import WeLearnClient, flatten_questions

CID = 294
COOKIE = open("/tmp/cookie_str.txt").read().strip()
CATEGORIES = ["fill_blank", "phrase_choice", "multi_select", "true_false",
              "true_false_not_mentioned", "indexed_choice"]


def fetch_with_retry(c, cid, classid, sco, tries=4):
    for i in range(tries):
        du, ro, html, parsed = c.fetch_sco(cid, classid, sco)
        if "NoSuchKey" not in html[:200]:
            return du, ro, html, parsed
        time.sleep(1.0 + i)
    return du, ro, html, parsed


def discover(c, units, max_tasks=40):
    """返回 {category: [task_meta...]} 与 口语/锁定样本。"""
    cat2tasks: dict[str, list] = {}
    speaking = locked = None
    n = 0
    for u in units:
        for t in u["tasks"]:
            if n >= max_tasks:
                break
            if not t["sco"] or t.get("locked"):
                if t.get("locked") and locked is None:
                    locked = t
                continue
            n += 1
            try:
                du, ro, html, parsed = fetch_with_retry(c, CID, int(c.vars["classid"]), t["sco"])
            except Exception as e:
                print(f"  skip {t['name']}: {e}")
                continue
            sp, reason = c.is_speaking(html, parsed)
            if sp:
                if speaking is None:
                    speaking = t
                continue
            types = {q.get("type") for q in flatten_questions(parsed)} - {None, "example"}
            for cat in types:
                cat2tasks.setdefault(cat, []).append(dict(t, unit=u["name"], cid=CID))
            print(f"  scan {u['name'][:12]:14} {t['name']:26} types={sorted(types)}")
    return cat2tasks, speaking, locked


def main():
    c = WeLearnClient(COOKIE)
    vars_, units = c.course_info(CID)
    print("== 阶段1 发现（只读） ==")
    cat2tasks, speaking, locked = discover(c, units)
    print("发现题型:", {k: len(v) for k, v in cat2tasks.items()})
    print("口语样本:", speaking and speaking["name"], "| 锁定样本:", locked and locked["name"])

    # 阶段2 普通提交：每类 1 次
    print("== 阶段2 普通提交（CLI submit --auto --exit） ==")
    picked = {}
    for cat in CATEGORIES:
        lst = cat2tasks.get(cat)
        if not lst:
            print(f"  {cat}: 无任务，跳过")
            continue
        t = lst[0]
        picked[cat] = t
        r = subprocess.run([sys.executable, "welearn_cli.py", "submit",
                            "--cid", str(CID), "--sco", t["sco"], "--auto", "--exit"],
                           capture_output=True, text=True, timeout=120)
        tail = [l for l in (r.stdout or "").splitlines() if l.strip()][-3:]
        print(f"  {cat:26} {t['name']:26} rc={r.returncode} | {' / '.join(tail)[:150]}")
        time.sleep(1.0)

    # 阶段3 刷课：口语(跳过) + 锁定(跳过) + 1 个未普通提交过的可判分任务
    print("== 阶段3 刷课（run_grind） ==")
    used = {t["sco"] for t in picked.values()}
    grind_t = None
    for cat in CATEGORIES:
        for t in cat2tasks.get(cat, []):
            if t["sco"] not in used:
                grind_t = t
                break
        if grind_t:
            break
    targets = []
    if speaking:
        targets.append(dict(speaking, unit="U", cid=CID))
    if locked:
        targets.append(dict(locked, unit="U", cid=CID))
    if grind_t:
        targets.append(dict(grind_t, unit=grind_t["unit"], cid=CID))
    from welearn_app import run_grind
    rows = run_grind(c, targets, mode="auto", delay=1.0, do_exit=True, dry=False)
    for r in rows:
        print(f"  grind {r['name']:26} score={r['score'] or '-':6} ret={r['ret'] or '-':28} note={r['note']}")

    # 阶段4 汇总
    print("== 阶段4 汇总（每类提交次数，含普通+刷课） ==")
    counts: dict[str, int] = {}
    def bump(cat, n=1):
        counts[cat] = counts.get(cat, 0) + n
    for cat, t in picked.items():
        bump(cat)
    for r in rows:
        if r["score"]:
            # 刷课提交的任务计入其题型
            for t in targets:
                if t["sco"] == r["sco"]:
                    try:
                        du, ro, html, parsed = fetch_with_retry(c, CID, int(vars_["classid"]), t["sco"])
                        for cat in {q.get("type") for q in flatten_questions(parsed)} - {None, "example"}:
                            bump(cat)
                    except Exception:
                        pass
    ok = True
    for cat in CATEGORIES:
        n = counts.get(cat, 0)
        ok &= n <= 3
        print(f"  {cat:26} 提交次数={n} (上限3)")
    print("ALL WITHIN BUDGET" if ok else "OVER BUDGET!")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())