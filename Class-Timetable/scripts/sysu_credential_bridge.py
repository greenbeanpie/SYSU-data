#!/usr/bin/env python3
"""从本机 Chrome 已登录的中大教务会话中提取登录凭据（Cookie + 请求头）。

用途
----
配合 scripts/sysu_course_selection_api.py 使用：先把本工具提取到的会话凭据
交给 SysuCourseSelectionClient，再进行查询已选课程、查看可选课程等后续操作。
本工具只负责"提取"，不登录、不生成令牌、不代替用户下单。

安全边界（务必阅读）
--------------------
1. 凭据不出本机：本工具只连接 127.0.0.1 上的 Chrome DevTools 端口（CDP），
   不向任何第三方发送凭据，不调用任何在线服务，不上传任何数据。
2. 凭据默认只驻留内存：只有显式使用 --persist 才会写入本机文件；写入使用
   Windows DPAPI（CryptProtectData）加密，只有当前 Windows 登录用户能解密，
   并把文件 ACL 收紧到当前用户。
3. 全程隐去敏感值：日志、摘要、状态输出只显示 Cookie 名称/域/路径和请求头
   名称/长度，绝不打印 Cookie 值或请求头值。需要导出原文时必须同时给出
   --raw 与 --unsafe，并在交互式终端二次确认。
4. 唯一会把会话用于网络请求的路径是 --check / verify：它们只把请求发往
   用户指定的站点本身（默认 https://jwxt.sysu.edu.cn），用于确认会话仍然有效。

适用限制
--------
* 仅支持 Chrome（Windows 下自动探测安装路径并支持自动重启启动调试端口）。
* Chrome 136 起：--remote-debugging-port 只在"默认用户数据目录"下生效，
  因此本工具重启 Chrome 时不传 --user-data-dir，依附于用户默认配置目录
  （登录态通常也保存在那里）。
* 重启 Chrome 会关闭当前所有 Chrome 窗口，请先保存工作。

命令行示例
----------
    # 提取会话并保存为 DPAPI 加密文件
    python scripts/sysu_credential_bridge.py extract --persist

    # 用已保存的会话对教务 API 做一次"查询已选课程"验证
    python scripts/sysu_credential_bridge.py verify

    # 提取后立即用教务 API 校验（不持久化）
    python scripts/sysu_credential_bridge.py extract --check

编程接口
--------
    from scripts.sysu_credential_bridge import extract_session, save_persisted_session
    session = extract_session()                # 或 load_persisted_session()
    client = session_to_client(session)        # 得到 SysuCourseSelectionClient
    print(client.get_selection_context()["semesterYear"])

本文件只依赖 Python 标准库；只有 --check / verify / session_to_client
在实际用到时才 import requests 与同目录的 sysu_course_selection_api.py。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import queue
import socket
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional
from urllib.parse import urlparse

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

DEFAULT_SITE = "https://jwxt.sysu.edu.cn/"
DEFAULT_API_PATH = "/jwxt/choose-course-front-server/classCourseInfo/selectCourseInfo"
DEFAULT_PORT = 9222
DEFAULT_CDP_HOST = "127.0.0.1"          # 只允许回环地址，绝不解析域名
DEFAULT_STORE_DIR_ENV = "LOCALAPPDATA"  # Windows 下的默认存储目录
STORE_MAGIC_ENCRYPTED = b"SYSU-SESSION\x01"
STORE_MAGIC_PLAIN = b"SYSU-SESSION\x02"
DPAPI_ENTROPY = b"sysu-timetable/credential-bridge/v1"
DPAPI_UI_FORBIDDEN = 0x01

# 从页面实际发出的请求头中挑出可复用的部分（忽略 Cookie/Host/Content-Length 等）
HEADER_WHITELIST = (
    "User-Agent", "Accept", "Accept-Language", "Referer", "Origin",
    "Sec-Fetch-Dest", "Sec-Fetch-Mode", "Sec-Fetch-Site",
    "Sec-Ch-Ua", "Sec-Ch-Ua-Mobile", "Sec-Ch-Ua-Platform",
    "X-Requested-With",
)

LOGIN_PAGE_MARKERS = ("统一身份", "login", "caslogin", "sso", "signin", "account/login")

CDP_TIMEOUT = 20.0
MAX_WS_MESSAGE = 64 * 1024 * 1024


class BridgeError(RuntimeError):
    """提取过程中的可读错误。"""


class CdpError(BridgeError):
    def __init__(self, code: Any = None, message: str = "", method: str = ""):
        self.code = code
        self.method = method
        super().__init__(message or f"CDP 调用失败{('(' + method + ')') if method else ''}")


class CdpClosedError(ConnectionError):
    """CDP WebSocket 已断开。"""


# ---------------------------------------------------------------------------
# 最小 WebSocket 客户端（RFC 6455，仅用于 CDP，客户端帧加掩码）
# ---------------------------------------------------------------------------

_OP_CONT = 0x0
_OP_TEXT = 0x1
_OP_BIN = 0x2
_OP_CLOSE = 0x8
_OP_PING = 0x9
_OP_PONG = 0xA
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_CLOSED = object()


def _ws_encode_frame(opcode: int, payload: bytes) -> bytes:
    """构造客户端帧（RFC 6455 要求客户端帧必须掩码）。"""
    header = bytearray()
    header.append(0x80 | opcode)
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header += struct.pack(">H", length)
    else:
        header.append(0x80 | 127)
        header += struct.pack(">Q", length)
    mask = os.urandom(4)
    header += mask
    masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
    return bytes(header) + masked


def _ws_decode_frame(data: bytes, offset: int = 0):
    """解析一帧，返回 (opcode, fin, payload, 下一帧偏移)。"""
    if len(data) - offset < 2:
        raise ValueError("帧头不完整")
    b0 = data[offset]
    b1 = data[offset + 1]
    fin = bool(b0 & 0x80)
    if b0 & 0x70:
        raise ValueError("不支持的 RSV 位（未协商扩展）")
    opcode = b0 & 0x0F
    masked = bool(b1 & 0x80)
    length = b1 & 0x7F
    pos = offset + 2
    if length == 126:
        if len(data) - pos < 2:
            raise ValueError("扩展长度不完整")
        length = struct.unpack(">H", data[pos:pos + 2])[0]
        pos += 2
    elif length == 127:
        if len(data) - pos < 8:
            raise ValueError("扩展长度不完整")
        length = struct.unpack(">Q", data[pos:pos + 8])[0]
        pos += 8
    mask_key = b""
    if masked:
        if len(data) - pos < 4:
            raise ValueError("掩码键不完整")
        mask_key = data[pos:pos + 4]
        pos += 4
    end = pos + length
    if len(data) < end:
        raise ValueError("帧负载不完整")
    payload = data[pos:end]
    if masked:
        payload = bytes(byte ^ mask_key[i % 4] for i, byte in enumerate(payload))
    return opcode, fin, payload, end


class CdpChannel:
    """指向单个 CDP 目标的 WebSocket 通道（线程读入 + 事件暂存）。

    说明：reader 线程把收到的消息放入队列；call() 在队列上等待自己的 id，
    期间到达的事件会被暂存，可通过 drain_events() 取走。
    """

    def __init__(self, ws_url: str, *, timeout: float = CDP_TIMEOUT):
        if not isinstance(ws_url, str) or not ws_url.lower().startswith(("ws://", "wss://")):
            raise ValueError(f"无效的 CDP WebSocket 地址: {ws_url!r}")
        parsed = urlparse(ws_url)
        host = parsed.hostname or ""
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise BridgeError(
                f"拒绝连接非回环地址的 CDP 端点: {host!r}（只允许本机 127.0.0.1）"
            )
        self.host = host
        self.port = parsed.port or 80
        self.path = parsed.path or "/"
        self.timeout = timeout
        self._sock = socket.create_connection((self.host, self.port), timeout=timeout)
        self._sock.settimeout(None)
        self._send_lock = threading.Lock()
        self._msg_queue: "queue.Queue[Any]" = queue.Queue()
        self._events: list[dict[str, Any]] = []
        self._events_lock = threading.Lock()
        self._next_id = 0
        self._id_lock = threading.Lock()
        self._closed = False
        self._thread = threading.Thread(target=self._reader_loop, daemon=True,
                                        name="cdp-reader")
        self._handshake()
        self._thread.start()

    # -- 握手与帧收发 ----------------------------------------------------

    def _handshake(self) -> None:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {self.path} HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        self._sock.sendall(request.encode("ascii"))
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise BridgeError("CDP WebSocket 握手失败：连接被关闭")
            head += chunk
            if len(head) > 65536:
                raise BridgeError("CDP WebSocket 握手响应异常")
        status_line, _, rest = head.partition(b"\r\n")
        if b" 101 " not in status_line:
            raise BridgeError(f"CDP WebSocket 握手失败：{status_line.decode('latin-1', 'replace')}")
        headers = {}
        for line in rest.split(b"\r\n"):
            if b":" in line:
                k, _, v = line.partition(b":")
                headers[k.strip().lower().decode("ascii", "replace")] = v.strip()
        expect = base64.b64encode(
            hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        if headers.get("sec-websocket-accept", b"").decode("ascii", "replace") not in (expect, ""):
            raise BridgeError("CDP WebSocket 握手校验失败（Sec-WebSocket-Accept 不匹配）")

    def _read_exact(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                raise CdpClosedError("CDP 连接被对端关闭")
            buf += chunk
        return buf

    def _read_frame(self):
        b0, b1 = self._read_exact(2)
        fin = bool(b0 & 0x80)
        if b0 & 0x70:
            raise BridgeError("CDP 帧带未协商的 RSV 位")
        opcode = b0 & 0x0F
        masked = bool(b1 & 0x80)
        length = b1 & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._read_exact(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._read_exact(8))[0]
        if length > MAX_WS_MESSAGE:
            raise BridgeError(f"CDP 消息过大（{length} 字节），拒绝处理")
        mask_key = self._read_exact(4) if masked else b""
        payload = self._read_exact(length)
        if masked:
            payload = bytes(byte ^ mask_key[i % 4] for i, byte in enumerate(payload))
        return opcode, fin, payload

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        with self._send_lock:
            self._sock.sendall(_ws_encode_frame(opcode, payload))

    def _reader_loop(self) -> None:
        current_op: Optional[int] = None
        fragments = bytearray()
        try:
            while True:
                opcode, fin, payload = self._read_frame()
                if opcode == _OP_CLOSE:
                    self._msg_queue.put(_CLOSED)
                    return
                if opcode == _OP_PING:
                    self._send_frame(_OP_PONG, payload)
                    continue
                if opcode == _OP_PONG:
                    continue
                if opcode in (_OP_TEXT, _OP_BIN):
                    if fin:
                        self._msg_queue.put((opcode, payload))
                    else:
                        current_op = opcode
                        fragments = bytearray(payload)
                elif opcode == _OP_CONT and current_op is not None:
                    fragments += payload
                    if fin:
                        self._msg_queue.put((current_op, bytes(fragments)))
                        current_op = None
                        fragments = bytearray()
        except Exception:
            try:
                self._msg_queue.put(_CLOSED)
            except Exception:
                pass

    # -- 调用与事件 ------------------------------------------------------

    def call(self, method: str, params: Optional[dict[str, Any]] = None,
             timeout: Optional[float] = None) -> Any:
        with self._id_lock:
            self._next_id += 1
            mid = self._next_id
        request = json.dumps({"id": mid, "method": method, "params": params or {}})
        try:
            self._send_frame(_OP_TEXT, request.encode("utf-8"))
        except OSError as exc:
            raise CdpClosedError(f"CDP 发送失败: {exc}") from exc
        deadline = time.monotonic() + (timeout or self.timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CdpError(message=f"CDP 调用超时: {method}", method=method)
            try:
                item = self._msg_queue.get(timeout=remaining)
            except queue.Empty:
                raise CdpError(message=f"CDP 调用超时: {method}", method=method)
            if item is _CLOSED:
                raise CdpClosedError("CDP 连接已关闭")
            opcode, data = item
            if opcode == _OP_TEXT:
                try:
                    message = json.loads(data.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if not isinstance(message, dict):
                    continue
                if message.get("id") == mid:
                    if "error" in message:
                        err = message["error"]
                        raise CdpError(code=err.get("code", -1),
                                       message=err.get("message", "未知错误"),
                                       method=method)
                    return message.get("result")
                with self._events_lock:
                    self._events.append(message)

    def drain_events(self) -> list[dict[str, Any]]:
        with self._events_lock:
            events, self._events = self._events, []
        return events

    def close(self) -> None:
        try:
            self._send_frame(_OP_CLOSE, b"")
        except Exception:
            pass
        self._closed = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            self._sock.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Chrome 进程与 CDP 端点管理（全部限定 127.0.0.1）
# ---------------------------------------------------------------------------

def find_chrome_executable() -> Optional[str]:
    """按常见安装位置探测 chrome.exe；也可用环境变量 CHROME_PATH 指定。"""
    candidates = []
    env = os.environ.get("CHROME_PATH")
    if env:
        candidates.append(env)
    if os.name == "nt":
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        la = os.environ.get("LOCALAPPDATA", r"C:\Users\Default\AppData\Local")
        candidates.extend([
            os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(pf86, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(la, "Google", "Chrome", "Application", "chrome.exe"),
        ])
    else:
        for path in ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
                     "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
            candidates.append(path)
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def _http_json(url: str, timeout: float = 3.0) -> Any:
    import urllib.request
    parsed = urlparse(url)
    if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise BridgeError(f"拒绝访问非回环地址: {parsed.hostname!r}")
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def probe_cdp(port: int = DEFAULT_PORT, host: str = DEFAULT_CDP_HOST) -> Optional[dict[str, Any]]:
    """探测 http://127.0.0.1:port/json/version，返回版本信息或 None。"""
    try:
        info = _http_json(f"http://{host}:{port}/json/version", timeout=2.0)
    except Exception:
        return None
    return info if isinstance(info, dict) else None


def list_targets(port: int = DEFAULT_PORT, host: str = DEFAULT_CDP_HOST) -> list[dict[str, Any]]:
    try:
        targets = _http_json(f"http://{host}:{port}/json/list", timeout=5.0)
    except Exception as exc:
        raise BridgeError(f"读取 Chrome 标签页列表失败: {exc}") from exc
    return [t for t in targets if isinstance(t, dict)]


def is_chrome_running() -> bool:
    if os.name == "nt":
        try:
            out = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq chrome.exe"],
                capture_output=True, text=True, timeout=10,
            ).stdout
            return "chrome.exe" in out.lower()
        except Exception:
            return False
    else:
        try:
            out = subprocess.run(["pgrep", "-x", "chrome"], capture_output=True,
                                 text=True, timeout=10).stdout
            return bool(out.strip())
        except Exception:
            return False


def close_chrome(wait_seconds: float = 10.0) -> None:
    """关闭当前 Chrome（先温和后强制），等待其完全退出。"""
    if not is_chrome_running():
        return
    try:
        subprocess.run(["taskkill", "/IM", "chrome.exe", "/T"],
                       capture_output=True, text=True, timeout=15)
    except Exception:
        pass
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline and is_chrome_running():
        time.sleep(0.5)
    if is_chrome_running():
        try:
            subprocess.run(["taskkill", "/IM", "chrome.exe", "/T", "/F"],
                           capture_output=True, text=True, timeout=15)
        except Exception:
            pass
        time.sleep(1.0)
        if is_chrome_running():
            raise BridgeError("无法关闭 Chrome，请手动关闭后重试。")


def launch_chrome_with_debug(exe: str, port: int, url: str) -> None:
    """重启 Chrome 并开启仅监听 127.0.0.1 的调试端口。

    注意：不传 --user-data-dir —— Chrome 136+ 只允许在默认用户目录下使用
    --remote-debugging-port，且默认目录通常就是用户登录态的所在地。
    """
    args = [
        exe,
        f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
        "--disable-features=Translate",
        url,
    ]
    try:
        subprocess.Popen(args, cwd=os.getcwd(), close_fds=True)
    except OSError as exc:
        raise BridgeError(f"启动 Chrome 失败: {exc}") from exc


def wait_for_cdp(port: int, timeout: float = 30.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        info = probe_cdp(port)
        if info:
            return info
        time.sleep(0.5)
    raise BridgeError(f"等待 Chrome 调试端口 {port} 就绪超时。")


# ---------------------------------------------------------------------------
# 会话模型（全部输出路径均脱敏）
# ---------------------------------------------------------------------------

@dataclass
class ChromeSession:
    site_base: str
    api_url: str
    captured_at: str
    browser_version: str
    source: dict[str, Any]
    cookies: dict[str, str] = field(default_factory=dict)
    cookie_meta: dict[str, dict[str, Any]] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    probe: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """完整序列化（含敏感值，仅用于本地 DPAPI 加密或显式导出）。"""
        return {
            "version": 1,
            "site_base": self.site_base,
            "api_url": self.api_url,
            "captured_at": self.captured_at,
            "browser_version": self.browser_version,
            "source": self.source,
            "probe": self.probe,
            "cookies": self.cookies,
            "cookie_meta": self.cookie_meta,
            "headers": self.headers,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChromeSession":
        return cls(
            site_base=data.get("site_base", ""),
            api_url=data.get("api_url", ""),
            captured_at=data.get("captured_at", ""),
            browser_version=data.get("browser_version", ""),
            source=data.get("source", {}) or {},
            cookies=dict(data.get("cookies", {}) or {}),
            cookie_meta=dict(data.get("cookie_meta", {}) or {}),
            headers=dict(data.get("headers", {}) or {}),
            probe=dict(data.get("probe", {}) or {}),
        )

    def redacted_summary(self) -> dict[str, Any]:
        """脱敏摘要：不含任何 Cookie 值或请求头值。"""
        cookies = []
        for name, meta in sorted(self.cookie_meta.items()):
            flags = []
            if meta.get("http_only"):
                flags.append("HttpOnly")
            if meta.get("secure"):
                flags.append("Secure")
            if meta.get("same_site"):
                flags.append(str(meta["same_site"]))
            cookies.append({
                "name": name,
                "domain": meta.get("domain", ""),
                "path": meta.get("path", ""),
                "flags": "/".join(flags),
            })
        headers = [
            {"name": name, "length": len(value) if value else 0}
            for name, value in sorted(self.headers.items())
        ]
        return {
            "site_base": self.site_base,
            "api_url": self.api_url,
            "captured_at": self.captured_at,
            "browser_version": self.browser_version,
            "source": self.source,
            "probe": {k: v for k, v in self.probe.items() if k != "body_head" or not v},
            "cookie_count": len(self.cookies),
            "cookies": cookies,
            "header_count": len(self.headers),
            "headers": headers,
        }


def display_summary(session: ChromeSession) -> str:
    """打印脱敏摘要文本（不含敏感值）。"""
    summary = session.redacted_summary()
    lines = ["会话概要（已隐去 Cookie 值与请求头值）",
             f"  站点:\t{summary['site_base']}",
             f"  捕获时间:\t{summary['captured_at']}",
             f"  Chrome:\t{summary['browser_version']}（来自 {summary['source']}）"]
    probe = summary["probe"]
    if probe:
        mode = probe.get("mode")
        if mode == "ok":
            lines.append(f"  会话探测:\t有效（HTTP {probe.get('http_status')}，"
                         f"业务 code={probe.get('business_code')}，"
                         f"学期 {probe.get('semester') or '未知'}，"
                         f"阶段 {probe.get('stage') or '未知'}）")
        else:
            lines.append(f"  会话探测:\t{mode}（HTTP {probe.get('http_status')}，"
                         f"{probe.get('error') or probe.get('body_head') or ''}）")
    lines.append(f"  Cookies:\t{summary['cookie_count']} 个")
    if summary["cookies"]:
        lines.append("    名称 | 域 | 路径 | 属性")
        for item in summary["cookies"]:
            lines.append(f"    {item['name']} | {item['domain']} | {item['path']} | {item['flags']}")
    lines.append(f"  Headers:\t{summary['header_count']} 个（仅名称/长度）")
    for item in summary["headers"]:
        lines.append(f"    {item['name']}（{item['length']} 字符）")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 会话探测与提取
# ---------------------------------------------------------------------------

def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def pick_target(targets: list[dict[str, Any]], site_host: str) -> Optional[dict[str, Any]]:
    """挑选页面地址正好位于站点主域（或其子域）的标签页。"""
    pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
    for page in pages:
        h = host_of(page.get("url", ""))
        if h == site_host or h.endswith("." + site_host):
            return page
    return None


def cookie_domain_allowed(domain: str, site_host: str, include_parent: bool = True) -> bool:
    """Cookie 是否会被发送到 site_host：与站点同域，或是其祖先域（如 .sysu.edu.cn）。"""
    d = (domain or "").lstrip(".").lower()
    if not d:
        return False
    if d == site_host:
        return True
    # 祖先域 Cookie（如 sysu.edu.cn / edu.cn）会被站点请求携带；兄弟子域（如
    # sso.sysu.edu.cn）不会，因此不收集。
    return include_parent and site_host.endswith("." + d)


def collect_cookies(ws: CdpChannel, site_host: str, *, include_parent: bool = True,
                    max_count: int = 5000) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    """通过 CDP 获取 Cookie（含 HttpOnly），过滤出站点相关域。"""
    raw: list[dict[str, Any]]
    try:
        result = ws.call("Network.getAllCookies", timeout=15)
        raw = result.get("cookies", []) if isinstance(result, dict) else []
        method = "Network.getAllCookies"
        if not raw:
            result = ws.call("Storage.getCookies", timeout=15)
            raw = result.get("cookies", []) if isinstance(result, dict) else []
            method = "Storage.getCookies"
    except CdpError as exc:
        method = "Storage.getCookies"
        result = ws.call("Storage.getCookies", timeout=15)
        raw = result.get("cookies", []) if isinstance(result, dict) else []

    cookies: dict[str, str] = {}
    meta: dict[str, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        domain = str(item.get("domain", ""))
        if not cookie_domain_allowed(domain, site_host, include_parent):
            continue
        name = str(item.get("name", ""))
        value = str(item.get("value", ""))
        if not name:
            continue
        if len(cookies) >= max_count:
            break
        cookies[name] = value
        meta[name] = {
            "domain": domain,
            "path": str(item.get("path", "/")),
            "http_only": bool(item.get("httpOnly")),
            "secure": bool(item.get("secure")),
            "same_site": item.get("sameSite", ""),
            "expires": item.get("expires"),
            "session": bool(item.get("session", False)),
        }
    if not cookies:
        raise BridgeError(
            f"没有找到 {site_host!r} 相关 Cookie。请在 Chrome 中打开并登录该站点后重试。"
        )
    return cookies, meta


PROBE_JS = """(async () => {
  try {
    const r = await fetch(%(url)r, {
      method: "GET", credentials: "same-origin", cache: "no-store",
      headers: { "Accept": "application/json" }
    });
    const text = await r.text();
    return { httpStatus: r.status, body: text.slice(0, 262144) };
  } catch (e) {
    return { error: String(e && e.message || e) };
  }
})()"""


def run_probe(ws: CdpChannel, api_url: str) -> dict[str, Any]:
    """在页面上下文发起一次 GET（同源、带 Cookie），并抓取请求头。"""
    expression = PROBE_JS % {"url": api_url}
    try:
        result = ws.call(
            "Runtime.evaluate",
            {"expression": expression, "awaitPromise": True, "returnByValue": True,
             "userGesture": True},
            timeout=40,
        )
    except (CdpError, CdpClosedError) as exc:
        return {"mode": "unreachable", "http_status": None, "error": str(exc)}
    events = ws.drain_events()
    value = result.get("result", {}).get("value", {}) if isinstance(result, dict) else {}
    headers = extract_probe_headers(events, api_url)
    return eval_probe_result(value, headers)


def eval_probe_result(value: Any, headers: Optional[dict[str, str]] = None) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {"mode": "unreachable", "http_status": None,
                "error": f"页面返回异常: {value!r}"}
    if value.get("error"):
        return {"mode": "unreachable", "http_status": None, "error": str(value["error"])}
    body = str(value.get("body", ""))
    probe: dict[str, Any] = {
        "mode": "unknown",
        "http_status": value.get("httpStatus"),
        "body_head": body[:200],
        "headers": headers or {},
    }
    text = body.lstrip("\ufeff")
    parsed = None
    try:
        parsed = json.loads(text) if text.startswith("{") else None
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        code = str(parsed.get("code", ""))
        data = parsed.get("data")
        probe["business_code"] = code
        if code == "200" and isinstance(data, dict):
            probe["mode"] = "ok"
            probe["semester"] = data.get("semesterYear")
            probe["stage"] = data.get("electiveCourseStageName")
        else:
            probe["mode"] = "rejected"
            probe["error"] = str(parsed.get("message", "") or f"业务 code={code}")
    else:
        lowered = text[:2000].lower()
        if any(marker in lowered for marker in LOGIN_PAGE_MARKERS):
            probe["mode"] = "unauthorized"
            probe["error"] = "尚未登录或会话已失效，页面跳转到了登录入口"
        else:
            probe["mode"] = "unknown"
            probe["error"] = "响应不是预期 JSON，可能是登录页或网关页"
    return probe


def extract_probe_headers(events: list[dict[str, Any]], api_url: str) -> dict[str, str]:
    """从 Network 事件中找到探测请求，按白名单提取可复用请求头。"""
    for event in events:
        if event.get("method") != "Network.requestWillBeSent":
            continue
        params = event.get("params") or {}
        request = params.get("request") or {}
        if str(request.get("url", "")).split("?")[0] != api_url.split("?")[0]:
            continue
        raw = request.get("headers") or {}
        curated: dict[str, str] = {}
        for canonical in HEADER_WHITELIST:
            for key, value in raw.items():
                if str(key).lower() == canonical.lower() and value:
                    curated[canonical] = str(value)
                    break
        return curated
    return {}


def create_target_tab(port: int, url: str) -> dict[str, Any]:
    """用浏览器级 CDP 打开新标签页，并按 targetId 等待其出现。"""
    info = probe_cdp(port)
    if not info:
        raise BridgeError(f"Chrome 调试端口 {port} 没有响应。")
    target_id: Optional[str] = None
    ws_url = info.get("webSocketDebuggerUrl")
    ws = CdpChannel(ws_url) if ws_url else None
    try:
        if ws:
            result = ws.call("Target.createTarget", {"url": url, "newWindow": False},
                             timeout=10)
            if isinstance(result, dict):
                target_id = str(result.get("targetId") or "")
    except Exception:
        pass
    finally:
        if ws:
            ws.close()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        targets = list_targets(port)
        if target_id:
            tab = next((t for t in targets if str(t.get("id", "")) == target_id), None)
            if tab:
                return tab
        tab = pick_target(targets, host_of(url))
        if tab:
            return tab
        time.sleep(0.5)
    raise BridgeError("未能打开并找到目标站点标签页。")


def capture_session(port: int, site_base: str, api_path: str, *,
                    wait_login: float = 180.0, create_if_missing: bool = True,
                    poll_interval: float = 3.0,
                    should_stop: Optional["Callable[[], bool]"] = None) -> ChromeSession:
    """提取会话：找到/创建标签页 -> 收集 Cookie（含 HttpOnly）-> 探测登录态与请求头。

    全程只与 127.0.0.1 上的 Chrome 调试端口通信；返回前关闭 CDP 连接。
    should_stop：可选的取消回调，在登录等待轮询处检查；返回 True 时抛
    BridgeError("已取消")。GUI 取消按钮即用此参数。
    """
    api_url = site_base.rstrip("/") + api_path
    site_host = host_of(site_base)
    version = probe_cdp(port)
    if not version:
        raise BridgeError("Chrome 没有开启调试端口。")
    browser_version = str(version.get("Browser", "unknown"))
    last_tab: Optional[dict[str, Any]] = None
    channel: Optional[CdpChannel] = None
    deadline = None if wait_login <= 0 else time.monotonic() + wait_login
    failure: Optional[str] = None

    def _check_stop() -> None:
        if should_stop is not None and should_stop():
            raise BridgeError("已取消。")

    try:
        while True:
            _check_stop()
            target: Optional[dict[str, Any]] = None
            try:
                targets = list_targets(port)
                if last_tab is not None:
                    # 优先复用此前创建的标签页（即使它被重定向到登录页）
                    target = next(
                        (t for t in targets if t.get("id") == last_tab.get("id")), None
                    )
                if target is None:
                    target = pick_target(targets, site_host)
                if target is None and create_if_missing:
                    target = create_target_tab(port, site_base)
                if target is None:
                    raise BridgeError(
                        f"没有找到 {site_host!r} 的标签页。请先在 Chrome 中打开该站点。"
                    )
                if channel is None or target.get("id") != last_tab.get("id"):
                    if channel:
                        channel.close()
                    channel = CdpChannel(target["webSocketDebuggerUrl"])
                    last_tab = target

                channel.call("Network.enable", timeout=15)
                cookies, meta = collect_cookies(channel, site_host)
                probe = run_probe(channel, api_url)
                if probe.get("mode") == "ok" and probe.get("http_status") in (200, 304):
                    captured_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    session = ChromeSession(
                        site_base=site_base,
                        api_url=api_url,
                        captured_at=captured_at,
                        browser_version=browser_version,
                        source={"method": "cdp", "host": f"127.0.0.1:{port}",
                                "tab_url": str(target.get("url", ""))[:200]},
                        cookies=cookies,
                        cookie_meta=meta,
                        headers=dict(probe.get("headers") or {}),
                        probe={k: v for k, v in probe.items()
                                if k not in ("headers", "body_head")},
                    )
                    return session
                failure = probe.get("error") or f"mode={probe.get('mode')}"
            except CdpClosedError:
                if channel:
                    channel.close()
                    channel = None
                failure = "CDP 连接中断，稍后重试"

            if deadline is None:
                raise BridgeError(f"会话未能通过探测：{failure}")
            if time.monotonic() >= deadline:
                raise BridgeError(
                    f"等待登录超时（{wait_login:.0f}s），最后一次探测：{failure}"
                )
            print(f"[等待] 未检测到有效会话（{failure}），请在打开的 Chrome 页面完成登录…")
            time.sleep(poll_interval)
            _check_stop()
    finally:
        if channel:
            channel.close()


def extract_session(*, port: int = DEFAULT_PORT, site: str = DEFAULT_SITE,
                     api_path: str = DEFAULT_API_PATH, relaunch: bool = True,
                     yes: bool = False, wait_login: float = 180.0,
                     should_stop: Optional["Callable[[], bool]"] = None) -> ChromeSession:
    """编程接口：从本机 Chrome 提取一次会话（含自动重启与登录等待）。

    与 CLI 的 extract 不同，这里不做交互提问：
    - 已有调试端口 → 直接提取；
    - 没有调试端口且 relaunch=True：若 Chrome 正在运行，需要 yes=True 才会
      自动关闭并重启；否则抛出 BridgeError，提示先手动退出 Chrome；
    - 没有调试端口且 relaunch=False：抛出 BridgeError，给出手动启动步骤。
    """
    if probe_cdp(port) is None:
        if not relaunch:
            raise BridgeError(
                "Chrome 没有开启调试端口。请先手动启动：\n"
                f"  chrome --remote-debugging-port={port} --remote-debugging-address=127.0.0.1 {site}\n"
                "（或使用 relaunch=True 让本函数自动重启 Chrome）"
            )
        exe = find_chrome_executable()
        if not exe:
            raise BridgeError("未找到 chrome.exe。请安装 Chrome，或设置 CHROME_PATH。")
        if is_chrome_running():
            if not yes:
                raise BridgeError(
                    "检测到 Chrome 正在运行。为避免丢失未保存内容，本函数不会自动关闭；"
                    "请先手动退出 Chrome 后重试，或调用时传入 yes=True。"
                )
            close_chrome()
        launch_chrome_with_debug(exe, port, site)
        wait_for_cdp(port)
    return capture_session(port, site, api_path, wait_login=wait_login,
                           should_stop=should_stop)

# ---------------------------------------------------------------------------
# 本地加密持久化（Windows DPAPI；非 Windows 降级为 0600 文件）
# ---------------------------------------------------------------------------

def _dpapi_protect(data: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]

    def blob(value: bytes) -> tuple[DATA_BLOB, Any]:
        buf = ctypes.create_string_buffer(value, len(value))
        return DATA_BLOB(len(value), ctypes.cast(buf, ctypes.c_void_p)), buf

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(DATA_BLOB), wintypes.LPWSTR, ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_blob, _ = blob(data)
    ent_blob, _ = blob(DPAPI_ENTROPY)
    out_blob = DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob), None, ctypes.byref(ent_blob), None, None,
        DPAPI_UI_FORBIDDEN, ctypes.byref(out_blob))
    if not ok:
        raise BridgeError(
            f"CryptProtectData 失败（错误码 {ctypes.GetLastError()}），无法加密会话文件。"
        )
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(data: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]

    def blob(value: bytes) -> tuple[DATA_BLOB, Any]:
        buf = ctypes.create_string_buffer(value, len(value))
        return DATA_BLOB(len(value), ctypes.cast(buf, ctypes.c_void_p)), buf

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(DATA_BLOB), ctypes.c_void_p, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_blob, _ = blob(data)
    ent_blob, _ = blob(DPAPI_ENTROPY)
    out_blob = DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, ctypes.byref(ent_blob), None, None,
        DPAPI_UI_FORBIDDEN, ctypes.byref(out_blob))
    if not ok:
        raise BridgeError(
            f"CryptUnprotectData 失败（错误码 {ctypes.GetLastError()}）："
            "无法解密会话文件（仅创建它的 Windows 用户可读？）"
        )
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def default_store_path() -> str:
    base = os.environ.get(DEFAULT_STORE_DIR_ENV) or os.environ.get("TEMP") or os.getcwd()
    return os.path.join(base, "sysu-timetable", "jwxt-session.bin")


def _write_private(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if os.name == "nt":
        tmp_path = path + ".tmp"
        with open(tmp_path, "wb") as fh:
            fh.write(data)
        subprocess.run(["icacls", tmp_path, "/inheritance:r", "/grant:r",
                        f"{os.environ.get('USERNAME', '')}:F"],
                       capture_output=True, text=True, timeout=15)
        os.replace(tmp_path, path)
    else:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)


def save_persisted_session(session: ChromeSession, path: Optional[str] = None) -> str:
    """把会话写入本地文件：Windows 用 DPAPI 加密并收紧 ACL。"""
    target = path or default_store_path()
    payload = json.dumps(session.to_dict(), ensure_ascii=False).encode("utf-8")
    if os.name == "nt":
        data = STORE_MAGIC_ENCRYPTED + _dpapi_protect(payload)
    else:
        data = STORE_MAGIC_PLAIN + payload
    try:
        _write_private(target, data)
    except OSError as exc:
        raise BridgeError(f"写入会话文件失败: {exc}") from exc
    return target


def load_persisted_session(path: Optional[str] = None) -> ChromeSession:
    target = path or default_store_path()
    try:
        with open(target, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise BridgeError(
            f"读取会话文件失败: {target}\n{exc}\n提示：请先运行 extract --persist 生成会话文件。"
        ) from exc
    if data.startswith(STORE_MAGIC_ENCRYPTED):
        if os.name != "nt":
            raise BridgeError("加密会话文件仅能在创建它的 Windows 用户下读取。")
        payload = _dpapi_unprotect(data[len(STORE_MAGIC_ENCRYPTED):])
    elif data.startswith(STORE_MAGIC_PLAIN):
        payload = data[len(STORE_MAGIC_PLAIN):]
    else:
        raise BridgeError("会话文件格式无法识别。")
    try:
        parsed = json.loads(payload.decode("utf-8"))
    except ValueError as exc:
        raise BridgeError("会话文件内容损坏。") from exc
    if not isinstance(parsed, dict):
        raise BridgeError("会话文件内容损坏。")
    return ChromeSession.from_dict(parsed)


# ---------------------------------------------------------------------------
# 与教务 API 客户端衔接（延迟导入，仅在需要时依赖 requests）
# ---------------------------------------------------------------------------

def _load_sysu_client_module():
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    try:
        import sysu_course_selection_api as api  # type: ignore
        return api
    except ImportError as exc:
        raise BridgeError(
            "未找到同目录的 sysu_course_selection_api.py（或未安装 requests）。"
        ) from exc


def session_to_client(session: ChromeSession):
    """把提取到的会话接入 SysuCourseSelectionClient，供后续操作使用。"""
    if not session.cookies:
        raise BridgeError("会话中没有 Cookie，无法构造客户端。")
    api = _load_sysu_client_module()
    return api.SysuCourseSelectionClient(
        cookies=session.cookies,
        headers=session.headers or {"Accept": "application/json"},
    )


def verify_with_api(session: ChromeSession, *, silent: bool = False) -> dict[str, Any]:
    """用会话调用教务 API 做只读校验（只向 session.api_url 所在站点发请求）。"""
    client = session_to_client(session)
    context = client.get_selection_context()
    selected = client.list_selected()
    rows = selected.rows if hasattr(selected, "rows") else []
    result = {
        "semester": context.get("semesterYear"),
        "stage": context.get("electiveCourseStageName"),
        "choose_open": context.get("chooseCourseStatus") == "1",
        "retreat_open": context.get("retreatCourseStatus") == "1",
        "selected_count": len(rows),
    }
    if not silent:
        print("教务 API 校验通过：")
        print(f"  学期: {result['semester']}")
        print(f"  阶段: {result['stage']}")
        print(f"  选课/退课开放: {result['choose_open']}/{result['retreat_open']}")
        print(f"  已选教学班: {result['selected_count']} 个")
    return result


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------

def _confirm(prompt: str, default: bool = False) -> bool:
    if not sys.stdin.isatty():
        return default
    suffix = "[Y/n]" if default else "[y/N]"
    raw = input(f"{prompt} {suffix} ").strip().lower()
    if not raw:
        return default
    return raw in ("y", "yes")


def _relaunch_chrome_with_prompt(args) -> None:
    exe = find_chrome_executable()
    if not exe:
        raise BridgeError(
            "未找到 chrome.exe。请安装 Chrome，或设置环境变量 CHROME_PATH 后重试。"
        )
    if is_chrome_running():
        if not args.yes and not _confirm(
            "检测到 Chrome 正在运行。要提取会话需要先关闭并重启 Chrome "
            "（当前所有 Chrome 窗口都会被关闭，未保存内容可能丢失）。继续？"
        ):
            raise BridgeError("已取消。按下列步骤手动启用调试端口后重试：\n"
                              f"  1) 完全退出 Chrome\n"
                              f"  2) chrome --remote-debugging-port={args.port} "
                              f"--remote-debugging-address=127.0.0.1 {args.url}\n"
                              f"  3) 重新运行本命令")
        print("[步骤] 正在关闭现有 Chrome 进程…")
        close_chrome()
    print(f"[步骤] 正在启动 Chrome（调试端口 127.0.0.1:{args.port}，仅本机可访问）…")
    launch_chrome_with_debug(exe, args.port, args.url)
    wait_for_cdp(args.port)
    print("[步骤] Chrome 调试端口已就绪。请在弹出的 Chrome 中完成登录（如尚未登录）。")


def cmd_extract(args) -> int:
    info = probe_cdp(args.port)
    if info is None:
        if args.no_relaunch:
            raise BridgeError(
                "Chrome 没有开启调试端口。请先手动启动：\n"
                f"  chrome --remote-debugging-port={args.port} "
                f"--remote-debugging-address=127.0.0.1 {args.url}\n"
                "（或使用本命令自动重启 Chrome）"
            )
        _relaunch_chrome_with_prompt(args)
    else:
        print(f"[步骤] 已连接本机 Chrome（{info.get('Browser')}）。")

    session = capture_session(
        args.port, args.url, args.api_path,
        wait_login=0 if args.no_wait else args.wait_login,
    )
    print(display_summary(session))
    if args.raw:
        if not args.unsafe:
            raise BridgeError(
                "--raw 会输出完整 Cookie 与请求头原文，必须同时指定 --unsafe "
                "才能导出（普通用途无需导出原文）。"
            )
        if not _confirm("确认把完整凭据原文打印到控制台？（仅供本机管道使用）", default=False):
            raise BridgeError("已取消原文导出。")
        print(json.dumps(session.to_dict(), ensure_ascii=False, indent=2))
    if args.persist is not None:
        path = save_persisted_session(session, args.persist if isinstance(args.persist, str) else None)
        print(f"[完成] 会话已加密保存到: {path}（仅当前 Windows 用户可解密）")
    if args.check:
        print("[校验] 正在用该会话调用教务 API…")
        verify_with_api(session)
    return 0


def cmd_show(args) -> int:
    session = load_persisted_session(args.store)
    print(display_summary(session))
    return 0


def cmd_verify(args) -> int:
    session = load_persisted_session(args.store)
    verify_with_api(session)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sysu_credential_bridge",
        description="从本机 Chrome 已登录的教务会话提取凭据（仅本机，不联网上传）。",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_extract = sub.add_parser("extract", help="从 Chrome 提取会话凭据")
    p_extract.add_argument("--port", type=int, default=DEFAULT_PORT,
                           help=f"Chrome 调试端口（默认 {DEFAULT_PORT}，仅回环地址）")
    p_extract.add_argument("--url", default=DEFAULT_SITE,
                           help=f"目标站点（默认 {DEFAULT_SITE}）")
    p_extract.add_argument("--api-path", default=DEFAULT_API_PATH,
                           help="用于探测登录态的 API 路径（默认同页面 selectCourseInfo）")
    p_extract.add_argument("--wait-login", type=float, default=180.0,
                           help="等待手动登录的最长时间（秒，0=不等待，默认 180）")
    p_extract.add_argument("--no-wait", action="store_true",
                           help="不等待登录，探测一次即返回")
    p_extract.add_argument("--no-relaunch", action="store_true",
                           help="不自动重启 Chrome，要求已手动开启调试端口")
    p_extract.add_argument("--yes", action="store_true",
                           help="跳过关闭/重启 Chrome 的确认")
    p_extract.add_argument("--persist", nargs="?", const=True, default=None,
                           help="把会话加密保存到本机文件（可用文件路径）")
    p_extract.add_argument("--check", action="store_true",
                           help="提取后用教务 API 只读校验会话")
    p_extract.add_argument("--raw", action="store_true",
                           help="把完整凭据原文打印到 stdout（危险，需 --unsafe）")
    p_extract.add_argument("--unsafe", action="store_true",
                           help="允许 --raw 原文导出")

    p_show = sub.add_parser("show", help="查看已保存会话的脱敏摘要")
    p_show.add_argument("--store", default=None, help="会话文件路径")

    p_verify = sub.add_parser("verify", help="用已保存会话调用教务 API 做只读校验")
    p_verify.add_argument("--store", default=None, help="会话文件路径")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "extract":
            return cmd_extract(args)
        if args.command == "show":
            return cmd_show(args)
        if args.command == "verify":
            return cmd_verify(args)
    except BridgeError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n[已取消]", file=sys.stderr)
        return 130
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
