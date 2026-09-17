"""可复用的中大选课页面 API 客户端（curl_cffi 版）。

本模块只封装页面已经使用的 HTTP 调用和字段解析，不负责登录、获取令牌、
生成 Cookie、伪造用户身份或自动确认选课。

调用方必须把自己当前教务会话实际需要的 cookies 和 headers 显式传入
SysuCourseSelectionClient。模块会原样复用这些参数。

浏览器指纹仿冒
--------------
请求层使用 curl_cffi（自带 Chrome/Edge/Firefox 的 TLS（JA3/JA4）与
HTTP/2 指纹），并在其之上按“页面实际发出的请求”对齐以下细节：

1. TLS/HTTP2 指纹：从头发出的 User-Agent 中解析浏览器版本，自动选择最接近的
   impersonate 目标（如 Chrome/152 -> chrome150），可用 impersonate 参数覆盖；
2. Headers：优先复用调用方传入的捕获头（User-Agent、Accept-Language、
   sec-ch-ua、Referer、Origin 等）；缺失的按页面默认补齐
   （Accept，Content-Type，Origin，Referer，X-Requested-With 等）；
   Host/Content-Length/Connection/Cookie/Accept-Encoding/Upgrade 等交给
   curl 管理，绝不复用捕获值；
   Sec-Fetch-User 不发送（页面 XHR/fetch 不会带该头）；
3. 参数顺序：JSON 请求体与查询参数键序与页面一致（dict 保序），
   列表/选课/退课各端点的字段顺序见 docs/sysu-course-selection-api.md；
4. Cookie：通过会话 Cookie 容器发送（浏览器按域名/路径管理发送顺序）。
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Optional

try:
    from curl_cffi import requests as curl_requests
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "需要 curl_cffi（浏览器 TLS 指纹）依赖：pip install -r requirements.txt"
    ) from exc

DEFAULT_BASE_URL = "https://jwxt.sysu.edu.cn/jwxt/choose-course-front-server"

# curl_cffi 支持的浏览器指纹目标（版本号 -> 目标名）
CHROME_TARGETS = [
    ("chrome99", 99), ("chrome100", 100), ("chrome101", 101), ("chrome104", 104),
    ("chrome107", 107), ("chrome110", 110), ("chrome116", 116), ("chrome119", 119),
    ("chrome120", 120), ("chrome123", 123), ("chrome124", 124), ("chrome131", 131),
    ("chrome136", 136), ("chrome142", 142), ("chrome145", 145), ("chrome146", 146),
    ("chrome150", 150),
]
EDGE_TARGETS = [("edge99", 99), ("edge101", 101)]
FIREFOX_TARGETS = [("firefox133", 133), ("firefox135", 135),
                   ("firefox144", 144), ("firefox147", 147)]
DEFAULT_IMPERSONATE = "chrome"

# 交由 curl 妥善管理、绝不复用捕获值的头（大小写不敏感）
MANAGED_HEADERS = {
    "host", "content-length", "connection", "cookie", "accept-encoding",
    "upgrade", "http2-settings", "te", "transfer-encoding",
}

# 页面默认头（捕获头缺失时补齐，值取自页面实际行为）
PAGE_DEFAULT_HEADERS: dict[str, str] = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Content-Type": "application/json;charset=UTF-8",
    "X-Requested-With": "XMLHttpRequest",
}


_UA_PATTERNS = (
    ("edge", re.compile(r"Edg(?:e|A)?/(\d+)")),
    ("chrome", re.compile(r"Chrome/(\d+)")),
    ("firefox", re.compile(r"Firefox/(\d+)")),
)


def _nearest_target(targets: list[tuple[str, int]], major: int) -> str:
    """选择不超过给定版本号的最接近指纹目标。"""
    best: Optional[tuple[str, int]] = None
    for name, version in targets:
        if version <= major and (best is None or version > best[1]):
            best = (name, version)
    return best[0] if best else targets[0][0]


def pick_impersonate(user_agent: str) -> str:
    """根据 UA 选择 curl_cffi 浏览器指纹目标（TLS/JA3 + HTTP/2 指纹）。

    例：Chrome/152.0.7977.82 -> 'chrome150'；无 UA 时退回默认 'chrome'。
    """
    ua = user_agent or ""
    for kind, pattern in _UA_PATTERNS:
        match = pattern.search(ua)
        if not match:
            continue
        major = int(match.group(1))
        if kind == "chrome":
            return _nearest_target(CHROME_TARGETS, major)
        if kind == "edge":
            return _nearest_target(EDGE_TARGETS, major)
        return _nearest_target(FIREFOX_TARGETS, major)
    return DEFAULT_IMPERSONATE

SELECTED_TYPE_LABELS = {
    "1": "本专业",
    "2": "跨专业",
    "3": "体育",
    "4": "校级公选",
    "5": "公必大英特殊查询",
}

SELECTED_CATEGORY_LABELS = {
    "10": "公必",
    "11": "专必",
    "21": "专选",
    "30": "公选",
    "31": "荣誉课程",
}

STATUS_LABELS = {
    "0": "未选",
    "1": "已取消/已退",
    "2": "失败",
    "3": "待审核/处理中",
    "4": "成功",
}

WEEKDAY_LABELS = {
    "一": 0,
    "二": 1,
    "三": 2,
    "四": 3,
    "五": 4,
    "六": 5,
    "日": 6,
    "天": 6,
}

DEFAULT_SELECTED_FILTERS = {
    "successStatus": "1",
    "failureStatus": "0",
    "retiredClass": "0",
    "waitingScreen": "1",
}

DEFAULT_AVAILABLE_FILTERS = {
    "hiddenConflictStatus": "0",
    "hiddenSelectedStatus": "0",
    "hiddenEmptyStatus": "0",
    "vacancySortStatus": "0",
    "collectionStatus": "0",
}

CHOOSE_SUCCESS_MESSAGES = {"选课成功!", "选课成功，等待筛选!"}

_TEACHING_TIME_RE = re.compile(
    r"^(?P<week_start>\d+)(?:-(?P<week_end>\d+))?"
    r"每周星期(?P<weekday>[一二三四五六日天])"
    r"第(?P<start_period>\d+)节"
    r"(?:-第(?P<end_period>\d+)节)?$"
)
_WEEK_RANGE_RE = re.compile(r"^(?P<start>\d+)(?:-(?P<end>\d+))?$")


class SysuCourseSelectionError(RuntimeError):
    """API 请求或业务响应异常。"""


class AuthenticationParametersError(ValueError):
    """调用方没有提供必需的会话鉴权参数。"""


class ResponseFormatError(SysuCourseSelectionError):
    """服务端返回的 JSON 结构不符合页面 API 预期。"""


@dataclass(frozen=True)
class ApiResponse:
    """保留页面 API 的完整响应，同时提供常用访问属性。"""

    raw: dict[str, Any]

    @property
    def code(self) -> Any:
        return self.raw.get("code")

    @property
    def message(self) -> Any:
        return self.raw.get("message")

    @property
    def data(self) -> Any:
        return self.raw.get("data")

    @property
    def ok(self) -> bool:
        return str(self.code) == "200"

    def require_ok(self) -> "ApiResponse":
        if not self.ok:
            raise SysuCourseSelectionError(
                f"教务 API 业务失败: code={self.code!r}, message={self.message!r}, data={self.data!r}"
            )
        return self


@dataclass(frozen=True)
class CoursePage:
    """列表接口的分页结果。"""

    total: int
    rows: list[dict[str, Any]]
    raw: dict[str, Any]


@dataclass(frozen=True)
class ParsedTeachingSegment:
    """teachingTimePlace 中的一段固定上课安排。"""

    teacher: str
    week_start: int
    week_end: int
    day_of_week: int
    start_period: int
    end_period: int
    location: str
    raw: str


@dataclass(frozen=True)
class ParsedExamSchedule:
    """scheduleExamTime 中的一条考试安排。"""

    name: str
    form: str
    time: str
    raw: str


def _as_non_empty_mapping(name: str, value: Mapping[str, str]) -> dict[str, str]:
    if not isinstance(value, Mapping) or not value:
        raise AuthenticationParametersError(f"{name} 必须传入非空映射。")
    result = {str(key): str(item) for key, item in value.items()}
    if any(not key or not item for key, item in result.items()):
        raise AuthenticationParametersError(f"{name} 不能包含空键或空值。")
    return result


def _as_int(value: Any, field_name: str) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} 必须是整数。") from exc
    return result


def status_label(status: Any) -> str:
    """把 selectedStatus/status 转换为页面状态文案。"""

    return STATUS_LABELS.get(str(status), "")


def selected_type_label(selected_type: Any) -> str:
    return SELECTED_TYPE_LABELS.get(str(selected_type), "")


def selected_category_label(selected_cate: Any) -> str:
    return SELECTED_CATEGORY_LABELS.get(str(selected_cate), "")


def calculate_remaining_vacancies(
    row: Mapping[str, Any], selected_type: str = "1"
) -> int:
    """按页面规则计算余量，并把负数截断为 0。"""

    capacity_key = "addReceiveNum" if str(selected_type) == "2" else "baseReceiveNum"
    selected_key = "courseSelectedNum" if "courseSelectedNum" in row else "selectCount"
    capacity = _as_int(row.get(capacity_key, 0), capacity_key)
    selected = _as_int(row.get(selected_key, 0), selected_key)
    return max(capacity - selected, 0)


def parse_teaching_time_place(
    value: Optional[str],
) -> list[ParsedTeachingSegment]:
    """解析教师;周次;地点,教师;周次;地点格式的上课安排。"""

    if not value:
        return []

    segments: list[ParsedTeachingSegment] = []
    for item in value.split(","):
        raw = item.strip()
        if not raw:
            continue
        parts = raw.split(";", 2)
        if len(parts) != 3:
            raise ValueError(f"无法解析 teachingTimePlace 安排段: {raw!r}")
        teacher, time_text, location = (part.strip() for part in parts)
        match = _TEACHING_TIME_RE.fullmatch(time_text)
        if not match:
            raise ValueError(f"无法解析上课周次/节次: {time_text!r}")

        week_start = int(match.group("week_start"))
        week_end = int(match.group("week_end") or week_start)
        start_period = int(match.group("start_period"))
        end_period = int(match.group("end_period") or start_period)
        day_of_week = WEEKDAY_LABELS[match.group("weekday")]

        if week_start < 1 or week_end < week_start:
            raise ValueError(f"非法周次范围: {week_start}-{week_end}")
        if start_period < 1 or end_period < start_period:
            raise ValueError(f"非法节次范围: {start_period}-{end_period}")

        segments.append(
            ParsedTeachingSegment(
                teacher=teacher,
                week_start=week_start,
                week_end=week_end,
                day_of_week=day_of_week,
                start_period=start_period,
                end_period=end_period,
                location=location,
                raw=raw,
            )
        )
    return segments


def parse_schedule_exam_time(
    value: Optional[str],
) -> list[ParsedExamSchedule]:
    """解析考试名称,考试形式,考试时间;格式的考试安排。"""

    if not value:
        return []

    schedules: list[ParsedExamSchedule] = []
    for item in value.split(";"):
        raw = item.strip()
        if not raw:
            continue
        parts = raw.split(",", 2)
        if len(parts) != 3:
            raise ValueError(f"无法解析 scheduleExamTime 安排项: {raw!r}")
        name, form, exam_time = (part.strip() for part in parts)
        schedules.append(
            ParsedExamSchedule(name=name, form=form, time=exam_time, raw=raw)
        )
    return schedules


def normalise_course_row(
    row: Mapping[str, Any], selected_type: str = "1"
) -> dict[str, Any]:
    """补充页面显示所需的状态、余量、上课安排和考试安排字段。"""

    result = dict(row)
    raw_status = row.get("selectedStatus", row.get("status"))
    result["statusLabel"] = status_label(raw_status)
    result["selectedTypeLabel"] = selected_type_label(selected_type)
    result["categoryLabel"] = selected_category_label(
        row.get("courseCateCode")
    )
    result["remainingVacancies"] = calculate_remaining_vacancies(
        row, selected_type
    )
    result["scheduleSegments"] = parse_teaching_time_place(
        row.get("teachingTimePlace")
    )
    result["examSchedules"] = parse_schedule_exam_time(
        row.get("scheduleExamTime")
    )
    return result


def parse_week_range(value: str) -> tuple[int, int]:
    """解析 1 或 1-17 形式的周次范围。"""

    match = _WEEK_RANGE_RE.fullmatch(value.strip())
    if not match:
        raise ValueError(f"非法周次范围: {value!r}")
    start = int(match.group("start"))
    end = int(match.group("end") or start)
    if start < 1 or end < start:
        raise ValueError(f"非法周次范围: {start}-{end}")
    return start, end


class SysuCourseSelectionClient:
    """中大选课页面 API 客户端（curl_cffi，浏览器指纹仿冒）。

    cookies 和 headers 是必传参数，必须来自调用方自己的已登录教务会话。
    本类不会登录、生成鉴权信息、替换用户标识或添加开发环境身份头。

    headers 里可放入 sysu_credential_bridge 捕获的请求头（User-Agent、
    Accept-Language、sec-ch-ua、Referer、Origin、X-Requested-With 等），
    客户端会据此自动选择最接近的 TLS 指纹（impersonate 参数可覆盖）。
    """

    def __init__(
        self,
        *,
        cookies: Mapping[str, str],
        headers: Mapping[str, str],
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 20.0,
        impersonate: Optional[str] = None,
        session: Optional[Any] = None,
    ) -> None:
        self.cookies = _as_non_empty_mapping("cookies", cookies)
        self.headers = _as_non_empty_mapping("headers", headers)
        if not base_url.strip():
            raise ValueError("base_url 不能为空。")
        if timeout <= 0:
            raise ValueError("timeout 必须大于 0。")

        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.impersonate = impersonate or pick_impersonate(
            self.headers.get("User-Agent", ""))
        if session is None:
            # 浏览器化会话：TLS(JA3/JA4)、HTTP/2 伪头顺序与 UA 等默认头
            self.session = curl_requests.Session(
                impersonate=self.impersonate, timeout=self.timeout)
        else:
            if not hasattr(session, "request"):
                raise ValueError("session 必须是 curl_cffi 的 Session 对象。")
            self.session = session
        self.session.cookies.update(self.cookies)

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    def _page_origin(self) -> str:
        from urllib.parse import urlparse
        parsed = urlparse(self.base_url)
        return f"{parsed.scheme}://{parsed.netloc}"

    def _build_headers(self, has_body: bool) -> dict[str, Any]:
        """按页面行为组装请求头（顺序与伪浏览器默认头对齐，由 curl 合并定位）。

        - 复用调用方捕获头，但 Host/Content-Length/Connection/Cookie/
          Accept-Encoding/Upgrade 等交给 curl 管理（会话容器统一发送 Cookie）；
        - 捕获头缺失的按页面默认补齐：Accept、Accept-Language、Origin、
          Referer、X-Requested-With（有 body 时还有 Content-Type）；
        - Sec-Fetch-User 不发送（页面 XHR/fetch 不带该头）；
        - 若覆盖了 User-Agent，则同步保证 sec-ch-ua-platform 与操作系统一致。
        """
        """按页面行为组装请求头，并控制“追加区”头顺序。

        - 复用调用方捕获头；Host/Content-Length/Connection/Cookie/
          Accept-Encoding/Upgrade 等交给 curl 管理（会话容器统一发送 Cookie）；
        - curl 的 impersonate 默认头（UA、sec-ch-ua、sec-fetch-*、Accept、
          Accept-Language）按名称覆盖、仍停在原槽位；
        - 其余头按页面顺序追加：Content-Type（有 body 时）、Origin、Referer、
          X-Requested-With；
        - Sec-Fetch-User 不发送（页面 XHR/fetch 不带该头）；
        - 若覆盖了 User-Agent，则同步保证 sec-ch-ua-platform 与操作系统一致。
        """
        captured: dict[str, tuple[str, Any]] = {}
        for name, value in self.headers.items():
            key = str(name).lower()
            if key.startswith(":") or key in MANAGED_HEADERS:
                continue
            captured[key] = (name, value)

        ordered: dict[str, Any] = {}

        def place(canonical: str, default: Optional[str] = None) -> None:
            entry = captured.pop(canonical, None)
            if entry is not None:
                ordered[entry[0]] = entry[1]
            elif default is not None:
                ordered[canonical] = default

        place("Accept", PAGE_DEFAULT_HEADERS["Accept"])
        place("Accept-Language", PAGE_DEFAULT_HEADERS["Accept-Language"])
        if has_body:
            place("Content-Type", PAGE_DEFAULT_HEADERS["Content-Type"])
        place("Origin", self._page_origin())
        place("Referer", f"{self._page_origin()}/")
        place("X-Requested-With", PAGE_DEFAULT_HEADERS["X-Requested-With"])
        # 其余捕获头（sec-ch-ua、sec-fetch-* 等）按名称覆盖默认槽位
        for name, value in captured.values():
            ordered[name] = value

        ua = str(ordered.get("User-Agent", ""))
        if ua and "sec-ch-ua-platform" not in {str(k).lower() for k in ordered}:
            platform = None
            for token, name_ in (("Windows", "Windows"), ("Macintosh", "macOS"),
                                 ("Linux", "Linux")):
                if token in ua:
                    platform = name_
                    break
            if platform:
                ordered["Sec-Ch-Ua-Platform"] = platform

        # 页面 XHR/fetch 不带 Sec-Fetch-User（curl 默认会加）
        ordered["Sec-Fetch-User"] = None
        return ordered


    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[Mapping[str, Any]] = None,
    ) -> ApiResponse:
        separator = "&" if "?" in path else "?"
        url = f"{self._url(path)}{separator}_t={int(time.time())}"
        request_headers = self._build_headers(json_body is not None)

        try:
            response = self.session.request(
                method=method,
                url=url,
                headers=request_headers,
                impersonate=self.impersonate,
                json=dict(json_body) if json_body is not None else None,
                timeout=self.timeout,
            )
        except curl_requests.exceptions.RequestException as exc:
            raise SysuCourseSelectionError(f"教务 API 网络请求失败: {exc}") from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise ResponseFormatError(
                f"教务 API 未返回 JSON: HTTP {response.status_code}"
            ) from exc
        if not isinstance(payload, dict):
            raise ResponseFormatError("教务 API 顶层响应必须是对象。")
        if not 200 <= response.status_code < 400:
            raise SysuCourseSelectionError(
                f"教务 API HTTP 失败: HTTP {response.status_code}, payload={payload!r}"
            )
        return ApiResponse(payload)

    @staticmethod
    def _page(response: ApiResponse) -> CoursePage:
        response.require_ok()
        data = response.data
        if not isinstance(data, Mapping):
            raise ResponseFormatError("列表接口 data 必须是对象。")
        rows = data.get("rows", [])
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ResponseFormatError("列表接口 data.rows 必须是对象数组。")
        total = _as_int(data.get("total", len(rows)), "total")
        return CoursePage(total=total, rows=rows, raw=response.raw)

    def get_selection_context(self) -> dict[str, Any]:
        """读取当前学期、选课阶段和选退课开关。"""

        response = self._request("GET", "/classCourseInfo/selectCourseInfo")
        response.require_ok()
        if not isinstance(response.data, dict):
            raise ResponseFormatError("选课上下文 data 必须是对象。")
        return response.data

    def get_additional_elective_setting(self) -> dict[str, Any]:
        """读取页面会请求的研究生附加选课设置。"""

        response = self._request(
            "GET",
            "/postGraduateCoursesElective/additionalCourseElectiveSetting",
        )
        response.require_ok()
        if not isinstance(response.data, dict):
            raise ResponseFormatError("附加选课设置 data 必须是对象。")
        return response.data

    def get_selected_year_term(self) -> Any:
        """读取已选课程页签使用的学年学期。"""

        return self._request(
            "GET", "/stuCollectedCourse/getYearTerm"
        ).require_ok().data

    def list_selected_page(
        self,
        *,
        page_no: int = 1,
        page_size: int = 10,
        filters: Optional[Mapping[str, Any]] = None,
    ) -> CoursePage:
        """读取一页已选教学班。"""

        if page_no < 1 or page_size < 1:
            raise ValueError("page_no 和 page_size 必须大于 0。")
        param = dict(DEFAULT_SELECTED_FILTERS)
        param.update(filters or {})
        response = self._request(
            "POST",
            "/selectedCourse/list",
            json_body={
                "pageNo": page_no,
                "pageSize": page_size,
                "total": True,
                "param": param,
            },
        )
        return self._page(response)

    def list_selected(
        self,
        *,
        page_size: int = 10,
        filters: Optional[Mapping[str, Any]] = None,
    ) -> CoursePage:
        """按页面规则读取全部已选教学班：pageNo 固定为 1，逐次扩大 pageSize。"""

        if page_size < 1:
            raise ValueError("page_size 必须大于 0。")
        current_size = page_size
        while True:
            result = self.list_selected_page(
                page_no=1,
                page_size=current_size,
                filters=filters,
            )
            if len(result.rows) >= result.total:
                return result
            current_size += 10

    def list_available_page(
        self,
        *,
        semester_year: str,
        selected_type: str = "1",
        selected_cate: str = "11",
        page_no: int = 1,
        page_size: int = 10,
        filters: Optional[Mapping[str, Any]] = None,
    ) -> CoursePage:
        """读取一页可选教学班。"""

        if not semester_year.strip():
            raise ValueError("semester_year 不能为空。")
        if page_no < 1 or page_size < 1:
            raise ValueError("page_no 和 page_size 必须大于 0。")
        param = {
            "semesterYear": semester_year,
            "selectedType": str(selected_type),
            "selectedCate": str(selected_cate),
        }
        param.update(DEFAULT_AVAILABLE_FILTERS)
        param.update(filters or {})
        response = self._request(
            "POST",
            "/classCourseInfo/course/list",
            json_body={
                "pageNo": page_no,
                "pageSize": page_size,
                "param": param,
            },
        )
        return self._page(response)

    def list_available(
        self,
        *,
        semester_year: str,
        selected_type: str = "1",
        selected_cate: str = "11",
        page_size: int = 10,
        filters: Optional[Mapping[str, Any]] = None,
    ) -> CoursePage:
        """按页面规则读取全部可选教学班：递增 pageNo 并追加 rows。"""

        if page_size < 1:
            raise ValueError("page_size 必须大于 0。")
        page_no = 1
        rows: list[dict[str, Any]] = []
        total = 0
        last_raw: dict[str, Any] = {}
        while True:
            result = self.list_available_page(
                semester_year=semester_year,
                selected_type=selected_type,
                selected_cate=selected_cate,
                page_no=page_no,
                page_size=page_size,
                filters=filters,
            )
            rows.extend(result.rows)
            total = result.total
            last_raw = result.raw
            if len(rows) >= total or not result.rows:
                return CoursePage(total=total, rows=rows, raw=last_raw)
            page_no += 1

    def choose_course(
        self,
        *,
        clazz_id: str,
        selected_type: str,
        selected_cate: str,
        check: bool = True,
    ) -> ApiResponse:
        """调用选课接口；默认执行页面的 check=true 预检阶段。

        当预检 data 为对象时，调用方应在确认后显式再次调用本方法并传
        check=False。模块不会自动替用户完成二次确认。
        """

        if not clazz_id.strip():
            raise ValueError("clazz_id 不能为空。")
        if not str(selected_type).strip() or not str(selected_cate).strip():
            raise ValueError("selected_type 和 selected_cate 不能为空。")
        return self._request(
            "POST",
            "/classCourseInfo/course/choose",
            json_body={
                "clazzId": clazz_id,
                "selectedType": str(selected_type),
                "selectedCate": str(selected_cate),
                "check": bool(check),
            },
        )

    def confirm_course(
        self,
        *,
        clazz_id: str,
        selected_type: str,
        selected_cate: str,
    ) -> ApiResponse:
        """显式执行页面的 check=false 二次确认请求。"""

        return self.choose_course(
            clazz_id=clazz_id,
            selected_type=selected_type,
            selected_cate=selected_cate,
            check=False,
        )

    def withdraw_course(
        self,
        *,
        clazz_id: str,
        selected_type: str,
        course_id: Optional[str] = None,
    ) -> ApiResponse:
        """调用退课接口。

        已选课程页只需要 clazzId 和 selectedType；可选课程卡片可额外传 course_id，
        此时请求体会包含 courseId。
        """

        if not clazz_id.strip():
            raise ValueError("clazz_id 不能为空。")
        if not str(selected_type).strip():
            raise ValueError("selected_type 不能为空。")
        payload: dict[str, Any] = {
            "clazzId": clazz_id,
            "selectedType": str(selected_type),
        }
        if course_id is not None:
            if not course_id.strip():
                raise ValueError("course_id 不能是空字符串。")
            payload["courseId"] = course_id
        return self._request(
            "POST",
            "/classCourseInfo/course/back",
            json_body=payload,
        )


__all__ = [
    "ApiResponse",
    "AuthenticationParametersError",
    "CHOOSE_SUCCESS_MESSAGES",
    "CoursePage",
    "DEFAULT_BASE_URL",
    "ParsedExamSchedule",
    "ParsedTeachingSegment",
    "ResponseFormatError",
    "STATUS_LABELS",
    "SELECTED_CATEGORY_LABELS",
    "SELECTED_TYPE_LABELS",
    "SysuCourseSelectionClient",
    "SysuCourseSelectionError",
    "calculate_remaining_vacancies",
    "normalise_course_row",
    "pick_impersonate",
    "parse_schedule_exam_time",
    "parse_teaching_time_place",
    "parse_week_range",
    "selected_category_label",
    "selected_type_label",
    "status_label",
]
