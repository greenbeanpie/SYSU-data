# welearn_cli.py 参数说明

无头后端链路命令行工具（`welearn_cli.py`），复用 `welearn_client.py` 的 API 客户端。
接口背景见 `welearn_api.md`；GUI 版见 `welearn_app.py`（共用同一份 auth 缓存文件）。

---

## 1. 认证参数（全局，作用于所有子命令）

认证信息三选一，**优先级从高到低**；都没有时回退环境变量，再没有则报错退出（exit 1）。

| 参数 | 说明 |
|---|---|
| `--cookie '…'` | 直接传 Cookie 串（浏览器 DevTools → Network → 任意 welearn 请求 → Request Headers → `cookie` 的值，整行）。至少包含 `.AspNet.Cookies` 与 `ASP.NET_SessionId`。 |
| `--cookie-file F` | 文件内容即 Cookie 串（单行）。适合从剪贴板/导出文件传入。 |
| `--auth-file F` | JSON 文件：`{"cookie": "…"}`。默认值为脚本同目录的 `.welearn_auth.json`（GUI 首次运行也会写它，二者共享）。 |
| 环境变量 `WELEARN_COOKIE` | 以上都未提供时的兜底。 |

说明：

- Cookie 串里**不需要**手动加 Referer / UA / Accept：客户端自动补
  `Referer: https://welearn.sflep.com/student/index.aspx` 等头；缺 Referer 时站点会返回
  `{"ret":1001,"mess":"request_source_error"}`。
- Cookie 过期（会话 cookie 失效）时各命令会报错或返回非 0 `ret`，重新从浏览器复制即可。

## 2. 子命令与参数

### 2.1 `books` —— 书本(课程)列表

| 参数 | 说明 |
|---|---|
| `--json` | 输出原始 JSON 数组（`[{cid, cover, name, progress}]`）；缺省为人类可读行：`cid=… progress=…% name`。 |

对应接口：`GET /ajax/authCourse.aspx?action=grecentc`。

### 2.2 `units` —— 单元/任务列表

| 参数 | 必选 | 说明 |
|---|---|---|
| `--cid N` | ✔ | 书本/课程 id（来自 `books` 输出的 `cid`）。 |
| `--json` | | 输出 `{"vars": {courseid,classid,userid,…}, "units": […]}`；缺省为缩进文本。 |

输出中每个任务带 `sco=ITEM-<guid>`（或 `(需网页端)` 表示该任务不是 SCO 课件，无法无头打开）；
老师锁定的任务前缀 `🔒`（`test_ban` / title "练习未开放"，onclick 为 void）。
`--cid` 同时触发解析页面变量（`classid`、`userid`），后续 `submit/solve/exit` 复用，无需再传。

对应接口：`GET /student/course_info.aspx?cid=`（目录手风琴解析）。

### 2.3 `questions` —— 题目/教学内容

| 参数 | 必选 | 说明 |
|---|---|---|
| `--cid N` | 可省略 | 课程 id（来自 `books` 输出的 `cid`）。省略时用 `--sco` 反查（逐书搜索目录），或配合 `--task` 使用。 |
| `--sco ITEM-…` | 与 `--task` 二选一 | 任务 guid（来自 `units` 输出）。内部先 `POST /Ajax/SCO.aspx action=scoAddr` 取课件地址，再抓 `centercourseware…/data/<unit>/<section>.html` 并用 `extract_sflep_questions.parse_questions` 解析。 |
| `--task 名称子串` | 与 `--sco` 二选一 | 按任务名反查 sco（大小写不敏感子串匹配）。命中唯一时自动解析并打印解析结果；命中多个时列出候选（含 cid/单元/任务名）后退出；命中的任务无 sco 时报错。省略 `--cid` 时跨全部书本搜索。 |
| `--key` | | 额外打印每题答案键（`answers`/`answer`）。 |
| `--json` | | 输出 `{"data_url", "route", "data": <parse_questions 结果>}`。 |

### 2.4 `submit` / `solve` —— 判分与提交

两者参数相同；`solve` 默认只判分打印，加 `--submit` 才提交；`submit` 总是提交。

| 参数 | 必选 | 说明 |
|---|---|---|
| `--cid N` | 可省略 | 课程 id；省略时用 `--sco` 反查或配合 `--task` 使用。 |
| `--sco ITEM-…` | 与 `--task` 二选一 | 任务 guid。 |
| `--task 名称子串` | 与 `--sco` 二选一 | 按任务名反查 sco（见 2.3）。 |
| `--include-locked` | | 老师锁定（`test_ban`/练习未开放）的任务默认被 `guard_locked` 拒绝；加此标志才放行。 |
| `--keep-speaking` | | 朗读/口语交互类（自由应答页/录音标记/口语题干）默认跳过；加此标志才强行判分提交。 |
| `--include-done` | | 已完成任务（目录带"用时 M:SS"/"NN 分"）默认跳过；加此标志才重做。 |
| `--fill-time` | | 按内容推算秒数刷学习时长（update_time，计入提交限流）。 |
| `--auto` | 三选一 | 用题目自带答案键作答（等价全对），用于链路自检/演示。 |
| `--answers a,b,c` | 三选一 | 按**非示例题顺序**逗号分隔给出答案。多选题、多空填空题若只给单个值，视为单元素列表；多选/多空内部用 `+` 连接多个值（如 `--answers "a+b,c"`）。 |
| `--answers-file F` | 三选一 | JSON 文件：list（按非示例题顺序）或 dict（键为非示例题的 1-based 序号字符串）。 |
| `--exit` | | 提交成功后追加一次 `action=savescoinfo160928` 记录完成度/得分。 |
| `--json` | | 输出 `{"rows": [判分明细], "response": 服务器响应}`。 |

判分与提交流程：本地按 `welearn_client.grade` 判分（填空/多选/判断各自规则，忽略大小写与多余空格）→
构造 `cmi.interactions[{id,type,weighting,learner_response,result}]` + `[INTERACTIONINFO]` 段 →
`POST /Ajax/SCO.aspx?uid= action=setscoinfo`。服务器正常返回 `{"ret":0,"info":"true","lasttime":…}`。

### 2.5 `exit` —— 仅记录完成度

| 参数 | 默认 | 说明 |
|---|---|---|
| `--cid N` | | 课程 id（可省略，用 `--sco`/`--task` 反查）。 |
| `--sco ITEM-…` | | 任务 guid（与 `--task` 二选一）。 |
| `--task 名称子串` | | 按任务名反查 sco（见 2.3）。 |
| `--progress P` | `1` | 完成度 0..1（字符串）。 |
| `--crate C` | `100` | 得分（0..100 整数语义，对应 `cmi.score.scaled`）。 |
| `--status S` | `passed` | SCORM `success_status`：`passed` / `failed` / `unknown`。 |
| `--cstatus S` | `completed` | SCORM `completion_status`：`completed` / `incomplete`。 |
| `--trycount N` | `0` | 尝试次数。 |

对应接口：`POST /Ajax/SCO.aspx action=savescoinfo160928`。注意该接口偶尔返回 HTML 而非 JSON，
CLI 已容错为 `{"ret":0,"raw":"<html 前 200 字符>"}`。

## 4. 课程 id (cid) 与任务 id (sco) 的关系与互推

- **不等价，层级不同**：`cid` 是课程/书本级（1 本书 = 1 个 cid）；`sco`（`ITEM-<guid>`）是课程内任务级，1 个 cid 对应 N 个 sco。
- **服务器校验 (cid, scoid) 组合**：`action=scoAddr` 时 cid=0 或错书的 cid 返回 `{"ret":-1}`，缺 cid 返回 `{"ret":2001,"mess":"参数错误"}`。因此二者在请求层不可互相替代。
- **客户端可互推**（`resolve_anchor` 实现，questions/submit/solve/exit 均生效）：
  - 省略 `--cid`：用 `--sco` 逐书搜索目录反查 cid（命中即停）。
  - 省略 `--sco`：用 `--task <名称子串>` 在（指定或全部）书本内反查唯一任务；多命中列出候选退出；无 sco 的任务报错。
- **获取实现**：`books` 命令 → cid；`units` 命令 → 单元/任务名/sco（已按 sco 或任务名去重）；GUI 树同源。页面变量 `classid`/`userid` 由 `course_info` 自动解析，无需手传。

## 5. 输出与退出码

- 缺省输出为人类可读文本；`--json`（books/units/questions/submit/solve）输出完整机器可读结构。
- 退出码：`0` 成功；`1` 失败（缺 auth、网络/解析错误、服务器 `ret!=0` 等，stderr 打印 `错误：<类型>: <消息>`）。

## 6. 典型流水线

```bash
AUTH='--cookie-file /tmp/cookie_str.txt'
python3 welearn_cli.py $AUTH books
python3 welearn_cli.py $AUTH units --cid 294
python3 welearn_cli.py $AUTH questions --cid 294 --sco ITEM-fc54ab93-… --key
python3 welearn_cli.py $AUTH questions --sco ITEM-fc54ab93-…            # 省略 cid：自动反查
python3 welearn_cli.py $AUTH questions --task "D. Collaborate"          # 省略两个 id 之一：名称反查
python3 welearn_cli.py $AUTH submit  --cid 294 --sco ITEM-fc54ab93-… --auto --exit     # 自检全对链路
python3 welearn_cli.py $AUTH submit  --cid 294 --sco ITEM-fc54ab93-… --answers-file ans.json --exit
python3 welearn_cli.py $AUTH exit    --cid 294 --sco ITEM-fc54ab93-… --crate 90
```