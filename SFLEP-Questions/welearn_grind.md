# 刷课题目功能（GUI）与免责警告

对应入口：`welearn_app.py` 主窗口底栏 **「自动刷课…」** 按钮。
后端逻辑在 `welearn_app.run_grind()`（逐任务：取题 → 判分 → 提交），与 CLI 共用 `welearn_client`。

## 1. 功能说明

对话框（「刷课题目（自动作答＋提交）」）参数：

| 项 | 取值 | 说明 |
|---|---|---|
| 范围 | 当前选中的任务 / 当前书本全部任务 / 全部书本所有任务 | 决定遍历哪些 `sco` 任务；无 sco 的任务记为"无 sco（需网页端）"跳过。 |
| 答案来源 | 课件答案键（自动）/ 保留当前屏上作答 | 前者按 `extract_sflep_questions` 解析出的答案键本地判分；后者沿用你在题目区填的内容（仅"当前任务"有意义）。 |
| 每任务间隔(秒) | 0–60，默认 2 | 降低提交频率，缓解站点刷课检测。 |
| 记录完成度 | 勾选（默认开） | 每任务提交后追加 `savescoinfo160928`。 |
| 干跑预览 | 勾选 | 只判分不提交（`setscoinfo`/`savescoinfo160928` 都不发）。 |
| 包含锁定章节 | 勾选（默认关） | 老师锁定（`test_ban`/"练习未开放"）的任务默认跳过；勾选后才强行作答提交。 |
| 跳过朗读/口语交互题 | 勾选（默认开） | 朗读/口语交互类任务与题目默认跳过；取消勾选才强行判分提交。 |
| 包含已完成任务 | 勾选（默认关） | 目录带"用时 M:SS"/"NN 分"的任务默认跳过（✔ 前缀）；勾选才重做。 |
| 顺带刷学习时长 | 勾选（默认关） | 未被跳过且非干跑时，按内容推算秒数调 update_time 刷时长。 |

流程：点「开始」→ **弹出免责警告确认框**（必须确认）→ 后台线程逐任务执行 →
状态栏实时进度 → 结束后弹出结果表（单元 / 任务 / 本地判分 / 服务器响应与备注）。

**老师锁定章节的处理**：锁定的表现是目录里 `<li class="… test_ban" title="练习未开放">`（onclick 为 void，
无 StartSCO）。解析时标记 `locked`：树里任务前缀 🔒、点开时状态栏提示"🔒 锁定（练习未开放）"；
刷课默认**跳过**锁定任务（结果表备注"锁定（练习未开放）"），勾选"包含锁定章节"才强行做。
注意：服务器 `scoAddr` 对锁定 guid **不做门禁**（照样返回课件地址），锁定只是站点 UI 层拦截；
因此强行做时服务器会接受提交。

**朗读/口语交互的跳过**（`WeLearnClient.is_speaking` / `is_speaking_question`）：
- 任务级：课件页含录音/口语标记（`et-recording/et-speak/et-record`、read aloud、recite、朗读、口语），
  或 **0 可判分题** 且为自由应答/交互页（`<et-blank block>`/`<et-audio>`，如 A. Communicate、B. Listen and Infer）。
- 题目级：题干含 read aloud/record/speak/recite/朗读/口语/oral。
- 默认（复选框开）：任务级跳过（备注"朗读/口语交互（跳过：…）"），题目级从判分/提交中剔除；
  取消勾选（GUI）或 `--keep-speaking`（CLI）才强行判分提交（0 题时记"无可判分题"并空提交）。

**其他跳过/写入策略**：
- 已完成任务（目录带"用时 M:SS"/"NN 分"，树里 ✔ 前缀）默认跳过（备注"已完成（跳过）"）；
  GUI 勾选"包含已完成"或 CLI `--include-done` 才重做。真实课程 cid=294 实测（只读）：
  目录全部 li 390 个 = SCO 任务 278 + 非 SCO 页 112；平台完成度 91% = 253/278
  （253 = 各单元平台 done 之和，逐单元吻合；278 = 各单元 total 之和，含 25 个锁定计为未完成）。
  默认策略（跳已完成/锁定/非 SCO/口语）下该课程提交次数 0。注意：25 个锁定 li 也带
  "用时/分"标记（曾完成后被锁），故"用时/分"标记命中 278；跳过顺序锁定先于已完成，不受影响。
- 非 SCO 课件（`scoAddr ret:-1`，视频/材料页）优雅跳过（备注"非 SCO 课件（跳过）"）。
- **提交限流**：`submit/submit_exit/update_time` 相邻两次 POST 至少间隔 `rate_limit` 秒
  （默认 3s/req，环境变量 `WELEARN_RATE` 或构造参数可调）。
- **刷时长**：`update_time` 复刻站点 KeepLearnTimeAndCheckToken 接口
  （`action=keepsco_with_getticket_with_updatecmitime&session_time&total_time&…`）；
  秒数由 `estimate_seconds` 推算：视频 600+rand(0,240)、听力 300+rand(0,180)、其他 180+rand(0,120)。
- **客户端听/看**：任务页顶部 MediaPanel 列出 `et-audio/et-video` 媒体；QtMultimedia 内嵌播放
  （apt `python3-pyqt6.qtmultimedia`），缺模块回退 ffplay 子进程；CLI `questions` 命令列出媒体 URL。

## 2. 免责警告（界面与确认框中原文显示）

> 【免责警告】
> 1. 写入：本功能会代你向服务器提交（action=setscoinfo，及可选的 savescoinfo160928），得分、完成度、学习时长将写入你的账号；
> 2. 判分：由客户端按课件自带答案键本地判分，可能与平台服务端/人工判分不一致；
> 3. 刷课检测：站点会监测学习行为（时长异常可能锁定数分钟），高频自动提交存在被锁定/作废风险；
> 4. 失效：cookie 过期、站点改版、网络波动等可能导致失败，结果以服务器响应为准；
> 5. 作者对使用本功能造成的账号状态变化不承担责任，请自行控制频率。

同一文本在代码中为 `welearn_app.DISCLAIMER`，界面中以红色加粗标签常驻对话框内。

## 3. 不碰真实账号的测试

- `mock_welearn_server.py`：本地 mock（1 本 mock 书 cid=999、2 单元 3 任务、scoAddr/setscoinfo/savescoinfo160928、静态课件页本地副本），所有 POST 表单记入 `/tmp/mock_submits.log`。
- `test_grind_mock.py`：起 mock → `MainWindow(cookie, base=mock)` → `run_grind()` 全链路断言：
  - 2 个有 sco 的任务判分 10/10 且 `setscoinfo:0 exit:0`；无 sco 任务记备注跳过；
  - mock 日志 setscoinfo×2 / savescoinfo160928×2，报文含 `fundamental` 与 `[INTERACTIONINFO]`；
  - dry-run 判分 10/10 但 setscoinfo/exit 计数不变；
  - "屏上作答"模式灌错答案 → 0/10 仍正常提交。
- 运行：`python3 test_grind_mock.py`（需先 `curl` 一份真实课件 html 到 `/tmp/mock_cw/data/1/1-3.html`，只读、与账号无关）。
- GUI 也可整体指向 mock：`WELEARN_BASE=http://127.0.0.1:8899 python3 welearn_app.py`
  （先 `python3 mock_welearn_server.py`）。CLI 同理：`welearn_cli.py --base …`。

## 4. 相关文件

| 文件 | 作用 |
|---|---|
| `welearn_app.py` | GUI；含 `DISCLAIMER`、`run_grind`、`GrindDialog/GrindWorker/ResultsDialog`、底栏「自动刷课…」 |
| `welearn_client.py` | 共用后端（含 `base` 参数、`flatten_questions`、`run_grind` 依赖的客户端方法） |
| `mock_welearn_server.py` | 本地 mock 站点 |
| `test_grind_mock.py` | mock 端到端测试（不触真实账号） |
| `welearn_cli.md` / `welearn_api.md` | CLI 参数 / 接口文档 |

## 完成度与用时的真实口径（逐行读站点 JS 后实证）

- 课程页每单元「已完成：X/Y」：分母不含锁定任务；**分子 = 该 sco 存在学习记录**
  （`getscoinfo_v7` ret 0；ret -1 = 无记录）。`setscoinfo` 即建记录——空报文也建。
  页面 li 的「用时/分数」span 只是渲染标记，不是平台完成口径。
- 「用时」落库链：`startsco160928` → `getscoinfo_v7` → 分段 `keepsco_with_getticket_
  with_updatecmitime`（endcaltime=false，服务器按心跳间隔自计 seconds，间隔心跳
  **本身不落库**）→ `savescoinfo160928`（exit）**才把累计 seconds 落库**，实时可见
  （实测 6+2=8 → 00:08）。`updatecmitime` / setscoinfo 的 cmi.total_time 均不动用时。
- 因此 `welearn_grind_cdp.py` 两段式：① API 提交（有题带答案键、0 题空报文建记录）；
  ② `--time-only` 纯 API 补时长（真实停留+心跳+exit，WAF 返回 HTML 时重试）。
- 站点 JS 全量存档阅读：StudyCourse.aspx 内联脚本 3717 行 + script/lms.js 1743 行
  （/tmp/inline.js、/tmp/wjs_8.js）。

### 总进度 / 单元环 / APP  radio 的口径（续）

- 课程卡「已学 X%」= `/ajax/authCourse.aspx?action=gmc` 的 `clist[].per`（要带
  Referer，否则 ret 1001）。补记录后 3615/3193 均 per=100。
- 课程页每单元 `div.progress_fix`「已完成 X/Y」分母不含锁定；分子 = 有学习记录。
- StudyCourse 侧栏环（APP 同源）`DisplayUnitProgress(...)`：聚合有**延迟**（观测
  89→93→100 跨数十分钟）；分子信号 = 记录存在且 `cmi.score.scaled>0`
  （scaled=0 的任务不计入，哪怕有记录/有用时/完成状态）。
- 因此刷课收尾要做三件事：① 有题页带答案键提交；② 0 题页空报文建记录；
  ③ 对保存记录 scaled=0 的任务补交（dummy 或真答案）+ exit crate=100 把
  scaled 刷成 100；④ 用时 = 心跳+exit（见上）。环/卡片的延迟属服务端聚合。


### 仓库工具一览（最终）

- `welearn_client.py`：cookie 鉴权 + 全部接口（books/course_info/fetch_sco/
  start_sco/submit[isend]/submit_exit/update_time…）+ 解析/判分/自动答案。
- `welearn_app.py`：PyQt6 GUI（粘贴 cookie、单任务提交、刷课对话框、媒体播放）。
- `welearn_cli.py`：命令行刷课/提交/查目录。
- `welearn_grind_cdp.py`：批量刷课主入口。
  - 默认：API 提交段（有题带答案键、0 题空报文建记录）+ 页面访问段（备用）；
  - `--time-only`：纯 API 补时长（分段停留+心跳+exit，5s 档实测落库 00:0X）；
  - `--fix-records`：给无学习记录（v7 ret!=0，含锁定）的任务建记录+补时长；
  - `--fix-score`：把保存记录 `score.scaled != 100` 的任务补交（真答案/dummy）
    + exit crate=100 刷成 100（环/APP 完成信号看 scaled>0）。
  - 两阶段可叠加：`--fix-records --fix-score`。
- `mock_welearn_server.py` + `test_grind_mock.py`：不碰真实账号的 13 步回归。
- `test_real_submit.py`：真实账号单任务提交自检。
- `a11y_helper.py`：AT-SPI 树 dump/act（GUI 无障碍操作）。
