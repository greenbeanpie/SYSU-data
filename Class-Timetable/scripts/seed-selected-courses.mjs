const baseUrl = process.env.CLASS_TIMETABLE_TEST_URL ?? "http://127.0.0.1:8787";
const email = process.env.CLASS_TIMETABLE_DEV_USER ?? "dev@example.com";
const firstWeekDate = "2026-09-07";
const periods = [
  ["08:00", "08:45"], ["08:55", "09:40"], ["10:00", "10:45"], ["10:55", "11:40"],
  ["14:00", "14:45"], ["14:55", "15:40"], ["16:00", "16:45"], ["16:55", "17:40"],
  ["18:30", "19:15"], ["19:25", "20:10"], ["20:20", "21:05"], ["21:15", "22:00"]
].map(([startTime, endTime], index) => ({ period: index + 1, startTime, endTime }));

const headers = { Origin: baseUrl, ...(process.env.CLASS_TIMETABLE_DEV_USER ? { "X-Dev-User": email } : {}) };
const requestJson = async (path, options = {}) => {
  const response = await fetch(`${baseUrl}${path}`, { ...options, headers: { ...(options.body ? { "content-type": "application/json" } : {}), ...headers, ...(options.headers ?? {}) } });
  const body = await response.json();
  if (!response.ok) throw new Error(`${response.status}: ${JSON.stringify(body)}`);
  return body;
};

const periodSegment = (id, weekStart, weekEnd, dayOfWeek, startPeriod, endPeriod, teacher, location) => ({
  id, weekStart, weekEnd, dayOfWeek, inputMode: "period", startPeriod, endPeriod,
  startTime: periods[startPeriod - 1].startTime, endTime: periods[endPeriod - 1].endTime, teacher, location
});
const course = (id, name, category, segments) => ({
  mutationId: `seed-${id}`, type: "event.create", entityId: `selected-${id}`,
  payload: { calendarId: calendarId, name, category, scheduleSegments: segments }
});

const teacher = {
  math: "赖海容",
  score: "陈颖",
  programming: "黄敏",
  algebra: "朱彬",
  physics: "李廷勋",
  thought: "马铭骏",
  thoughtAlt: "罗嗣亮",
  literature: "邢亚南",
  psychology: "周晖",
  english: "罗颖"
};
const location = {
  math: "南校园 第五教学楼(逸夫楼)逸302",
  score: "南校园 艺术学院楼104栋407",
  programmingLecture: "南校园 第一教学楼1401",
  programmingLab: "南校园 园东区106栋106栋206室",
  algebra: "南校园 第五教学楼(逸夫楼)逸502",
  physics: "南校园 第一教学楼1308",
  thought: "南校园 第一教学楼1201",
  literature: "南校园 善思堂M527",
  psychology: "南校园 第六教学楼(392栋)6503",
  english: "南校园 第六教学楼(392栋)6207"
};

let calendarId;
const operations = () => [
  { mutationId: "seed-calendar-rename", type: "calendar.rename", entityId: calendarId, payload: { name: "2026-1 已选课程" } },
  { mutationId: "seed-calendar-settings", type: "calendar.settings.update", entityId: calendarId, payload: { firstWeekDate, periods } },
  course("ma189", "高等数学一（I）", "必修", [
    periodSegment("ma189-math-1", 1, 8, 0, 5, 6, teacher.math, location.math),
    periodSegment("ma189-math-2", 1, 8, 2, 5, 6, teacher.math, location.math),
    periodSegment("ma189-math-3", 1, 8, 4, 5, 6, teacher.math, location.math),
    periodSegment("ma189-math-4", 10, 10, 0, 5, 6, teacher.math, location.math),
    periodSegment("ma189-math-5", 10, 10, 2, 5, 6, teacher.math, location.math),
    periodSegment("ma189-math-6", 10, 10, 4, 5, 6, teacher.math, location.math),
    periodSegment("ma189-math-7", 11, 17, 0, 5, 6, teacher.math, location.math),
    periodSegment("ma189-math-8", 11, 17, 2, 5, 6, teacher.math, location.math)
  ]),
  course("ar034", "五线谱读谱视唱", "必修", [
    periodSegment("ar034-score-1", 1, 8, 2, 9, 11, teacher.score, location.score),
    periodSegment("ar034-score-2", 10, 13, 2, 9, 11, teacher.score, location.score)
  ]),
  course("ise113", "程序设计基础（含实验）", "必修", [
    periodSegment("ise113-programming-1", 1, 17, 1, 5, 6, teacher.programming, location.programmingLecture),
    periodSegment("ise113-programming-2", 1, 17, 2, 1, 2, teacher.programming, location.programmingLab)
  ]),
  course("ise130", "线性代数", "必修", [
    periodSegment("ise130-algebra-1", 1, 9, 0, 9, 10, teacher.algebra, location.algebra),
    periodSegment("ise130-algebra-2", 1, 17, 4, 3, 4, teacher.algebra, location.algebra)
  ]),
  course("ise143", "大学物理（工）", "必修", [
    periodSegment("ise143-physics-1", 1, 17, 0, 1, 2, teacher.physics, location.physics),
    periodSegment("ise143-physics-2", 1, 17, 3, 3, 4, teacher.physics, location.physics)
  ]),
  course("mar123", "习近平新时代中国特色社会主义思想概论", "必修", [
    periodSegment("mar123-thought-1", 1, 8, 1, 9, 11, teacher.thought, location.thought),
    periodSegment("mar123-thought-2", 10, 10, 1, 9, 11, teacher.thought, location.thought),
    periodSegment("mar123-thought-3", 11, 11, 1, 9, 11, teacher.thoughtAlt, location.thought),
    periodSegment("mar123-thought-4", 12, 17, 1, 9, 11, teacher.thought, location.thought)
  ]),
  course("fl1248", "文本细读与实证研究——日本经典文学作品的阅读与批评方法", "选修", [
    periodSegment("fl1248-literature-1", 1, 8, 3, 9, 11, teacher.literature, location.literature),
    periodSegment("fl1248-literature-2", 10, 12, 3, 9, 11, teacher.literature, location.literature)
  ]),
  course("pub1601", "心理健康教育（上）", "必修", [
    periodSegment("pub1601-psychology", 15, 15, 4, 5, 8, teacher.psychology, location.psychology)
  ]),
  course("fl1200", "英语学术交流", "必修", [
    periodSegment("fl1200-english-1", 1, 8, 0, 7, 8, teacher.english, location.english),
    periodSegment("fl1200-english-2", 10, 17, 0, 7, 8, teacher.english, location.english)
  ])
];

const state = await requestJson("/api/state", { headers });
calendarId = state.calendars[0]?.id;
if (!calendarId) throw new Error("本地没有可用日历。");
const result = await requestJson("/api/sync", { method: "POST", headers, body: JSON.stringify({ operations: operations() }) });
if (result.rejected.length) throw new Error(JSON.stringify(result.rejected));
console.log(`已写入 ${result.state.events.length} 门有固定上课安排的已选课程。PUB121 军事课未写入课表：教务页面未提供 regular teachingTimePlace。`);
