"""sysu_course_selection_api.py（curl_cffi 版）请求层测试。

使用本地 HTTP 服务器验证浏览器指纹仿冒细节（不发任何外部请求）：
TLS 目标选择、UA/平台一致性、头白名单、Sec-Fetch-User 去除、
JSON 参数顺序、_t 时间戳、Cookie 容器与错误映射。

运行：python tests/test_sysu_course_selection_api_curl.py
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import unittest
import http.server
import socketserver

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
if os.path.join(_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "scripts"))

import sysu_course_selection_api as api  # noqa: E402

CAPTURED_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/152.0.7977.82 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "sec-ch-ua": '"Not;A=Brand";v="8", "Chromium";v="152", "Google Chrome";v="152"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": "Windows",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
    "Origin": "https://jwxt.sysu.edu.cn",
    "Referer": "https://jwxt.sysu.edu.cn/jwxt/choose-course-front-server/",
    "X-Requested-With": "XMLHttpRequest",
}

COOKIES = {"JSESSIONID": "abc123", "foo": "bar"}


class TestPickImpersonate(unittest.TestCase):
    def test_chrome_version_mapping(self):
        cases = [
            ("Chrome/152.0.0.0", "chrome150"),
            ("Chrome/131.0.6778.0", "chrome131"),
            ("Chrome/99.0", "chrome99"),
            ("Chrome/180.0.0.0", "chrome150"),   # 超出可用目标 -> 最近
            ("Chrome/95.0.0.0", "chrome99"),     # 低于最低目标 -> 最低
        ]
        for ua, expected in cases:
            with self.subTest(ua=ua):
                self.assertEqual(api.pick_impersonate(ua), expected)

    def test_other_browsers_and_fallback(self):
        self.assertEqual(
            api.pick_impersonate("Mozilla/5.0 X Edg/101.0.1"), "edge101")
        self.assertEqual(
            api.pick_impersonate("Mozilla/5.0 X Edg/120.0"), "edge101")
        self.assertEqual(
            api.pick_impersonate("Mozilla/5.0 X Firefox/147.0"), "firefox147")
        self.assertEqual(api.pick_impersonate(""), "chrome")


class TestBuildHeaders(unittest.TestCase):
    def setUp(self):
        self.client = api.SysuCourseSelectionClient(
            cookies=COOKIES, headers=dict(CAPTURED_HEADERS))

    def test_managed_headers_excluded_and_defaults_filled(self):
        headers = self.client._build_headers(has_body=True)
        lowered = {k.lower(): v for k, v in headers.items()}
        for forbidden in ("Host", "Content-Length", "Connection", "Cookie",
                          "Accept-Encoding"):
            self.assertNotIn(forbidden.lower(), {k.lower() for k in headers})
        # 捕获头保留
        self.assertEqual(lowered["user-agent"], CAPTURED_HEADERS["User-Agent"])
        self.assertEqual(lowered["referer"], CAPTURED_HEADERS["Referer"])
        self.assertEqual(lowered["origin"], "https://jwxt.sysu.edu.cn")
        self.assertEqual(lowered["x-requested-with"], "XMLHttpRequest")
        self.assertEqual(lowered["content-type"],
                         "application/json;charset=UTF-8")
        self.assertIsNone(headers["Sec-Fetch-User"])  # 标记删除 -> 不发送

    def test_platform_synced_with_windows_ua(self):
        headers = dict(CAPTURED_HEADERS)
        del headers["sec-ch-ua-platform"]
        client = api.SysuCourseSelectionClient(cookies=COOKIES, headers=headers)
        built = client._build_headers(has_body=False)
        self.assertEqual(built["Sec-Ch-Ua-Platform"], "Windows")

    def test_defaults_when_no_captured_headers(self):
        client = api.SysuCourseSelectionClient(
            cookies=COOKIES, headers={"User-Agent": "Mozilla/5.0 X"})
        built = client._build_headers(has_body=False)
        self.assertEqual(built["Accept"], "application/json, text/plain, */*")
        self.assertEqual(built["Referer"], "https://jwxt.sysu.edu.cn/")
        self.assertNotIn("Content-Type", built)  # 无 body 不加


class LocalApiServer:
    """捕获请求的假教务服务。"""

    def __init__(self, payload=None, status=200, raw_body=None, content_type="application/json"):
        self.requests: list[dict] = []
        self.payload = payload if payload is not None else {
            "code": 200, "data": {"semesterYear": "2026-1"}}
        self.status = status
        self.raw_body = raw_body
        self.content_type = content_type
        self._httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), self._handler)
        self._httpd.daemon_threads = True
        self._httpd.requests = self.requests
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        self.port = self._httpd.server_address[1]

    def _handler(self, *args, **kwargs):
        cls = self.__class__
        owner = self

        class H(http.server.BaseHTTPRequestHandler):
            def handle_request(self):
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length).decode("utf-8", "replace")
                owner.requests.append({
                    "method": self.command,
                    "path": self.path,
                    "headers_raw": list(self.headers.raw_items()),
                    "headers": {k.lower(): v for k, v in self.headers.raw_items()},
                    "body": body,
                })
                if owner.raw_body is not None:
                    payload = owner.raw_body
                else:
                    payload = json.dumps(owner.payload, ensure_ascii=False).encode("utf-8")
                self.send_response(owner.status)
                self.send_header("Content-Type", owner.content_type)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = handle_request
            do_POST = handle_request
            do_PUT = handle_request

            def log_message(self, *a):
                pass

        return H(*args, **kwargs)

    def close(self):
        self._httpd.shutdown()
        self._httpd.server_close()


class TestClientAgainstLocalServer(unittest.TestCase):
    def _client(self, captured=None):
        return api.SysuCourseSelectionClient(
            cookies=COOKIES, headers=dict(captured or CAPTURED_HEADERS),
            base_url=f"http://127.0.0.1:{self.server.port}/jwxt/choose-course-front-server",
            impersonate="chrome150",
        )

    def setUp(self):
        self.server = LocalApiServer()
        self.addCleanup(self.server.close)

    def test_choose_request_fingerprint_and_param_order(self):
        client = self._client()
        response = client.choose_course(clazz_id="TC1", selected_type="1",
                                        selected_cate="11", check=True)
        self.assertTrue(response.ok)
        req = self.server.requests[0]
        self.assertEqual(req["method"], "POST")
        self.assertTrue(re.fullmatch(r".+?_t=\d+$", req["path"]),
                        "路径应追加 _t 时间戳参数")
        # JSON 参数顺序与页面一致
        self.assertEqual(req["body"],
                         '{"clazzId":"TC1","selectedType":"1",'
                         '"selectedCate":"11","check":true}')
        # 指纹头
        headers = req["headers"]
        self.assertEqual(headers["user-agent"], CAPTURED_HEADERS["User-Agent"])
        self.assertEqual(headers["accept-language"], "zh-CN,zh;q=0.9,en;q=0.8")
        self.assertEqual(headers["origin"], "https://jwxt.sysu.edu.cn")
        self.assertEqual(headers["referer"],
                         "https://jwxt.sysu.edu.cn/jwxt/choose-course-front-server/")
        self.assertEqual(headers["x-requested-with"], "XMLHttpRequest")
        self.assertEqual(headers["sec-ch-ua-platform"], "Windows")
        self.assertEqual(headers["content-type"],
                         "application/json;charset=UTF-8")
        self.assertIn("sec-ch-ua", headers)
        self.assertNotIn("sec-fetch-user", headers)     # XHR 不带该头
        self.assertNotIn("cookie", {k: v for k, v in
                                    req["headers_raw"]}.keys() or [])
        self.assertEqual(headers.get("host", "127.0.0.1").startswith("127.0.0.1"), True)

    def test_cookie_container_and_header_order(self):
        client = self._client()
        client.list_available_page(semester_year="2026-1", selected_type="1",
                                   selected_cate="11", page_no=1, page_size=10)
        req = self.server.requests[0]
        self.assertEqual(req["headers"]["cookie"], "JSESSIONID=abc123; foo=bar")
        # 关键头相对顺序：sec-ch-ua -> User-Agent -> Accept -> Content-Type -> Origin -> Referer
        names = [name.lower() for name, _value in req["headers_raw"]]
        order = {name: i for i, name in enumerate(names)}
        self.assertLess(order["sec-ch-ua"], order["user-agent"])
        self.assertLess(order["user-agent"], order["accept"])
        self.assertLess(order["accept"], order["content-type"])
        self.assertLess(order["content-type"], order["origin"])
        self.assertLess(order["origin"], order["referer"])

    def test_available_list_param_order(self):
        client = self._client()
        client.list_available_page(semester_year="2026-1", selected_type="1",
                                   selected_cate="11", page_no=1, page_size=10)
        body = self.server.requests[0]["body"]
        self.assertLess(body.index('"pageNo"'), body.index('"pageSize"'))
        self.assertLess(body.index('"pageSize"'), body.index('"param"'))
        self.assertLess(body.index('"semesterYear"'), body.index('"selectedType"'))
        self.assertLess(body.index('"selectedType"'), body.index('"selectedCate"'))

    def test_error_mapping_non_json_and_business_failure(self):
        self.server.close()
        self.server = LocalApiServer(raw_body=b"<html>gateway</html>",
                                     content_type="text/html")
        self.addCleanup(self.server.close)
        client = self._client()
        with self.assertRaises(api.ResponseFormatError):
            client.get_selection_context()

        self.server.close()
        self.server = LocalApiServer(payload={"code": 500, "message": "系统繁忙"})
        self.addCleanup(self.server.close)
        client = self._client()
        with self.assertRaises(api.SysuCourseSelectionError) as ctx:
            client.get_selection_context().require_ok()
        self.assertIn("系统繁忙", str(ctx.exception))

    def test_no_requests_import_remains_and_page_defaults_documented(self):
        source_path = os.path.join(_ROOT, "scripts", "sysu_course_selection_api.py")
        with open(source_path, "r", encoding="utf-8") as fh:
            source = fh.read()
        self.assertIsNone(re.search(r"^import requests$", source, re.MULTILINE))
        self.assertIn("from curl_cffi import requests as curl_requests", source)
        self.assertIn("pick_impersonate", api.__all__)


if __name__ == "__main__":
    unittest.main(verbosity=2)
