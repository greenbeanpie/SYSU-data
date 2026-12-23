# welearn.sflep.com API 提取笔记

> 提取时间：2026-12-24 ·  提取方式：Chrome 158 以 `--remote-debugging-port=9222` 启动（`--user-data-dir=/tmp/chrome-prof`，符号链接复用真实 profile 以保留登录态），通过 CDP `Network` 域捕获全部请求/响应，并在页面内用 `Runtime.evaluate` 驱动与取证。
> 样本账号：用户 5736857（3 班）· 课程 cid=294《全新版大学英语视听说教程4》· classid=789182 · uid=13182124

## 0. 总体结构

- **welearn.sflep.com**：ASP.NET（`.aspx`）多页应用 + jQuery/Vue 混合；页面级数据多为服务端渲染，增量数据走 `/ajax/*.aspx`（GET/POST 表单）。
- **centercourseware.sflep.com**：静态课件站（AngularJS SCORM 课件）。welearn 的练习页 `StudyCourse.aspx` 用 iframe 嵌入课件 `index.html#/<unit>/<section>`，课件正文来自静态 `data/<unit>/<section>.html`（与本目录 `extract_sflep_questions.py` 抓的 centercourseware 是同一数据源）。
- **协议**：课件为 SCORM（`API_1484_11`，适配器 `https://welearn.sflep.com/script/lms.js`）。答题数据经 SCORM `SetValue/Commit` 汇总后由父页面 POST 回 welearn。
- **登录**：SSO（`sso.sflep.com/idsvr`，OIDC：`/idsvr/connect/authorize?client_id=welearn_web&redirect_uri=…/loginredirect.aspx…`）。welearn 侧 cookie：`.AspNet.Cookies`、`ASP.NET_SessionId`（会话级）；sso 侧 `idsrv`（持久）。页面注入变量：`courseid / classid / userid / useracc / username / usertoken / usertype`。

---

## 1. 获取书本（课程列表）

### 1.1 我的课程 / 最近课程（AJAX，推荐）

```
GET https://welearn.sflep.com/ajax/authCourse.aspx?action=grecentc&nocache=<rand>
```

实测响应：

```json
{"ret":0,"list":[
  {"cid":294,"cover":"6617324b29e548549699aa87ad3b39de.jpg","name":"全新版大学英语视听说教程4","progress":91},
  {"cid":211,"cover":"02831084c15749d596e228abc46f68ef.jpg","name":"大学英语学术英语视听说教程下","progress":0}
]}
```

- 封面完整 URL：`https://courseres.sflep.com/resource/images/course/<cover>`
- 同域其它 `authCourse.aspx` action 可见于站内脚本（如加课/换课流程）。

### 1.2 书本浏览 / 检索（服务端渲染页面）

| 页面 | 说明 |
|---|---|
| `/index.aspx` | 门户首页（类别导航） |
| `/course/coursecategory.aspx` | 课程分类浏览 |
| `/course/courselist.aspx` | 课程列表 |
| `/course/searchtag.aspx?tid=<id>` | 按标签检索（tid=4 大学英语、tid=14 视听说…） |
| `/student/index.aspx` | 我的课程（学生端入口） |

---

## 2. 书本中的章节课程（Unit / 任务）

### 2.1 单元列表（AJAX，推荐）

```
GET https://welearn.sflep.com/ajax/StudyStat.aspx?action=courseunits&cid=294&uid=13182124&nocache=<rand>
```

实测响应（单元 guid 即 SCO 入口的父级标识）：

```json
{"ret":0,"info":[
 {"unitname":"Unit 01","id":"ITEM-09d7c10b-fcff-4bda-88a4-dfbbe99d0e1e","visible":"true","name":"Unit 1 Free Therapy"},
 {"unitname":"Unit 02","id":"ITEM-13b289c6-6442-45d7-b089-3c6c2a2aa5d2","visible":"true","name":"Unit 2 The Right to Know"},
 "... 共 8 个 Unit ..."
]}
```

### 2.2 目录页（服务端渲染，含单元下全部任务）

```
GET https://welearn.sflep.com/student/course_info.aspx?cid=294
```

- HTML 内 `#accordion-test-2` 手风琴：每个 Unit 一个 `.panel`，折叠 id `#collapse_ITEM-<guid>`；右侧显示 `已完成：x /y`。
- 单元下每个任务（教学内容项）为 `<li onclick="javascript:StartSCO('ITEM-<任务guid>');">`，例：
  - `A. Communicate`、`B. Listen and Infer`、`C. Vocabulary`、`Listen`、`Before You Listen` …
- 页面同时携带会话变量：`courseid=294; classid=789182; userid=13182124; usertoken=…`。
- 头部通知/消息接口：`GET /ajax/authInfo.aspx?action=gca&classid=789182`、`action=gcm`；公告/说明：`GET /ajax/Info.aspx?action=gslc&courseid=294&classid=789182`（努力榜 `sllist`）。

### 2.3 作业 / 打卡任务列表（AJAX）

```
GET https://welearn.sflep.com/ajax/task.aspx?action=gettasklist&cid=294&classid=789182&uid=13182124&s=20&pi=0&nocache=<rand>
```

实测（本班为空）：`{"list":[],"count":0,"ret":0}`；有数据时 `list[i]` 含 `TaskTypeName / Status / …`（"打卡作业"等类型）。

### 2.4 打开某个任务（进入练习）

```
GET https://welearn.sflep.com/student/StudyCourse.aspx?cid=294&classid=789182&sco=ITEM-<任务guid>
```

例：`sco=ITEM-fc54ab93-6c91-46eb-86df-505bb2df7fd0`（Unit 1 · C. Vocabulary）。

---

## 3. 章节课程中的题目 / 教学内容

练习页 `StudyCourse.aspx` 本身只是壳，内容在 iframe 课件中：

### 3.1 课件入口（iframe）

```
https://centercourseware.sflep.com/New%20College%20English%20Viewing%20Listening%20Speaking%204/index.html#/<unit>/<section>
```

例：`index.html#/1/1-1-3?nocache=<rand>`（hash 路由 `#/<unit>/<section>`，AngularJS）。

### 3.2 教学内容 / 题目数据（静态文件，GET）

路由 `#/<unit>/<section>` 映射到：

```
GET https://centercourseware.sflep.com/<book-dir>/data/<unit>/<section>.html
```

- 例：`data/1/1-1-3.html`（题目/课文 HTML）；`data/1/Track%201-1-B.html`（Track 听力原文）；媒体 `data/1/U1_P1_C.mp3`（HTTP 206  Range）。
- `<book-dir>` = 书名 URL 编码（`New%20College%20English%20Viewing%20Listening%20Speaking%204`）。
- **即本目录 `extract_sflep_questions.py` 使用的同一数据源**：`data/<CHAPTER>/<SECTION>.html`。

### 3.3 SCO 会话 / 配置接口（AJAX，`/Ajax/SCO.aspx?uid=<uid>`）

| action | 时机 |
|---|---|
| `getscoinfo_v` | 进入练习页加载 SCO 信息 |
| `keepsco_with_getticket_with_updatecmitime` | 学习时长保活（定时） |
| `getScoShowAI`（POST） | 是否显示 AI 助学入口 |
| `setscoinfo` / `setccidata` / `setnewword` / `setadldata` | 提交/同步答题数据（见 §4） |
| `savescoinfo160928` | 退出练习时记录完成度/得分 |
| `submitessay` / `getessayresult`、`submittranslation` / `gettranslationresult` | 作文/翻译提交与取回批改结果 |

---

## 4. 提交题目

### 4.1 链路

课件（SCORM）答题 → `API_1484_11.SetValue("cmi.interactions…")` → `LMSCommit()` → 父页面 `SetStudyInfo()`（覆写于 `StudyCourse.aspx` 内联脚本，桩在 `script/lms.js`）→ POST welearn。退出时 `EndSCO()` 记录完成度。

### 4.2 提交请求（实测捕获）

```
POST https://welearn.sflep.com/Ajax/SCO.aspx?uid=13182124
Content-Type: application/x-www-form-urlencoded

action=setscoinfo
&cid=294
&scoid=ITEM-fc54ab93-6c91-46eb-86df-505bb2df7fd0
&uid=13182124
&tid=-1
&data=<见下>
&nocache=<rand>
```

`data` 字段结构（JSON 串 + 追加的 `[INTERACTIONINFO]` 段）：

```json
{"cmi":{
   "completion_status":"completed",
   "interactions":[
     {"id":"ufc54ab93-…_0","type":"fill_in","weighting":"1","learner_response":"fundamental","result":"correct"},
     "... 每题一条：learner_response=学生答案, result=判分 ..."
   ],
   "progress_measure":"1",
   "score":{"scaled":"100","raw":"10"},
   "session_time":0,"total_time":61,"mode":"normal","success_status":"unknown"
 },
 "adl":{},
 "cci":{"service":{"dictionary":{…},"new_words":[],"notes":[],"writing_marking":[],"record":{"files":[]},"upload":{"files":[]},"play":{"offline_media_id":"9999"},"ai":{…},"device":{…}},
        "retry_count":"0","submit_time":"1788835269035"}}
```

其后追加：`[INTERACTIONINFO]0[]false[]false[]fundamental[]correct$$1[]false[]false[]enhanced[]correct$$…`（`$$` 分隔的交互摘要行）。

实测响应：

```json
{"ret":0,"info":"true","lasttime":"2026/12/23 17:04:12"}
```

### 4.3 退出/完成度记录

```
POST https://welearn.sflep.com/Ajax/SCO.aspx?uid=<uid>   (async:false)
action=savescoinfo160928&cid=294&scoid=ITEM-…&uid=…&progress=<0..1>&crate=<score>&tid=-1
&status=<success_status>&cstatus=<completion_status>&trycount=<n>&endcaltime=<t>&nocache=<rand>
```

响应 `ret=0` 且 `isAutoCommit=="true"` 时父页面再触发一次 `Commit("")`（即 §4.2）。

---

## 附录 A：本次捕获到的端点清单（welearn.sflep.com）

```
/ajax/authCourse.aspx   ?action=grecentc                      # 书本(我的课程)列表
/ajax/StudyStat.aspx    ?action=courseunits&cid&uid           # 单元列表
/ajax/task.aspx         ?action=gettasklist&cid&classid&uid&s&pi   # 作业/打卡任务
/ajax/authInfo.aspx     ?action=gca|gcm&classid               # 通知/消息
/ajax/Info.aspx         ?action=gslc&courseid&classid         # 班级努力榜等
/Ajax/SCO.aspx?uid=     ?action=getscoinfo_v|keepsco…|setscoinfo|setccidata|setnewword|setadldata|savescoinfo160928|getScoShowAI|submitessay|submittranslation|…
/student/course_info.aspx?cid=                # 目录(服务端渲染, 单元+任务 guid)
/student/StudyCourse.aspx?cid&classid&sco=    # 练习页壳(iframe 课件)
/course/coursecategory.aspx | /course/courselist.aspx | /course/searchtag.aspx?tid=   # 书本浏览/检索
/index.aspx | /student/index.aspx             # 门户 / 我的课程
/script/lms.js                                # SCORM API 适配器(LMS 类)
```

centercourseware.sflep.com（静态课件）：

```
/<book-dir>/index.html#/<unit>/<section>        # 课件路由
/<book-dir>/data/<unit>/<section>.html          # 题目/教学内容
/<book-dir>/data/<unit>/Track%20<unit>-<n>-<x>.html   # Track 原文
/<book-dir>/data/<unit>/<media>.mp3             # 音频(206)
/<book-dir>/res/script/main.js | res/css/*.css  # 课件应用
```

## 附录 B：复现方法

1. 启动 Chrome（保留登录态需复用真实 profile；Chrome ≥136 要求调试端口必须配非默认 `--user-data-dir`）：
   `chrome --user-data-dir=/tmp/chrome-prof --remote-debugging-port=9222`
   （`/tmp/chrome-prof/Default`、`Local State` 符号链接到 `~/.config/google-chrome/` 下同名项）
2. CDP：`http://127.0.0.1:9222/json` 取 page target → WebSocket → `Network.enable` 捕获
   `requestWillBeSent`(url/method/postData) + `loadingFinished` + `Network.getResponseBody`。
3. 页面驱动：`Runtime.evaluate`（如 `getTask()`、`API_1484_11.Commit("")`、读 `document.scripts` 内联脚本）。
4. 坑：① JS 模态框（`alert/confirm`）会阻塞渲染进程主线程，使所有 CDP 命令超时——用
   `Page.handleJavaScriptDialog` 清除；② 父页面多处 `$.ajax({async:false})`，重复打开同一 SCO 标签页可能把主线程挂死；③ 关掉最后一个标签页 Chrome 会直接退出。
5. 本仓库临时脚本：`/tmp/cdp_cap.js`（网络捕获守护）、`/tmp/cdp_eval.js`（一次性求值）、`/tmp/cdp_eval_frame.js`（指定 frame 上下文求值）、`/tmp/cdp_reset.js`（浏览器级开关标签页）。