# 教务会话凭据提取器（Chrome → 本地）

对应程序：`scripts/sysu_credential_bridge.py`（纯 Python 标准库，无额外依赖）。

## 它做什么

`SysuCourseSelectionClient`（`scripts/sysu_course_selection_api.py`）要求调用方显式传入
当前**已登录教务会话**的 `cookies` 和 `headers`。本提取器负责从**本机 Chrome** 中把这些
会话参数取出来，供后续操作（查询已选课程、查看可选课程、选课/退课）使用：

1. 通过 Chrome DevTools 协议（CDP）读取 **127.0.0.1:9222** 上浏览器的页面目标；
2. 用 `Network.getAllCookies`（失败则回退 `Storage.getCookies`）取回目标域 Cookie
   （**包含 HttpOnly**，这是页面脚本拿不到的）；
3. 在目标站点页面里发起一次与页面同源的 GET 探测（等价于页面自己的
   `selectCourseInfo` 请求），从而：
   - 确认会话仍有效（返回 `code=200` 即有效）；
   - 从网络事件中捕获页面实际使用的请求头（User-Agent / Referer / Origin /
     Accept / sec-fetch-* 等，忽略 Cookie/Host/Content-Length）；
4. 把 Cookie 与请求头组装成会话对象，驻留内存。

## 安全模型

| 事项 | 做法 |
| --- | --- |
| 凭据不出本机 | 只连接 `127.0.0.1` 上的 CDP 端口（代码强制校验回环地址，拒绝任何非回环目标）；不调用任何第三方服务、不上传任何数据 |
| 默认不落盘 | 凭据默认只存在于进程内存 |
| 落盘加密（可选） | `--persist` 用 Windows DPAPI（CryptProtectData）加密，仅当前 Windows 用户可解密；文件 ACL 收紧到当前用户 |
| 输出全程脱敏 | 日志/摘要只显示 Cookie **名称·域·路径·属性** 与请求头**名称·长度**，绝不显示值 |
| 原文导出需双开关 | `--raw` 必须同时给 `--unsafe`，且在交互终端二次确认（供本机管道使用） |
| 明确的网络边界 | 唯一会把会话用于网络请求的路径是 `--check` / `verify`：只把请求发往站点本身（默认 jwxt.sysu.edu.cn），用于校验会话 |
| 不碰浏览器磁盘 | 不解密 Chrome 的 Cookie 数据库、不改用户数据目录，全程经浏览器自身的调试接口读取 |

注意：**会话 Cookie 等同于账号控制权**。请只在自己的机器、自己的账号上使用；
不要在有他人使用的共享机器上提取，也不要截图/粘贴 Cookie 原文到任何在线工具。

## 前提

- Windows + 已安装 Google Chrome（当前运行环境为 Chrome 152）。
- 教务站点：默认 `https://jwxt.sysu.edu.cn/`（可用 `--url` 覆盖其他同构站点）。
- Chrome 136 起，`--remote-debugging-port` 只在**默认用户数据目录**下生效，
  因此提取器重启 Chrome 时**不加** `--user-data-dir`，直接使用默认配置目录
  （登录态通常也在那里）。**重启 Chrome 会关闭当前所有 Chrome 窗口**，请先保存工作。

## 快速开始

### 1) 提取会话并保存（推荐）

```powershell
python scripts/sysu_credential_bridge.py extract --persist
```

流程（全自动，只需确认一次）：

1. 检测本机是否已有开着调试端口的 Chrome（默认端口 9222）：
   - 没有 → 提示并（确认后）关闭现有 Chrome、以 `--remote-debugging-port=9222`
     （仅监听 127.0.0.1）重启并打开教务站点；
   - 已有 → 直接复用。
2. 打开教务站点后，如果会话未登录，程序会轮询等待（默认最多 180 秒，
   `--wait-login` 可调）；你在新弹出的 Chrome 里正常登录即可，检测到有效会话后自动继续。
3. 完成后打印脱敏摘要，并把会话加密保存到
   `%LOCALAPPDATA%\sysu-timetable\jwxt-session.bin`。

### 2) 用会话调用教务 API（后续操作）

```powershell
python scripts/sysu_credential_bridge.py verify
```

读取上面的加密文件，调用 `selectCourseInfo` + `selectedCourse/list`，
打印学期、选课阶段、开关状态和已选教学班数量（只读，不下单）。

### 3) 不落盘，提取后立即校验

```powershell
python scripts/sysu_credential_bridge.py extract --check
```

### 4) 查看/回忆会话概要（脱敏）

```powershell
python scripts/sysu_credential_bridge.py show
```

## 编程接口

```python
from scripts.sysu_credential_bridge import extract_session, load_persisted_session, session_to_client

# 方式 A：一次提取（可能需要交互确认重启 Chrome）
session = extract_session()      # 等价于 CLI 的 extract
client = session_to_client(session)

# 方式 B：读取之前保存（extract --persist）的会话
session = load_persisted_session()
client = session_to_client(session)

context = client.get_selection_context()
selected = client.list_selected()
print(context["semesterYear"], len(selected.rows))
```

常用函数：

| 函数 | 说明 |
| --- | --- |
| `extract_session(...)` | 从 Chrome 提取会话（内存中），参数：port/url/api_path/wait_login/relaunch 等 |
| `capture_session(...)` | 底层提取：定位/创建标签页 → 收集 Cookie → 探测请求头与登录态 |
| `save_persisted_session(session[, path])` | DPAPI 加密保存到本机文件 |
| `load_persisted_session([path])` | 读取加密会话文件（仅创建者用户可读） |
| `session_to_client(session)` | 构造 `SysuCourseSelectionClient`（后续操作入口） |
| `verify_with_api(session)` | 只读校验会话并打印学期/阶段/已选数量 |
| `ChromeSession` / `redacted_summary()` | 会话对象 / 脱敏摘要 |

## 数据流（全部在本机）

```
[Chrome（默认配置目录，已登录教务站点）]
        │  CDP ws://127.0.0.1:9222（仅回环）
        ▼
[sysu_credential_bridge.py]   ← 内存中的 cookies/headers（默认不落盘）
        │
        ├─ --persist → %LOCALAPPDATA%\sysu-timetable\jwxt-session.bin
        │              （DPAPI 加密 + 当前用户 ACL）
        ├─ session_to_client() → SysuCourseSelectionClient
        │              （仅在你运行它时，才向 jwxt.sysu.edu.cn 发请求）
        └─ --raw --unsafe → 打印原文（需终端二次确认）
```

## 参数速查

| 参数 | 说明 |
| --- | --- |
| `--port N` | CDP 端口，默认 9222（仅回环地址） |
| `--url` | 目标站点，默认 `https://jwxt.sysu.edu.cn/` |
| `--api-path` | 探测用的 API 路径，默认页面 `selectCourseInfo` |
| `--wait-login N` | 等待手动登录秒数（0 = 不等待，默认 180） |
| `--no-wait` | 只探测一次即返回 |
| `--no-relaunch` | 不自动重启 Chrome（要求已手动开启调试端口） |
| `--yes` | 跳过“关闭/重启 Chrome”确认 |
| `--persist [FILE]` | 加密保存会话（可指定文件路径） |
| `--check` | 提取后用教务 API 只读校验 |
| `--raw` `--unsafe` | 打印凭据原文（双开关 + 交互确认，谨慎使用） |

### 不想要自动重启 Chrome？

用 `--no-relaunch` 手动准备：

```powershell
# 1) 完全退出 Chrome（任务栏右键退出，确保进程结束）
# 2) 用默认配置目录重新打开（不要带 --user-data-dir）：
Start-Process "C:\Program Files\Google\Chrome\Application\chrome.exe" `
  -ArgumentList "--remote-debugging-port=9222","--remote-debugging-address=127.0.0.1","https://jwxt.sysu.edu.cn/"
# 3) 登录后运行：
python scripts/sysu_credential_bridge.py extract --no-relaunch --persist
```

## 常见问题

- **“没有找到 jwxt.sysu.edu.cn 的标签页”**：Chrome 没开调试端口或没有对应标签页；
  用自动重启流程，或先在 Chrome 中打开教务站点。
- **“等待登录超时”**：登录页打开后正常登录完成即可；若站点要求服务器验证
  （验证码/短信），在 Chrome 中完成后会自动继续。
- **端口被占用**：换 `--port 9223` 并让 Chrome 以该端口启动。
- **多配置文件/Edge**：本工具只读取“默认配置目录”的 Chrome；其他浏览器或工作 Profile
  登录态不在其中。请用需要提取的登录态对应的 Chrome 默认配置。
- **提取后马上遇到登录页**：说明会话本身已过期（或学校侧对非页面请求头的校验更严），
  到 Chrome 里重新登录一次再提取即可。
- **我想把凭据交给其他程序**：优先用 DPAPI 文件 + `load_persisted_session()`（本机内传递）；
  避免把 Cookie 文本发到聊天工具、云盘等任何“互联网或多人可见”的场所。

## 自测

```powershell
python tests/test_credential_bridge.py
```

测试用假 CDP 服务器全程在本机回环上运行，不接触真实 Chrome、真实站点；
覆盖握手/掩码/分片/ping-pong/大消息/错误握手、域过滤、请求头白名单、
探测解析、脱敏、DPAPI 加密往返（密文不含明文）与完整提取流程。
