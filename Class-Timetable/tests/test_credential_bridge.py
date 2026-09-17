"""sysu_credential_bridge 的单元测试。

覆盖：
1. 自研 WebSocket/CDP 客户端（握手、掩码、分片、ping/pong、大消息、异常握手）；
2. Cookie 域过滤、请求头白名单提取、探测结果解析；
3. 会话脱敏（摘要/输出不得包含任何 Cookie 值或请求头值）；
4. DPAPI 加密持久化往返（Windows 本机）与密文不泄露明文；
5. 标签页挑选、模块导入与命令行错误路径。

不与真实 Chrome / 真实教务站点交互，全部使用本地假 CDP 服务器。
运行：python tests/test_credential_bridge.py
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import sysu_credential_bridge as bridge  # noqa: E402


# ---------------------------------------------------------------------------
# 假 CDP WebSocket 服务器（本地回环，用于测试客户端）
# ---------------------------------------------------------------------------

def _server_frame(opcode: int, payload: bytes, fin: bool = True) -> bytes:
    header = bytearray()
    header.append((0x80 if fin else 0) | opcode)
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header += struct.pack(">H", length)
    else:
        header.append(127)
        header += struct.pack(">Q", length)
    return bytes(header) + payload


class FakeCdpServer:
    """每连接一个线程的假 CDP 服务器；handler(msg) -> list[dict|bytes|('frag',part)]。"""

    def __init__(self, handler=None, *, wrong_accept=False, send_ping=False):
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(4)
        self.port = self._srv.getsockname()[1]
        self.handler = handler or self._default_handler
        self.wrong_accept = wrong_accept
        self.send_ping = send_ping
        self.received: list[dict] = []
        self.raw_frames: list[bytes] = []
        self.pongs: list[bytes] = []
        self._threads: list[threading.Thread] = []
        self._stop = False
        threading.Thread(target=self._accept_loop, daemon=True).start()

    @property
    def ws_url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/devtools/page/test123"

    def _default_handler(self, msg: dict) -> list[dict]:
        return [{"id": msg.get("id"), "result": {"ok": True}}]

    def _accept_loop(self):
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return
            t = threading.Thread(target=self._serve_conn, args=(conn,), daemon=True)
            self._threads.append(t)
            t.start()

    def _serve_conn(self, conn: socket.socket):
        buf = b""
        try:
            # 握手
            while b"\r\n\r\n" not in buf:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                buf += chunk
            head, _, buf = buf.partition(b"\r\n\r\n")  # 握手后清空缓冲
            key = ""
            for line in head.split(b"\r\n")[1:]:
                if line.lower().startswith(b"sec-websocket-key:"):
                    key = line.split(b":", 1)[1].strip().decode("ascii")
                    break
            accept = base64.b64encode(
                hashlib.sha1((key + bridge._WS_GUID).encode("ascii")).digest()
            ).decode("ascii")
            if self.wrong_accept:
                accept = "AAAA" * 8  # 错误值 -> 校验失败
            response = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            ).encode("ascii")
            conn.sendall(response)
            if self.send_ping:
                conn.sendall(_server_frame(0x9, b"ping", fin=True))

            # 读客户端帧
            while True:
                while len(buf) < 2:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return
                    buf += chunk
                b0, b1 = buf[0], buf[1]
                if not (b1 & 0x80):
                    # 客户端帧必须掩码
                    self.raw_frames.append(buf[:2])
                    return
                length = b1 & 0x7F
                pos = 2
                if length == 126:
                    while len(buf) < pos + 2:
                        chunk = conn.recv(4096)
                        if not chunk:
                            return
                        buf += chunk
                    length = struct.unpack(">H", buf[pos:pos + 2])[0]
                    pos += 2
                elif length == 127:
                    while len(buf) < pos + 8:
                        chunk = conn.recv(4096)
                        if not chunk:
                            return
                        buf += chunk
                    length = struct.unpack(">Q", buf[pos:pos + 8])[0]
                    pos += 8
                while len(buf) < pos + 4 + length:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return
                    buf += chunk
                opcode = b0 & 0x0F
                mask_key = buf[pos:pos + 4]
                payload = buf[pos + 4:pos + 4 + length]
                buf = buf[pos + 4 + length:]
                # 客户端帧必须掩码，按 RFC 6455 解掩码
                payload = bytes(byte ^ mask_key[i % 4] for i, byte in enumerate(payload))
                if opcode == 0x9:
                    conn.sendall(_server_frame(0xA, payload, fin=True))
                    continue
                if opcode == 0xA:
                    self.pongs.append(payload)
                    continue
                if opcode == 0x1:
                    msg = json.loads(payload.decode("utf-8"))
                    self.received.append(msg)
                    for item in self.handler(msg) or []:
                        if isinstance(item, bytes):
                            conn.sendall(item)
                        elif isinstance(item, tuple) and item[0] == "frag":
                            chunks = item[1]
                            for i, part in enumerate(chunks):
                                fin = i == len(chunks) - 1
                                op = 0x1 if i == 0 else 0x0
                                conn.sendall(_server_frame(op, part, fin=fin))
                        else:
                            conn.sendall(_server_frame(0x1, json.dumps(item).encode("utf-8")))
                if opcode == 0x8:
                    return
        except (OSError, ValueError, ConnectionResetError):
            return
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def close(self):
        self._stop = True
        try:
            self._srv.close()
        except OSError:
            pass


def make_probe_server(api_url: str, body: str, http_status: int = 200):
    """构造一个响应 Runtime.evaluate 的假 CDP 服务器。"""
    def handler(msg: dict):
        if msg.get("method") == "Runtime.evaluate":
            event = {
                "method": "Network.requestWillBeSent",
                "params": {
                    "request": {
                        "url": api_url,
                        "headers": {
                            "User-Agent": "Mozilla/5.0 (Fake)",
                            "Accept": "application/json",
                            "Referer": "https://jwxt.sysu.edu.cn/",
                            "Cookie": "JSESSIONID=S3CR3T; foo=bar",
                            "Host": "jwxt.sysu.edu.cn",
                            "X-Requested-With": "XMLHttpRequest",
                        },
                    }
                },
            }
            value = {"httpStatus": http_status, "body": body}
            return [event, {"id": msg["id"], "result": {"result": {
                "type": "object", "value": value}}}]
        return [{"id": msg.get("id"), "result": {}}]
    return handler


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------

class TestWsClient(unittest.TestCase):
    def test_call_roundtrip_and_mask(self):
        server = FakeCdpServer()
        self.addCleanup(server.close)
        channel = bridge.CdpChannel(server.ws_url)
        self.addCleanup(channel.close)
        result = channel.call("Runtime.evaluate", {"expression": "1+1"})
        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(server.received), 1)
        self.assertEqual(server.received[0]["method"], "Runtime.evaluate")
        # 客户端帧必须带掩码位
        self.assertEqual(server.raw_frames, [])  # 若未掩码，服务端会记录后断开

    def test_id_matching_and_event_stash(self):
        api_url = "https://jwxt.sysu.edu.cn/jwxt/choose-course-front-server/classCourseInfo/selectCourseInfo"
        body = json.dumps({"code": 200, "data": {"semesterYear": "2026-1"}})
        server = FakeCdpServer(make_probe_server(api_url, body))
        self.addCleanup(server.close)
        channel = bridge.CdpChannel(server.ws_url)
        self.addCleanup(channel.close)
        channel.call("Network.enable")
        probe = bridge.run_probe(channel, api_url)
        self.assertEqual(probe["mode"], "ok")
        self.assertEqual(probe["semester"], "2026-1")
        self.assertEqual(probe["headers"]["User-Agent"], "Mozilla/5.0 (Fake)")
        self.assertNotIn("Cookie", probe["headers"])
        self.assertNotIn("Host", probe["headers"])
        self.assertEqual(probe["headers"]["X-Requested-With"], "XMLHttpRequest")

    def test_fragmented_server_message(self):
        def handler(msg):
            parts = [json.dumps({"id": msg["id"], "result": {"frag": True}}).encode("utf-8")[:7],
                     json.dumps({"id": msg["id"], "result": {"frag": True}}).encode("utf-8")[7:19],
                     json.dumps({"id": msg["id"], "result": {"frag": True}}).encode("utf-8")[19:]]
            return [("frag", parts)]

        server = FakeCdpServer(handler)
        self.addCleanup(server.close)
        channel = bridge.CdpChannel(server.ws_url)
        self.addCleanup(channel.close)
        result = channel.call("Some.method")
        self.assertEqual(result, {"frag": True})

    def test_ping_pong(self):
        server = FakeCdpServer(send_ping=True)
        self.addCleanup(server.close)
        channel = bridge.CdpChannel(server.ws_url)
        self.addCleanup(channel.close)
        channel.call("Ping.check")
        deadline = time.monotonic() + 3
        while not server.pongs and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(server.pongs, [b"ping"])

    def test_big_message(self):
        big = "x" * 200000
        def handler(msg):
            return [{"id": msg["id"], "result": {"blob": big}}]
        server = FakeCdpServer(handler)
        self.addCleanup(server.close)
        channel = bridge.CdpChannel(server.ws_url)
        self.addCleanup(channel.close)
        result = channel.call("Big.get")
        self.assertEqual(result["blob"], big)

    def test_reject_non_loopback(self):
        with self.assertRaises(bridge.BridgeError):
            bridge.CdpChannel("ws://192.168.1.5:9222/devtools/page/x")
        with self.assertRaises(bridge.BridgeError):
            bridge.CdpChannel("ws://example.com:9222/devtools/page/x")

    def test_handshake_accept_validation(self):
        server = FakeCdpServer(wrong_accept=True)
        self.addCleanup(server.close)
        with self.assertRaises(bridge.BridgeError):
            bridge.CdpChannel(server.ws_url)

    def test_encode_decode_frame(self):
        for size in (0, 1, 125, 126, 127, 65535, 65536, 200000):
            payload = os.urandom(size)
            frame = bridge._ws_encode_frame(0x2, payload)
            opcode, fin, decoded, end = bridge._ws_decode_frame(frame, 0)
            self.assertEqual(opcode, 0x2)
            self.assertTrue(fin)
            self.assertEqual(decoded, payload)
            self.assertEqual(end, len(frame))
            self.assertTrue(frame[1] & 0x80)  # 客户端帧必须掩码


class TestCookieAndHeaderLogic(unittest.TestCase):
    def test_domain_filter(self):
        host = "jwxt.sysu.edu.cn"
        self.assertTrue(bridge.cookie_domain_allowed("jwxt.sysu.edu.cn", host))
        self.assertTrue(bridge.cookie_domain_allowed(".jwxt.sysu.edu.cn", host))
        self.assertTrue(bridge.cookie_domain_allowed("sysu.edu.cn", host))
        self.assertTrue(bridge.cookie_domain_allowed(".sysu.edu.cn", host))
        self.assertTrue(bridge.cookie_domain_allowed("edu.cn", host))
        self.assertFalse(bridge.cookie_domain_allowed("a.b.jwxt.sysu.edu.cn", host))
        self.assertFalse(bridge.cookie_domain_allowed("sso.sysu.edu.cn", host))
        self.assertFalse(bridge.cookie_domain_allowed("evil-sysu.edu.cn", host))
        self.assertFalse(bridge.cookie_domain_allowed("sysu.edu.cn.evil.com", host))
        self.assertFalse(bridge.cookie_domain_allowed("other.edu.cn", host))
        self.assertFalse(bridge.cookie_domain_allowed("", host))

    def test_collect_cookies_via_fake_cdp(self):
        cookies = [
            {"name": "JSESSIONID", "value": "S3CR3T", "domain": "jwxt.sysu.edu.cn",
             "path": "/", "httpOnly": True, "secure": True, "sameSite": "Lax"},
            {"name": "SSO_TOKEN", "value": "TOKEN", "domain": ".sysu.edu.cn",
             "path": "/", "httpOnly": False, "secure": True},
            {"name": "EVIL", "value": "x", "domain": "evil-sysu.edu.cn",
             "path": "/", "httpOnly": False, "secure": False},
            {"name": "OTHER", "value": "y", "domain": "example.com",
             "path": "/", "httpOnly": False, "secure": False},
        ]
        def handler(msg):
            if msg.get("method") == "Network.getAllCookies":
                return [{"id": msg["id"], "result": {"cookies": cookies}}]
            return [{"id": msg["id"], "result": {}}]

        server = FakeCdpServer(handler)
        self.addCleanup(server.close)
        channel = bridge.CdpChannel(server.ws_url)
        self.addCleanup(channel.close)
        values, meta = bridge.collect_cookies(channel, "jwxt.sysu.edu.cn")
        self.assertEqual(set(values), {"JSESSIONID", "SSO_TOKEN"})
        self.assertTrue(meta["JSESSIONID"]["http_only"])
        self.assertTrue(meta["JSESSIONID"]["secure"])

    def test_header_whitelist(self):
        url = "https://jwxt.sysu.edu.cn/jwxt/choose-course-front-server/classCourseInfo/selectCourseInfo"
        events = [{
            "method": "Network.requestWillBeSent",
            "params": {"request": {
                "url": url + "?_t=123",
                "headers": {
                    "user-agent": "UA",
                    "COOKIE": "secret=1",
                    "referer": "https://jwxt.sysu.edu.cn/",
                    "host": "jwxt.sysu.edu.cn",
                    "sec-fetch-site": "same-origin",
                }}},
        }]
        headers = bridge.extract_probe_headers(events, url)
        self.assertEqual(headers.get("User-Agent"), "UA")
        self.assertEqual(headers.get("Referer"), "https://jwxt.sysu.edu.cn/")
        self.assertEqual(headers.get("Sec-Fetch-Site"), "same-origin")
        self.assertNotIn("Cookie", headers)
        self.assertNotIn("Host", headers)

    def test_probe_parsing(self):
        ok = bridge.eval_probe_result({
            "httpStatus": 200,
            "body": json.dumps({"code": 200, "data": {
                "semesterYear": "2026-1", "electiveCourseStageName": "改补选"}}),
        })
        self.assertEqual(ok["mode"], "ok")
        self.assertEqual(ok["semester"], "2026-1")
        self.assertEqual(ok["stage"], "改补选")

        rejected = bridge.eval_probe_result({
            "httpStatus": 200,
            "body": json.dumps({"code": 400, "message": "接口繁忙"}),
        })
        self.assertEqual(rejected["mode"], "rejected")
        self.assertIn("接口繁忙", rejected["error"])

        login = bridge.eval_probe_result({
            "httpStatus": 200,
            "body": "<html><title>统一身份认证</title>login</html>",
        })
        self.assertEqual(login["mode"], "unauthorized")

        net_error = bridge.eval_probe_result({"error": "TypeError: fetch failed"})
        self.assertEqual(net_error["mode"], "unreachable")


class TestRedaction(unittest.TestCase):
    def _session(self):
        return bridge.ChromeSession(
            site_base="https://jwxt.sysu.edu.cn/",
            api_url="https://jwxt.sysu.edu.cn/jwxt/choose-course-front-server/classCourseInfo/selectCourseInfo",
            captured_at="2026-01-01T00:00:00+00:00",
            browser_version="152.0.7977.82",
            source={"method": "cdp", "host": "127.0.0.1:9222"},
            cookies={"JSESSIONID": "TOP-SECRET-COOKIE-123", "SSO": "SECRET-SSO-456"},
            cookie_meta={
                "JSESSIONID": {"domain": "jwxt.sysu.edu.cn", "path": "/",
                               "http_only": True, "secure": True,
                               "same_site": "Lax", "expires": 0, "session": True},
                "SSO": {"domain": "sysu.edu.cn", "path": "/",
                        "http_only": False, "secure": True,
                        "same_site": "Strict", "expires": 999, "session": False},
            },
            headers={"User-Agent": "SECRET-UA-HEADER", "Referer": "https://jwxt.sysu.edu.cn/"},
            probe={"mode": "ok", "semester": "2026-1", "http_status": 200,
                   "body_head": json.dumps({"semesterYear": "2026-1"})},
        )

    def test_summary_contains_no_secrets(self):
        session = self._session()
        rendered = json.dumps(session.redacted_summary(), ensure_ascii=False)
        self.assertNotIn("TOP-SECRET-COOKIE-123", rendered)
        self.assertNotIn("SECRET-SSO-456", rendered)
        self.assertNotIn("SECRET-UA-HEADER", rendered)
        text = bridge.display_summary(session)
        self.assertNotIn("TOP-SECRET-COOKIE-123", text)
        self.assertNotIn("SECRET-UA-HEADER", text)
        self.assertIn("JSESSIONID", text)  # 名称可见

    def test_cookie_names_visible_in_summary(self):
        session = self._session()
        text = bridge.display_summary(session)
        self.assertIn("JSESSIONID", text)
        self.assertIn("jwxt.sysu.edu.cn", text)
        self.assertIn("HttpOnly", text)


class TestPersistence(unittest.TestCase):
    def _session(self):
        return bridge.ChromeSession(
            site_base="https://jwxt.sysu.edu.cn/",
            api_url="https://jwxt.sysu.edu.cn/x",
            captured_at="2026-01-01T00:00:00+00:00",
            browser_version="152.0",
            source={"method": "cdp", "host": "127.0.0.1:9222"},
            cookies={"JSESSIONID": "SECRET-VALUE-9b7f2"},
            cookie_meta={"JSESSIONID": {"domain": "jwxt.sysu.edu.cn", "path": "/",
                                        "http_only": True, "secure": True,
                                        "same_site": "Lax", "expires": 0,
                                        "session": True}},
            headers={"User-Agent": "UA"},
            probe={"mode": "ok", "semester": "2026-1"},
        )

    def test_dpapi_roundtrip_keeps_secrets_and_hides_plaintext(self):
        if os.name != "nt":
            self.skipTest("DPAPI 仅在 Windows 生效")
        session = self._session()
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "session.bin")
            path = bridge.save_persisted_session(session, target)
            self.assertEqual(path, target)
            with open(target, "rb") as fh:
                raw = fh.read()
            self.assertTrue(raw.startswith(bridge.STORE_MAGIC_ENCRYPTED))
            self.assertNotIn(b"SECRET-VALUE-9b7f2", raw)   # 密文不含明文
            self.assertNotIn(b"JSESSIONID", raw)           # 键名也不出现在密文
            loaded = bridge.load_persisted_session(target)
            self.assertEqual(loaded.cookies, session.cookies)
            self.assertEqual(loaded.headers, session.headers)
            self.assertEqual(loaded.probe["semester"], "2026-1")
            self.assertEqual(loaded.cookie_meta["JSESSIONID"]["http_only"], True)

    def test_load_missing_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(bridge.BridgeError):
                bridge.load_persisted_session(os.path.join(tmp, "nope.bin"))

    def test_corrupt_file_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.bin")
            with open(path, "wb") as fh:
                fh.write(bridge.STORE_MAGIC_ENCRYPTED + b"garbage")
            with self.assertRaises(bridge.BridgeError):
                bridge.load_persisted_session(path)


class TestTargetSelection(unittest.TestCase):
    def test_pick_target(self):
        pages = [
            {"type": "page", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/a",
             "url": "https://www.bing.com/"},
            {"type": "page", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/b",
             "url": "https://sso.sysu.edu.cn/"},
            {"type": "page", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/c",
             "url": "https://jwxt.sysu.edu.cn/jwxt/choose-course-front-server/"},
        ]
        tab = bridge.pick_target(pages, "jwxt.sysu.edu.cn")
        self.assertEqual(tab["url"], "https://jwxt.sysu.edu.cn/jwxt/choose-course-front-server/")
        self.assertIsNone(bridge.pick_target([pages[0]], "jwxt.sysu.edu.cn"))
        self.assertIsNone(bridge.pick_target([pages[1]], "jwxt.sysu.edu.cn"))


class TestCaptureSessionE2E(unittest.TestCase):
    """用假 HTTP 端点 + 假 CDP WebSocket 走完整提取流程（不发任何外部请求）。"""

    def test_full_capture_flow(self):
        import http.server
        import socketserver

        api_url = ("https://jwxt.sysu.edu.cn"
                   "/jwxt/choose-course-front-server/classCourseInfo/selectCourseInfo")
        cookies = [
            {"name": "JSESSIONID", "value": "S3CR3T", "domain": "jwxt.sysu.edu.cn",
             "path": "/", "httpOnly": True, "secure": True},
            {"name": "SSO_ID", "value": "TOKEN-1", "domain": "sysu.edu.cn",
             "path": "/", "httpOnly": False, "secure": True},
        ]

        def handler(msg):
            method = msg.get("method")
            if method == "Network.enable":
                return [{"id": msg["id"], "result": {}}]
            if method == "Network.getAllCookies":
                return [{"id": msg["id"], "result": {"cookies": cookies}}]
            if method == "Runtime.evaluate":
                event = {"method": "Network.requestWillBeSent", "params": {
                    "request": {"url": api_url, "headers": {
                        "User-Agent": "Mozilla/5.0 Fake", "Accept": "application/json",
                        "Referer": "https://jwxt.sysu.edu.cn/",
                        "Cookie": "JSESSIONID=S3CR3T"}}}}
                body = json.dumps({"code": 200, "data": {
                    "semesterYear": "2026-1", "electiveCourseStageName": "改补选",
                    "chooseCourseStatus": "1", "retreatCourseStatus": "1"}})
                value = {"httpStatus": 200, "body": body}
                return [event, {"id": msg["id"], "result": {"result": {
                    "type": "object", "value": value}}}]
            return [{"id": msg["id"], "result": {}}]

        ws_server = FakeCdpServer(handler)
        self.addCleanup(ws_server.close)

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/json/version":
                    payload = json.dumps({
                        "Browser": "Chrome/152.0.0.0",
                        "webSocketDebuggerUrl": ws_server.ws_url,
                    }).encode("utf-8")
                elif self.path == "/json/list":
                    payload = json.dumps([{
                        "type": "page", "url": "https://jwxt.sysu.edu.cn/",
                        "webSocketDebuggerUrl": ws_server.ws_url,
                    }]).encode("utf-8")
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.shutdown)
        self.addCleanup(httpd.server_close)

        session = bridge.capture_session(
            httpd.server_address[1],
            "https://jwxt.sysu.edu.cn/",
            bridge.DEFAULT_API_PATH,
            wait_login=0,
        )
        self.assertEqual(session.cookies, {"JSESSIONID": "S3CR3T", "SSO_ID": "TOKEN-1"})
        self.assertEqual(session.probe["mode"], "ok")
        self.assertEqual(session.probe["semester"], "2026-1")
        self.assertEqual(session.headers["User-Agent"], "Mozilla/5.0 Fake")
        self.assertNotIn("Cookie", session.headers)
        text = bridge.display_summary(session)
        self.assertNotIn("S3CR3T", text)
        self.assertNotIn("TOKEN-1", text)


class TestCaptureCancel(unittest.TestCase):
    """capture_session 的 should_stop 取消路径（假 CDP，不发外部请求）。"""

    def test_should_stop_raises_cancelled(self):
        import http.server
        import socketserver

        def handler(msg):
            # 探测始终返回登录页 -> 触发等待循环，从而检查 should_stop
            if msg.get("method") == "Runtime.evaluate":
                value = {"httpStatus": 200,
                         "body": "<html><title>统一身份认证</title>login</html>"}
                return [{"id": msg["id"], "result": {"result": {
                    "type": "object", "value": value}}}]
            return [{"id": msg["id"], "result": {}}]

        ws_server = FakeCdpServer(handler)
        self.addCleanup(ws_server.close)

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/json/version":
                    payload = json.dumps({
                        "Browser": "Chrome/152.0.0.0",
                        "webSocketDebuggerUrl": ws_server.ws_url,
                    }).encode("utf-8")
                elif self.path == "/json/list":
                    payload = json.dumps([{
                        "type": "page", "url": "https://jwxt.sysu.edu.cn/",
                        "webSocketDebuggerUrl": ws_server.ws_url,
                    }]).encode("utf-8")
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.shutdown)
        self.addCleanup(httpd.server_close)

        with self.assertRaises(bridge.BridgeError) as ctx:
            bridge.capture_session(
                httpd.server_address[1],
                "https://jwxt.sysu.edu.cn/",
                bridge.DEFAULT_API_PATH,
                wait_login=30,
                should_stop=lambda: True,
            )
        self.assertIn("取消", str(ctx.exception))


class TestModuleSmoke(unittest.TestCase):
    def test_import_api_client_lazily(self):
        api = bridge._load_sysu_client_module()
        self.assertTrue(hasattr(api, "SysuCourseSelectionClient"))

    def test_cli_errors_without_chrome(self):
        code = bridge.main(["extract", "--no-relaunch", "--port", "1"])
        self.assertEqual(code, 2)

    def test_build_parser(self):
        parser = bridge.build_parser()
        args = parser.parse_args(["extract", "--persist", "--check", "--port", "9223"])
        self.assertEqual(args.command, "extract")
        self.assertTrue(args.persist)
        self.assertTrue(args.check)


if __name__ == "__main__":
    unittest.main(verbosity=2)
