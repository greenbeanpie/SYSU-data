# 中大选课页面业务逻辑与 API

本文档记录 2026-1 学期在 Chrome 选课页面观察到的接口和前端业务规则。

> 请求层说明：`sysu_course_selection_api.py` 使用 curl_cffi 的浏览器 impersonate
> 目标（默认按捕获的 User-Agent 版本自动选择，如 Chrome/152 -> chrome150），
> 以对齐 Chrome 的 TLS（JA3/JA4）与 HTTP/2 指纹；请求头优先复用捕获值
> （UA / Accept-Language / sec-ch-ua / Origin / Referer 等），其余按页面默认补齐；
> JSON 参数顺序与文档一致（dict 保序）。详见该模块 docstring 与
> `tests/test_sysu_course_selection_api_curl.py`。

## 接口前缀

```text
https://jwxt.sysu.edu.cn/jwxt/choose-course-front-server
```

页面业务请求使用 JSON。页面统一请求函数会为接口追加 _t=<Unix 秒时间戳> 查询参数，下面的路径省略该参数。

## Python 模块

对应实现位于 `scripts/sysu_course_selection_api.py`，可作为普通 Python 模块导入
（请求层使用 `curl_cffi` 做浏览器指纹仿冒，依赖见 `requirements.txt`）：

```python
from scripts.sysu_course_selection_api import SysuCourseSelectionClient

client = SysuCourseSelectionClient(
    cookies={"<cookie-name>": "<cookie-value>"},
    headers={"<required-header>": "<header-value>"},
)

context = client.get_selection_context()
selected = client.list_selected()
available = client.list_available(
    semester_year=context["semesterYear"],
    selected_type="1",
    selected_cate="11",
)
```

客户端构造函数要求显式传入调用方当前会话实际需要的 `cookies` 和 `headers`；模块不负责登录、获取令牌、生成 Cookie 或替换用户身份。选课使用 `choose_course(..., check=True)` 后，由调用方在确认业务结果后显式调用 `confirm_course(...)`；退课使用 `withdraw_course(...)`。`parse_teaching_time_place`、`parse_schedule_exam_time`、`normalise_course_row` 和 `calculate_remaining_vacancies` 提供文档中的字段解析与页面计算规则。

## 页面调用顺序

进入选课页后，前端按以下顺序准备数据：

1. GET /classCourseInfo/selectCourseInfo：读取学期和当前选退课阶段。
2. GET /postGraduateCoursesElective/additionalCourseElectiveSetting：读取研究生附加选课设置；本科课程列表不依赖其结果。
3. 选课页签调用 POST /classCourseInfo/course/list，加载教学班列表。
4. “已选课程”页签先调用 GET /stuCollectedCourse/getYearTerm，再调用 POST /selectedCourse/list。
5. 选课和退课按钮分别调用下文的 course/choose 和 course/back；成功后重新刷新列表。

## 选课上下文

```text
GET /classCourseInfo/selectCourseInfo
```

主要字段：

- `semesterYear`：选课学期，例如 `2026-1`。
- `electiveCourseStageName` / `electiveCourseStageCode`：选课阶段。
- `chooseCourseStatus`：是否允许选课。
- `retreatCourseStatus`：是否允许退课。
- `startTime` / `endTime`：当前选课时间窗口。
- `crossMajor`：是否允许跨专业选课。

Chrome 中本次读取到的响应结构为：

```json
{
  "code": 200,
  "data": {
    "electiveCourseStageName": "改补选",
    "electiveCourseStageCode": "3",
    "semesterYear": "2026-1",
    "chooseCourseStatus": "1",
    "retreatCourseStatus": "1",
    "startTime": "2026-09-01 13:00:00",
    "endTime": "2026-09-12 09:00:00",
    "crossMajor": "1",
    "enrolmentCode": "01"
  }
}
```

前端使用 `chooseCourseStatus` 控制“选课”按钮，使用 `retreatCourseStatus` 控制“退课”按钮。两个值均为字符串 `"1"` 时表示对应操作入口开放。

页面还会请求研究生附加设置，但普通本科课程导入不依赖该接口。

## 当前已选课程

```text
POST /selectedCourse/list
```

默认请求：

```json
{
  "pageNo": 1,
  "pageSize": 10,
  "total": true,
  "param": {
    "successStatus": "1",
    "failureStatus": "0",
    "retiredClass": "0",
    "waitingScreen": "1"
  }
}
```

响应为 `{ code, message, data: { total, rows } }`。`rows` 是当前已选教学班，课程汇总字段会重复放在每一行：`sumCourse`、`sumCredit`、`gbCount`、`gxCount`、`zbCount`、`zxCount` 及对应学分字段。

`rows` 中常用字段：

| 字段 | 含义 |
| --- | --- |
| `courseId` | 课程实体 ID |
| `courseNum` / `courseName` | 课程代码和名称 |
| `teachingClassId` / `teachingClassNum` | 教学班 ID 和教学班号；`teachingClassId` 是退课参数中的 `clazzId` |
| `status` | 已选列表状态，语义与可选列表的 `selectedStatus` 相同 |
| `courseCateCode` / `courseCategoryName` | 课程类别 |
| `credit` | 学分 |
| `teachingTimePlace` | 一个或多个“教师；周次；地点”安排段 |
| `scheduleExamTime` | 考试安排字符串，可为空 |
| `selectCount` / `filterCount` | 选课人数和筛选人数 |
| `baseReceiveNum` / `addReceiveNum` | 普通名额和跨专业名额 |

例如当前已选返回中的 `MA189` 同一教学班包含 `1-8`、`10-10`、`11-17` 三组周次；这说明非连续周次应按多个安排段解析，而不是合并为 `1-17`。

加载更多时保持 `pageNo=1`，每次将 `pageSize` 增加 10，直到 `rows.length >= total`。

## 可选课程预览

```text
POST /classCourseInfo/course/list
```

```json
{
  "pageNo": 1,
  "pageSize": 10,
  "param": {
    "semesterYear": "2026-1",
    "selectedType": "1",
    "selectedCate": "11",
    "hiddenConflictStatus": "0",
    "hiddenSelectedStatus": "0",
    "hiddenEmptyStatus": "0",
    "vacancySortStatus": "0",
    "collectionStatus": "0"
  }
}
```

首次请求使用 `pageNo=1,pageSize=10`；加载更多时 `pageNo += 1` 并追加结果，直到本地结果数达到 `total`。

`data.rows` 的典型字段包括：`courseId`、`courseNum`、`courseName`、`teachingClassId`、`teachingClassNum`、`credit`、`examFormName`、`teachingTimePlace`、`scheduleExamTime`、`courseSelectedNum`、`baseReceiveNum`、`addReceiveNum`、`selectedStatus` 和 `collectionStatus`。可选列表中同一课程代码可对应多个教学班。

首屏筛选不是全量课程。类型和类别映射如下：

| 参数 | 含义 |
| --- | --- |
| `selectedType=1` | 本专业 |
| `selectedType=2` | 跨专业 |
| `selectedType=3` | 体育 |
| `selectedType=4` | 校级公选 |
| `selectedType=5` | 公必大英特殊查询 |
| `selectedCate=11` | 专必 |
| `selectedCate=21` | 专选 |
| `selectedCate=10` | 公必 |
| `selectedCate=30` | 公选 |
| `selectedCate=31` | 荣誉课程 |

## 选课接口

选课按钮由 `selectedStageMap.chooseCourseStatus === "1"` 控制。前端对教学班执行两阶段调用：第一阶段预检，只有预检返回需要确认的数据时才显示确认弹窗；确认后再次提交。

### 预检

```text
POST /classCourseInfo/course/choose
```

请求体：

```json
{
  "clazzId": "<teachingClassId>",
  "selectedType": "1",
  "selectedCate": "11",
  "check": true
}
```

其中 `clazzId` 来自课程行的 `teachingClassId`；`selectedType` 和 `selectedCate` 来自当前筛选页签。

前端处理规则：

- `code !== 200`：显示接口错误，不继续提交。
- `code === 200` 且 `data` 为对象：把对象作为冲突/二次确认信息展示。
- `code === 200` 且 `data` 为字符串：直接展示后刷新课程列表；常见成功文案为 `选课成功!` 或 `选课成功，等待筛选!`。

### 二次确认

若预检返回对象，前端沿用同一组课程参数，仅将 `check` 改为 `false`：

```json
{
  "clazzId": "<teachingClassId>",
  "selectedType": "1",
  "selectedCate": "11",
  "check": false
}
```

二次提交返回 `code === 200` 后刷新可选课程列表和已选课程状态。本文档只记录调用逻辑，不执行该请求。

## 退课接口

退课按钮由 `selectedStageMap.retreatCourseStatus === "1"` 控制。页面先显示确认弹窗，确认后调用：

```text
POST /classCourseInfo/course/back
```

在“已选课程”列表中，前端使用最小请求体：

```json
{
  "clazzId": "<teachingClassId>",
  "selectedType": "1"
}
```

在“可选课程预览”卡片中，退课回调会额外带上课程 ID：

```json
{
  "courseId": "<courseId>",
  "clazzId": "<teachingClassId>",
  "selectedType": "1"
}
```

前端收到 `code === 200` 后展示返回文案（常见为 `退课成功！`），并重新请求列表；失败时保留页面状态并显示错误信息。本文档只记录调用逻辑，不执行该请求。

## 状态与余量

可选课程的 `selectedStatus` 和已选课程的 `status` 使用以下业务含义：

```text
0 未选
1 已取消/已退
2 失败
3 待审核/处理中
4 成功
```

页面展示余量时会把负数截断为 0。普通类型使用 `baseReceiveNum-courseSelectedNum`，跨专业使用 `addReceiveNum-courseSelectedNum`。已选课程使用 `selectCount` 计算。

## 时间和考试字段解析

`teachingTimePlace` 的格式是：

```text
教师;周次;地点,教师;周次;地点
```

每个逗号分隔项对应一个安排段。

`scheduleExamTime` 的格式是：

```text
考试名称,考试形式,考试时间;考试名称,考试形式,考试时间;
```

空项应忽略。

## 课程粒度

`courseNum` 是课程代码，不保证唯一。相同课程可能有多个教学班，因此保存课程安排时应保留：

- `courseNum` / `courseName`：课程层级。
- `teachingClassId` / `teachingClassNum`：教学班层级，作为安排和选课的主要标识。
- `teachingTimePlace`：教学班的多个上课安排。

## 本项目映射

本项目直接以 `events.schedule_json` 保存课程的标准化安排段，事件表不再保留旧的单段星期/分钟字段：

```ts
type ScheduleSegment = {
  id: string;
  weekStart: number;
  weekEnd: number;
  dayOfWeek: number; // 星期一为 0，星期日为 6
  inputMode: "period" | "time";
  startPeriod?: number;
  endPeriod?: number;
  startTime: string;
  endTime: string;
  teacher: string;
  location: string;
};
```

非连续周次通过多个安排段表示，例如 `1-8`、`10-10`、`11-17`。开发环境重建数据时不转换旧事件；旧表数据会随开发迁移清空。

日历保存 `first_week_date` 和可编辑的 `periods_json`。周视图根据第一周日期计算当前学期周次，只渲染有效安排段；节次模式根据日历节次表换算为具体时间。
