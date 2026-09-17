# 中大选课客户端（PySide6）

在桌面窗口中完成“连接会话 → 浏览可选/已选课程 → 选课/退课”的本地客户端。
API 调用复用 `scripts/sysu_course_selection_api.py`，凭据获取与加密存储复用
`scripts/sysu_credential_bridge.py`；前端为 PySide6（当前版本 6.11.2，Python 3.14）。
界面以功能优先，暂不做美化。

## 启动

```powershell
# 依赖（PySide6 已装可跳过）
pip install -r requirements-gui.txt

# 方式一：包入口（推荐）
python -m scripts.sysu_course_gui

# 方式二：便捷脚本
python scripts/run_gui.py
```

## 界面与操作

### 页签 0：连接与会话

- **从 Chrome 提取会话…**：弹窗确认后，从本机 Chrome 的调试端口（仅 127.0.0.1）
  提取已登录教务会话。若 Chrome 未开调试端口，会先关闭并重启 Chrome（会关闭所有
  Chrome 窗口，请先保存工作），然后打开教务站点并等待登录（默认 180 秒，期间可点
  “取消”）。成功后自动显示学期/阶段/选退课开关，并自动加载两个课程列表。
- **读取本地保存的会话**：读取 `%LOCALAPPDATA%\sysu-timetable\jwxt-session.bin`
  （此前用“保存当前会话”或 CLI extract --persist 生成的 DPAPI 加密文件）。
- **保存当前会话（DPAPI 加密）** / **验证会话** / **忘记会话**：
  - 保存：本机加密，仅当前 Windows 用户可以解密；
  - 验证：只读调用 selectCourseInfo + 已选列表，确认会话仍有效；
  - 忘记：只清除内存中的会话，加密文件不受影响。
- 会话概要只显示 Cookie 名称/域/路径/属性与请求头名称/长度，**永不显示值**。

### 页签 1：可选课程

- 页签下拉 = 按页面映射的（类型, 类别）：本专业·专必(1,11)、本专业·专选(1,21)、
  本专业·荣誉(1,31)、本专业·公必(1,10)、跨专业(2,21)、体育(3,30)、校级公选(4,30)、
  公必大英特殊查询(5,10)；“类别”下拉可微调。
- 列表默认每页 10 条，“加载更多”逐页追加到 total；搜索框只过滤已加载行。
- 双击行查看课程详情（教学班、名额、考试安排等）。
- “选课”按钮仅在 选课开放 时可用；点击后：
  1. 预检（check=true）；
  2. 服务端返回**字符串** → 直接显示成功文案，两列表自动刷新；
  3. 服务端返回**对象** → 弹出二次确认框，确认后提交（check=false），显示结果并刷新；
  4. code != 200 → 显示错误。

### 页签 2：已选课程

- 按页面规则读取全部已选教学班（pageNo=1，pageSize 递增），显示教学安排、考试安排、
  余量、状态与课程/学分汇总（sumCourse/sumCredit/gb/gx/zb/zx 字段）。
- “退课”按钮仅在 退课开放 时可用；确认后调用退课接口（最小请求体：clazzId + 类型 1），
  成功后刷新两列表。

## 安全边界（沿用 bridge）

1. 凭据不出本机：只连 127.0.0.1 的 Chrome 调试端口；不调用任何第三方服务。
2. 默认驻留内存；只有点击“保存当前会话”才写盘，且为 DPAPI 加密 + 当前用户 ACL。
3. 界面/日志全部脱敏，不显示 Cookie 值或请求头值。
4. 网络请求只发往 `jwxt.sysu.edu.cn`（读取/选课/退课），且全部在后台线程执行。
5. 客户端不保存凭据到 QSettings/日志/配置文件。

## 代码结构

```text
scripts/sysu_course_gui/
  formatting.py    # 课程行 -> 界面文本（纯函数，可单测）
  session_ops.py   # 会话状态机 + 课程操作（纯逻辑，可单测）
  worker.py        # TaskWorker(QThread)：串行后台任务，信号回传
  dialogs.py       # 确认/提示/错误/选课二次确认对话框
  main_window.py   # 主窗口：连接页 + 可选课程页 + 已选课程页
  app.py / __main__.py   # 入口
scripts/run_gui.py       # 便捷启动器
requirements-gui.txt     # PySide6>=6.6
```

## 测试

```powershell
python tests/test_sysu_course_gui_logic.py   # 19 项：格式化/会话/选课退课转发/脱敏
python tests/test_sysu_course_gui_smoke.py   # 4 项：离屏主窗口 + 端到端连接/选课/退课流程
python tests/test_sysu_course_selection_api_curl.py  # 10 项：curl_cffi 指纹/头序/参数序
python tests/test_credential_bridge.py       # 23 项：bridge 回归（含新增取消用例）
```

冒烟测试使用 `QT_QPA_PLATFORM=offscreen`，不显示窗口、不访问真实网络。

## 常见问题

- **“尚未连接会话”**：先到连接页提取或读取本地会话；列表按钮会随连接状态启用。
- **选课/退课按钮灰色**：对应开关未开放（见连接页的“选课开放/退课开放”）。
- **“会话可能已过期”**：到 Chrome 重新登录教务站点后重新提取。
- **“等待登录超时”**：Chrome 弹出的教务页面里完成登录，客户端会自动继续；
  也可点“取消”后重新提取。
- **“没有找到 chrome.exe”**：设置环境变量 CHROME_PATH 指向 chrome.exe，或改用
  “读取本地保存的会话”。
