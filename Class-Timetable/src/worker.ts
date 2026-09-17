import { sendPushNotification, WebPushError, type PushSubscriptionData, topicFromString } from "@mmmike/web-push/send";

interface Env {
  DB: D1Database;
  ASSETS: Fetcher;
  ENVIRONMENT?: string;
  APP_ORIGIN?: string;
  ACCESS_TEAM_DOMAIN?: string;
  ACCESS_AUDIENCE?: string;
  VAPID_PUBLIC_KEY?: string;
  VAPID_PRIVATE_KEY?: string;
  VAPID_SUBJECT?: string;
  NOTIFICATION_TIME_ZONE?: string;
  NOTIFICATION_ADMIN_EMAILS?: string;
}

type User = { id: string; email: string };

type CalendarRow = {
  id: string;
  name: string;
  accent: string;
  firstWeekDate: string;
  periodsJson: string;
  createdAt: number;
  updatedAt: number;
};

type Period = { period: number; startTime: string; endTime: string };

type ScheduleSegment = {
  id: string;
  weekStart: number;
  weekEnd: number;
  dayOfWeek: number;
  inputMode: "period" | "time";
  startPeriod?: number;
  endPeriod?: number;
  startTime: string;
  endTime: string;
  teacher: string;
  location: string;
};

type EventRow = {
  id: string;
  calendarId: string;
  name: string;
  category: string;
  createdAt: number;
  updatedAt: number;
  reminderMinutes: number | null;
  scheduleJson: string;
};

type Mutation = {
  mutationId: string;
  type: string;
  entityId?: string;
  payload?: unknown;
  baseUpdatedAt?: number;
};

type EventPayload = {
  calendarId: string;
  name: string;
  category: "必修" | "选修" | "实践";
  reminderMinutes?: number | null;
  scheduleSegments: ScheduleSegment[];
};

type NotificationState = {
  enabled: boolean;
  defaultAdvanceMinutes: number;
  publicKey: string | null;
  serverBlocked: boolean;
};

type JwtPayload = {
  aud?: string | string[];
  email?: string;
  exp?: number;
  iss?: string;
  nbf?: number;
  sub?: string;
};

type JwtHeader = { alg?: string; kid?: string };
type AccessJwk = JsonWebKey & { kid?: string };

const APP_HOST = "timetable.greenbp.dpdns.org";
const CATEGORY_VALUES = new Set(["必修", "选修", "实践"]);
const DEFAULT_FIRST_WEEK_DATE = "2026-09-07";
const DEFAULT_PERIODS: Period[] = [
  { period: 1, startTime: "08:00", endTime: "08:45" }, { period: 2, startTime: "08:55", endTime: "09:40" },
  { period: 3, startTime: "10:00", endTime: "10:45" }, { period: 4, startTime: "10:55", endTime: "11:40" },
  { period: 5, startTime: "14:00", endTime: "14:45" }, { period: 6, startTime: "14:55", endTime: "15:40" },
  { period: 7, startTime: "16:00", endTime: "16:45" }, { period: 8, startTime: "16:55", endTime: "17:40" },
  { period: 9, startTime: "18:30", endTime: "19:15" }, { period: 10, startTime: "19:25", endTime: "20:10" },
  { period: 11, startTime: "20:20", endTime: "21:05" }, { period: 12, startTime: "21:15", endTime: "22:00" }
];
class HttpError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
  status,
  headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" }
});

const errorResponse = (error: unknown) => {
  if (error instanceof HttpError) return json({ error: { code: error.code, message: error.message } }, error.status);
  console.error(JSON.stringify({ event: "request_error", message: error instanceof Error ? error.message : "unknown" }));
  return json({ error: { code: "INTERNAL_ERROR", message: "服务器暂时无法处理请求。" } }, 500);
};

const requireString = (value: unknown, label: string, maxLength: number) => {
  if (typeof value !== "string") throw new HttpError(422, "INVALID_FIELD", `${label}不能为空。`);
  const result = value.trim();
  if (!result || result.length > maxLength) throw new HttpError(422, "INVALID_FIELD", `${label}格式不正确。`);
  return result;
};

const parseTime = (value: unknown, label: string) => {
  const text = requireString(value, label, 5);
  const match = /^(?:[01]\d|2[0-3]):[0-5]\d$/.exec(text);
  if (!match) throw new HttpError(422, "INVALID_TIME", `${label}必须使用 HH:mm 格式。`);
  const [hours, minutes] = text.split(":").map(Number);
  return hours * 60 + minutes;
};

const minutesToTime = (minutes: number) => `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;

const isIsoDate = (value: string) => {
  const date = new Date(`${value}T00:00:00Z`);
  return /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(date.getTime());
};

const normalisePeriods = (value: unknown): Period[] => {
  const source = value === undefined || value === null ? DEFAULT_PERIODS : value;
  if (!Array.isArray(source) || source.length !== 12) throw new HttpError(422, "INVALID_PERIODS", "节次表必须包含 12 个节次。");
  const periods = source.map((item, index) => {
    if (!item || typeof item !== "object") throw new HttpError(422, "INVALID_PERIODS", "节次表格式不正确。");
    const record = item as Record<string, unknown>;
    const period = record.period === undefined ? index + 1 : record.period;
    if (typeof period !== "number" || !Number.isInteger(period) || period !== index + 1) throw new HttpError(422, "INVALID_PERIODS", "节次编号必须从 1 到 12 连续排列。");
    const startTime = requireString(record.startTime, `第${period}节开始时间`, 5);
    const endTime = requireString(record.endTime, `第${period}节结束时间`, 5);
    if (parseTime(startTime, "节次开始时间") >= parseTime(endTime, "节次结束时间")) throw new HttpError(422, "INVALID_PERIODS", "节次结束时间必须晚于开始时间。");
    return { period, startTime: minutesToTime(parseTime(startTime, "节次开始时间")), endTime: minutesToTime(parseTime(endTime, "节次结束时间")) };
  });
  for (let index = 1; index < periods.length; index += 1) {
    if (parseTime(periods[index - 1].endTime, "节次结束时间") > parseTime(periods[index].startTime, "节次开始时间")) throw new HttpError(422, "INVALID_PERIODS", "相邻节次不能重叠。");
  }
  return periods;
};

const normaliseFirstWeekDate = (value: unknown) => {
  const date = requireString(value ?? DEFAULT_FIRST_WEEK_DATE, "第一周日期", 10);
  if (!isIsoDate(date)) throw new HttpError(422, "INVALID_FIRST_WEEK", "第一周日期必须使用 YYYY-MM-DD 格式。");
  const weekday = new Date(`${date}T00:00:00Z`).getUTCDay();
  if (weekday !== 1) throw new HttpError(422, "INVALID_FIRST_WEEK", "第一周日期必须是星期一。");
  return date;
};

const normaliseScheduleSegments = (value: unknown): ScheduleSegment[] => {
  const source = value;
  if (!Array.isArray(source) || source.length === 0 || source.length > 32) throw new HttpError(422, "INVALID_SCHEDULE", "课程至少需要一个、最多支持 32 个上课安排段。");
  return source.map((item, index) => {
    if (!item || typeof item !== "object") throw new HttpError(422, "INVALID_SCHEDULE", "上课安排段格式不正确。");
    const record = item as Record<string, unknown>;
    const weekStart = record.weekStart;
    const weekEnd = record.weekEnd;
    const dayOfWeek = record.dayOfWeek;
    if (![weekStart, weekEnd].every(number => typeof number === "number" && Number.isInteger(number) && number >= 1 && number <= 52) || (weekStart as number) > (weekEnd as number)) throw new HttpError(422, "INVALID_WEEKS", "周次必须是 1 到 52 且起始周不能晚于结束周。");
    if (typeof dayOfWeek !== "number" || !Number.isInteger(dayOfWeek) || dayOfWeek < 0 || dayOfWeek > 6) throw new HttpError(422, "INVALID_DAY", "上课日期不正确。");
    const inputMode = record.inputMode === "period" ? "period" : record.inputMode === "time" ? "time" : null;
    if (!inputMode) throw new HttpError(422, "INVALID_SCHEDULE", "时间输入模式不正确。");
    const startTime = requireString(record.startTime, "安排段开始时间", 5);
    const endTime = requireString(record.endTime, "安排段结束时间", 5);
    const startMinute = parseTime(startTime, "安排段开始时间");
    const endMinute = parseTime(endTime, "安排段结束时间");
    if (startMinute >= endMinute) throw new HttpError(422, "INVALID_TIME_RANGE", "结束时间必须晚于开始时间。");
    const startPeriod = record.startPeriod;
    const endPeriod = record.endPeriod;
    if (inputMode === "period" && (![startPeriod, endPeriod].every(number => typeof number === "number" && Number.isInteger(number) && number >= 1 && number <= 12) || (startPeriod as number) > (endPeriod as number))) throw new HttpError(422, "INVALID_PERIOD_RANGE", "节次必须是 1 到 12 且起始节不能晚于结束节。");
    return {
      id: typeof record.id === "string" && record.id.trim() ? record.id.trim().slice(0, 80) : `segment-${index + 1}`,
      weekStart: weekStart as number,
      weekEnd: weekEnd as number,
      dayOfWeek: dayOfWeek as number,
      inputMode,
      ...(inputMode === "period" ? { startPeriod: startPeriod as number, endPeriod: endPeriod as number } : {}),
      startTime: minutesToTime(startMinute),
      endTime: minutesToTime(endMinute),
      teacher: typeof record.teacher === "string" ? record.teacher.trim().slice(0, 80) : "",
      location: typeof record.location === "string" ? record.location.trim().slice(0, 120) : ""
    };
  });
};

const parseStoredSegments = (scheduleJson: string) => normaliseScheduleSegments(JSON.parse(scheduleJson));

const resolvePeriodTimes = (segments: ScheduleSegment[], periods: Period[]) => segments.map(segment => {
  if (segment.inputMode !== "period") return segment;
  const start = periods[segment.startPeriod! - 1];
  const end = periods[segment.endPeriod! - 1];
  if (!start || !end) throw new HttpError(422, "INVALID_PERIOD_RANGE", "安排段使用了未配置的节次。");
  return { ...segment, startTime: start.startTime, endTime: end.endTime };
});

const normaliseEvent = (value: unknown): EventPayload => {
  if (!value || typeof value !== "object") throw new HttpError(422, "INVALID_EVENT", "日程数据格式不正确。");
  const record = value as Record<string, unknown>;
  const category = requireString(record.category, "课程类别", 3);
  if (!CATEGORY_VALUES.has(category)) throw new HttpError(422, "INVALID_CATEGORY", "课程类别不正确。");
  const reminderValue = record.reminderMinutes;
  const reminderMinutes = reminderValue === undefined || reminderValue === null || reminderValue === "" ? null : reminderValue;
  if (reminderMinutes !== null && (typeof reminderMinutes !== "number" || !Number.isInteger(reminderMinutes) || reminderMinutes < 0 || reminderMinutes > 180)) {
    throw new HttpError(422, "INVALID_REMINDER", "单节课提醒时间必须是 0 到 180 分钟。");
  }
  const scheduleSegments = normaliseScheduleSegments(record.scheduleSegments);
  return {
    calendarId: requireString(record.calendarId, "日历", 80),
    name: requireString(record.name, "日程名称", 80),
    category: category as EventPayload["category"],
    reminderMinutes,
    scheduleSegments
  };
};

const fromBase64Url = (value: string) => {
  const padded = value.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(value.length / 4) * 4, "=");
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
};

const decodeJsonPart = <T>(value: string) => JSON.parse(new TextDecoder().decode(fromBase64Url(value))) as T;

const stableId = async (value: string) => {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, "0")).join("").slice(0, 32);
};

const getAccessUser = async (request: Request, env: Env): Promise<User> => {
  const token = request.headers.get("Cf-Access-Jwt-Assertion");
  const requestHost = new URL(request.url).hostname;
  if (env.ENVIRONMENT !== "production") {
    const devEmail = request.headers.get("X-Dev-User")?.trim().toLowerCase();
    if (devEmail && /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(devEmail)) {
      return { id: `local-development-user:${devEmail}`, email: devEmail };
    }
  }
  const isCanonicalProductionHost = env.ENVIRONMENT === "production" && requestHost === APP_HOST;
  if (!token && !isCanonicalProductionHost) {
    return { id: "local-development-user", email: "dev@example.com" };
  }
  if (!token) throw new HttpError(401, "AUTH_REQUIRED", "需要通过 Cloudflare Access 登录。");
  const parts = token.split(".");
  if (parts.length !== 3) throw new HttpError(401, "INVALID_ACCESS_TOKEN", "Access 身份令牌无效。");
  const [encodedHeader, encodedPayload, encodedSignature] = parts;
  const header = decodeJsonPart<JwtHeader>(encodedHeader);
  const payload = decodeJsonPart<JwtPayload>(encodedPayload);
  const teamDomain = env.ACCESS_TEAM_DOMAIN?.replace(/\/$/, "");
  const audience = env.ACCESS_AUDIENCE;
  if (!teamDomain || !audience || header.alg !== "RS256" || !header.kid || payload.iss !== teamDomain || !payload.sub || !payload.email) {
    throw new HttpError(401, "INVALID_ACCESS_TOKEN", "Access 身份令牌配置不完整。");
  }
  const now = Math.floor(Date.now() / 1000);
  const tokenAudience = Array.isArray(payload.aud) ? payload.aud : [payload.aud];
  if (!tokenAudience.includes(audience) || typeof payload.exp !== "number" || payload.exp <= now || (typeof payload.nbf === "number" && payload.nbf > now)) {
    throw new HttpError(401, "INVALID_ACCESS_TOKEN", "Access 身份令牌已过期或不匹配。");
  }
  const certsResponse = await fetch(`${teamDomain}/cdn-cgi/access/certs`, { cf: { cacheTtl: 300, cacheEverything: true } });
  if (!certsResponse.ok) throw new HttpError(503, "ACCESS_KEYS_UNAVAILABLE", "暂时无法验证 Access 身份。");
  const certs = await certsResponse.json() as { keys?: AccessJwk[] };
  const key = certs.keys?.find(candidate => candidate.kid === header.kid);
  if (!key) throw new HttpError(401, "INVALID_ACCESS_TOKEN", "找不到 Access 签名密钥。");
  const cryptoKey = await crypto.subtle.importKey("jwk", key, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
  const valid = await crypto.subtle.verify(
    { name: "RSASSA-PKCS1-v1_5" },
    cryptoKey,
    fromBase64Url(encodedSignature),
    new TextEncoder().encode(`${encodedHeader}.${encodedPayload}`)
  );
  if (!valid) throw new HttpError(401, "INVALID_ACCESS_TOKEN", "Access 身份令牌签名无效。");
  return { id: payload.sub, email: payload.email.toLowerCase() };
};

const ensureUser = async (db: D1Database, user: User) => {
  const now = Date.now();
  await db.prepare("INSERT INTO users(id, email, created_at, updated_at) VALUES (?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET email = excluded.email, updated_at = excluded.updated_at")
    .bind(user.id, user.email, now, now).run();
  await db.prepare("INSERT OR IGNORE INTO notification_preferences(owner_id, enabled, default_advance_minutes, updated_at) VALUES (?, 0, 10, ?)")
    .bind(user.id, now).run();
  let calendar = await db.prepare("SELECT id FROM calendars WHERE owner_id = ? AND deleted_at IS NULL ORDER BY updated_at DESC LIMIT 1").bind(user.id).first<{ id: string }>();
  if (!calendar) {
    const calendarId = crypto.randomUUID();
    await db.prepare("INSERT INTO calendars(id, owner_id, name, accent, first_week_date, periods_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)").bind(calendarId, user.id, "我的日历", "#2997ff", DEFAULT_FIRST_WEEK_DATE, JSON.stringify(DEFAULT_PERIODS), now, now).run();
    calendar = { id: calendarId };
  }
  const preference = await db.prepare("SELECT active_calendar_id AS activeCalendarId FROM calendar_preferences WHERE owner_id = ?").bind(user.id).first<{ activeCalendarId: string }>();
  const activeExists = preference && await db.prepare("SELECT id FROM calendars WHERE id = ? AND owner_id = ? AND deleted_at IS NULL").bind(preference.activeCalendarId, user.id).first<{ id: string }>();
  if (!activeExists) await db.prepare("INSERT INTO calendar_preferences(owner_id, active_calendar_id, updated_at) VALUES (?, ?, ?) ON CONFLICT(owner_id) DO UPDATE SET active_calendar_id = excluded.active_calendar_id, updated_at = excluded.updated_at").bind(user.id, calendar.id, now).run();
};

const readNotificationState = async (db: D1Database, user: User, env: Env): Promise<NotificationState> => {
  const preference = await db.prepare("SELECT enabled, default_advance_minutes AS defaultAdvanceMinutes, server_blocked AS serverBlocked FROM notification_preferences WHERE owner_id = ?")
    .bind(user.id).first<{ enabled: number; defaultAdvanceMinutes: number; serverBlocked: number }>();
  return {
    enabled: preference?.enabled === 1 && preference.serverBlocked !== 1,
    defaultAdvanceMinutes: preference?.defaultAdvanceMinutes ?? 10,
    publicKey: env.VAPID_PUBLIC_KEY ?? null,
    serverBlocked: preference?.serverBlocked === 1
  };
};

const readState = async (db: D1Database, user: User, env: Env) => {
  const calendars = (await db.prepare("SELECT id, name, accent, first_week_date AS firstWeekDate, periods_json AS periodsJson, created_at AS createdAt, updated_at AS updatedAt FROM calendars WHERE owner_id = ? AND deleted_at IS NULL ORDER BY created_at ASC").bind(user.id).all<CalendarRow>()).results;
  const events = (await db.prepare("SELECT e.id, e.calendar_id AS calendarId, e.name, e.category, e.created_at AS createdAt, e.updated_at AS updatedAt, e.reminder_minutes AS reminderMinutes, e.schedule_json AS scheduleJson FROM events e JOIN calendars c ON c.id = e.calendar_id WHERE e.owner_id = ? AND e.deleted_at IS NULL AND c.deleted_at IS NULL ORDER BY e.name").bind(user.id).all<EventRow>()).results;
  const preference = await db.prepare("SELECT active_calendar_id AS activeCalendarId, updated_at AS updatedAt FROM calendar_preferences WHERE owner_id = ?").bind(user.id).first<{ activeCalendarId: string; updatedAt: number }>();
  return {
    user: { email: user.email },
    activeCalendarId: preference?.activeCalendarId ?? calendars[0]?.id ?? null,
    calendars: calendars.map(calendar => ({ ...calendar, periods: (() => { try { return normalisePeriods(JSON.parse(calendar.periodsJson)); } catch { return DEFAULT_PERIODS; } })(), periodsJson: undefined })),
    events: events.map(event => ({ ...event, scheduleSegments: parseStoredSegments(event.scheduleJson), scheduleJson: undefined })),
    notifications: await readNotificationState(db, user, env),
    serverClock: Math.max(Date.now(), preference?.updatedAt ?? 0, ...calendars.map(calendar => calendar.updatedAt), ...events.map(event => event.updatedAt))
  };
};

const ensureJsonRequest = async (request: Request) => {
  const length = Number(request.headers.get("content-length") ?? 0);
  if (length > 256_000) throw new HttpError(413, "PAYLOAD_TOO_LARGE", "同步数据过大。");
  if (!request.headers.get("content-type")?.includes("application/json")) throw new HttpError(415, "JSON_REQUIRED", "请求必须使用 JSON。");
  try { return JSON.parse(await request.text()) as unknown; } catch { throw new HttpError(400, "INVALID_JSON", "请求数据不是有效 JSON。"); }
};

const requireBase64Url = (value: unknown, label: string, maxLength: number) => {
  const result = requireString(value, label, maxLength);
  if (!/^[A-Za-z0-9_-]+$/.test(result)) throw new HttpError(422, "INVALID_SUBSCRIPTION", `${label}格式不正确。`);
  return result;
};

const isPushHostAllowed = (hostname: string) => hostname === "fcm.googleapis.com" || hostname.endsWith(".fcm.googleapis.com") || hostname === "updates.push.services.mozilla.com" || hostname.endsWith(".push.services.mozilla.com") || hostname === "web.push.apple.com" || hostname.endsWith(".push.apple.com") || hostname.endsWith(".notify.windows.com");

const requirePushSubscription = (value: unknown): PushSubscriptionData => {
  if (!value || typeof value !== "object") throw new HttpError(422, "INVALID_SUBSCRIPTION", "推送订阅数据格式不正确。");
  const record = value as Record<string, unknown>;
  const endpoint = requireString(record.endpoint, "推送端点", 2048);
  let endpointUrl: URL;
  try { endpointUrl = new URL(endpoint); } catch { throw new HttpError(422, "INVALID_SUBSCRIPTION", "推送端点格式不正确。"); }
  if (endpointUrl.protocol !== "https:" || !isPushHostAllowed(endpointUrl.hostname)) throw new HttpError(422, "INVALID_SUBSCRIPTION", "推送端点不受支持。");
  const keys = record.keys;
  if (!keys || typeof keys !== "object") throw new HttpError(422, "INVALID_SUBSCRIPTION", "推送密钥缺失。");
  const keyRecord = keys as Record<string, unknown>;
  return { endpoint, keys: { p256dh: requireBase64Url(keyRecord.p256dh, "p256dh", 200), auth: requireBase64Url(keyRecord.auth, "auth", 100) } };
};

const requireNotificationPreferences = (value: unknown) => {
  if (!value || typeof value !== "object") throw new HttpError(422, "INVALID_NOTIFICATION_SETTINGS", "提醒设置格式不正确。");
  const record = value as Record<string, unknown>;
  const defaultAdvanceMinutes = record.defaultAdvanceMinutes;
  if (typeof defaultAdvanceMinutes !== "number" || !Number.isInteger(defaultAdvanceMinutes) || defaultAdvanceMinutes < 0 || defaultAdvanceMinutes > 180) throw new HttpError(422, "INVALID_NOTIFICATION_SETTINGS", "默认提前时间必须是 0 到 180 分钟。");
  if (typeof record.enabled !== "boolean") throw new HttpError(422, "INVALID_NOTIFICATION_SETTINGS", "提醒开关设置不正确。");
  return { enabled: record.enabled, defaultAdvanceMinutes };
};

const requireNotificationAdmin = (user: User, env: Env) => {
  const admins = (env.NOTIFICATION_ADMIN_EMAILS ?? "").split(",").map(email => email.trim().toLowerCase()).filter(Boolean);
  if (!admins.includes(user.email.toLowerCase())) throw new HttpError(403, "ADMIN_REQUIRED", "只有通知管理员可以执行此操作。");
};

const requireAdminNotificationTarget = (value: unknown) => {
  if (!value || typeof value !== "object") throw new HttpError(422, "INVALID_ADMIN_TARGET", "管理目标格式不正确。");
  const record = value as Record<string, unknown>;
  const scope = record.scope;
  if (scope !== "user" && scope !== "device") throw new HttpError(422, "INVALID_ADMIN_TARGET", "管理范围必须是 user 或 device。");
  return { scope, email: scope === "user" ? requireString(record.email, "用户邮箱", 320).toLowerCase() : null, subscriptionId: scope === "device" ? requireString(record.subscriptionId, "设备订阅 ID", 100) : null };
};

const assertSameOrigin = (request: Request, env: Env) => {
  if (env.ENVIRONMENT !== "production") return;
  const origin = request.headers.get("origin");
  if (!origin) return;
  const expected = env.APP_ORIGIN ?? `https://${APP_HOST}`;
  const requestHost = new URL(request.url).hostname;
  const local = requestHost === "localhost" || requestHost === "127.0.0.1";
  if (origin !== expected && !local) throw new HttpError(403, "ORIGIN_DENIED", "请求来源不受信任。");
};

const requireMutation = (value: unknown): Mutation => {
  if (!value || typeof value !== "object") throw new HttpError(422, "INVALID_MUTATION", "同步操作格式不正确。");
  const record = value as Record<string, unknown>;
  const mutationId = requireString(record.mutationId, "mutationId", 100);
  const type = requireString(record.type, "操作类型", 40);
  const entityId = typeof record.entityId === "string" ? record.entityId.trim() : undefined;
  if (entityId && entityId.length > 100) throw new HttpError(422, "INVALID_MUTATION", "实体 ID 格式不正确。");
  return { mutationId, type, entityId, payload: record.payload, baseUpdatedAt: typeof record.baseUpdatedAt === "number" ? record.baseUpdatedAt : undefined };
};

const markReceipt = (db: D1Database, userId: string, mutationId: string, now: number) => db.prepare("INSERT INTO mutation_receipts(owner_id, mutation_id, applied_at) VALUES (?, ?, ?)").bind(userId, mutationId, now);

const ensureCalendarOwner = async (db: D1Database, userId: string, calendarId: string) => {
  const calendar = await db.prepare("SELECT id FROM calendars WHERE id = ? AND owner_id = ? AND deleted_at IS NULL").bind(calendarId, userId).first<{ id: string }>();
  if (!calendar) throw new HttpError(404, "CALENDAR_NOT_FOUND", "日历不存在或已删除。");
};

const applyMutation = async (db: D1Database, user: User, mutation: Mutation) => {
  const receipt = await db.prepare("SELECT mutation_id AS mutationId FROM mutation_receipts WHERE owner_id = ? AND mutation_id = ?").bind(user.id, mutation.mutationId).first<{ mutationId: string }>();
  if (receipt) return "skipped" as const;
  const now = Date.now();
  switch (mutation.type) {
    case "calendar.create": {
      const payload = mutation.payload as Record<string, unknown> | undefined;
      const calendarId = mutation.entityId ?? crypto.randomUUID();
      const name = requireString(payload?.name, "日历名称", 80);
      const accent = typeof payload?.accent === "string" && /^#[\da-f]{6}$/i.test(payload.accent) ? payload.accent : "#2997ff";
      const firstWeekDate = normaliseFirstWeekDate(payload?.firstWeekDate);
      const periods = normalisePeriods(payload?.periods);
      const existing = await db.prepare("SELECT owner_id AS ownerId FROM calendars WHERE id = ?").bind(calendarId).first<{ ownerId: string }>();
      if (existing && existing.ownerId !== user.id) throw new HttpError(403, "FORBIDDEN", "无权操作该日历。");
      if (existing) throw new HttpError(409, "CALENDAR_EXISTS", "日历 ID 已存在。");
      await db.batch([
        db.prepare("INSERT INTO calendars(id, owner_id, name, accent, first_week_date, periods_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)").bind(calendarId, user.id, name, accent, firstWeekDate, JSON.stringify(periods), now, now),
        markReceipt(db, user.id, mutation.mutationId, now)
      ]);
      return "applied" as const;
    }
    case "calendar.rename": {
      if (!mutation.entityId) throw new HttpError(422, "INVALID_MUTATION", "缺少日历 ID。");
      const payload = mutation.payload as Record<string, unknown> | undefined;
      const name = requireString(payload?.name, "日历名称", 80);
      await ensureCalendarOwner(db, user.id, mutation.entityId);
      await db.batch([
        db.prepare("UPDATE calendars SET name = ?, updated_at = ? WHERE id = ? AND owner_id = ? AND deleted_at IS NULL").bind(name, now, mutation.entityId, user.id),
        markReceipt(db, user.id, mutation.mutationId, now)
      ]);
      return "applied" as const;
    }
    case "calendar.settings.update": {
      if (!mutation.entityId) throw new HttpError(422, "INVALID_MUTATION", "缺少日历 ID。");
      const payload = mutation.payload as Record<string, unknown> | undefined;
      const firstWeekDate = normaliseFirstWeekDate(payload?.firstWeekDate);
      const periods = normalisePeriods(payload?.periods);
      await ensureCalendarOwner(db, user.id, mutation.entityId);
      const existingEvents = (await db.prepare("SELECT id, schedule_json AS scheduleJson FROM events WHERE calendar_id = ? AND owner_id = ? AND deleted_at IS NULL").bind(mutation.entityId, user.id).all<{ id: string; scheduleJson: string }>()).results;
      const statements: D1PreparedStatement[] = [db.prepare("UPDATE calendars SET first_week_date = ?, periods_json = ?, updated_at = ? WHERE id = ? AND owner_id = ? AND deleted_at IS NULL").bind(firstWeekDate, JSON.stringify(periods), now, mutation.entityId, user.id)];
      existingEvents.forEach(event => {
        const segments = resolvePeriodTimes(parseStoredSegments(event.scheduleJson), periods);
        statements.push(db.prepare("UPDATE events SET schedule_json = ?, updated_at = ? WHERE id = ? AND owner_id = ? AND deleted_at IS NULL").bind(JSON.stringify(segments), now, event.id, user.id));
      });
      statements.push(markReceipt(db, user.id, mutation.mutationId, now));
      await db.batch(statements);
      return "applied" as const;
    }
    case "calendar.activate": {
      if (!mutation.entityId) throw new HttpError(422, "INVALID_MUTATION", "缺少日历 ID。");
      await ensureCalendarOwner(db, user.id, mutation.entityId);
      await db.batch([
        db.prepare("INSERT INTO calendar_preferences(owner_id, active_calendar_id, updated_at) VALUES (?, ?, ?) ON CONFLICT(owner_id) DO UPDATE SET active_calendar_id = excluded.active_calendar_id, updated_at = excluded.updated_at").bind(user.id, mutation.entityId, now),
        markReceipt(db, user.id, mutation.mutationId, now)
      ]);
      return "applied" as const;
    }
    case "calendar.delete": {
      if (!mutation.entityId) throw new HttpError(422, "INVALID_MUTATION", "缺少日历 ID。");
      const calendars = (await db.prepare("SELECT id FROM calendars WHERE owner_id = ? AND deleted_at IS NULL ORDER BY updated_at DESC").bind(user.id).all<{ id: string }>()).results;
      if (calendars.length <= 1) throw new HttpError(409, "LAST_CALENDAR", "至少需要保留一个日历。");
      await ensureCalendarOwner(db, user.id, mutation.entityId);
      const preference = await db.prepare("SELECT active_calendar_id AS activeCalendarId FROM calendar_preferences WHERE owner_id = ?").bind(user.id).first<{ activeCalendarId: string }>();
      const fallback = calendars.find(calendar => calendar.id !== mutation.entityId)?.id;
      const statements: D1PreparedStatement[] = [
        db.prepare("UPDATE calendars SET deleted_at = ?, updated_at = ? WHERE id = ? AND owner_id = ? AND deleted_at IS NULL").bind(now, now, mutation.entityId, user.id),
        db.prepare("UPDATE events SET deleted_at = ?, updated_at = ? WHERE calendar_id = ? AND owner_id = ? AND deleted_at IS NULL").bind(now, now, mutation.entityId, user.id),
        markReceipt(db, user.id, mutation.mutationId, now)
      ];
      if (preference?.activeCalendarId === mutation.entityId && fallback) statements.splice(2, 0, db.prepare("UPDATE calendar_preferences SET active_calendar_id = ?, updated_at = ? WHERE owner_id = ?").bind(fallback, now, user.id));
      await db.batch(statements);
      return "applied" as const;
    }
    case "event.create": {
      if (!mutation.entityId) throw new HttpError(422, "INVALID_MUTATION", "缺少日程 ID。");
      const event = normaliseEvent(mutation.payload);
      await ensureCalendarOwner(db, user.id, event.calendarId);
      const calendar = await db.prepare("SELECT periods_json AS periodsJson FROM calendars WHERE id = ? AND owner_id = ? AND deleted_at IS NULL").bind(event.calendarId, user.id).first<{ periodsJson: string }>();
      const scheduleSegments = resolvePeriodTimes(event.scheduleSegments, normalisePeriods(JSON.parse(calendar?.periodsJson ?? "[]")));
      const existing = await db.prepare("SELECT owner_id AS ownerId FROM events WHERE id = ?").bind(mutation.entityId).first<{ ownerId: string }>();
      if (existing && existing.ownerId !== user.id) throw new HttpError(403, "FORBIDDEN", "无权操作该日程。");
      if (existing) throw new HttpError(409, "EVENT_EXISTS", "日程 ID 已存在。");
      await db.batch([
        db.prepare("INSERT INTO events(id, owner_id, calendar_id, name, category, reminder_minutes, schedule_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)").bind(mutation.entityId, user.id, event.calendarId, event.name, event.category, event.reminderMinutes ?? null, JSON.stringify(scheduleSegments), now, now),
        markReceipt(db, user.id, mutation.mutationId, now)
      ]);
      return "applied" as const;
    }
    case "event.update": {
      if (!mutation.entityId) throw new HttpError(422, "INVALID_MUTATION", "缺少日程 ID。");
      const event = normaliseEvent(mutation.payload);
      await ensureCalendarOwner(db, user.id, event.calendarId);
      const calendar = await db.prepare("SELECT periods_json AS periodsJson FROM calendars WHERE id = ? AND owner_id = ? AND deleted_at IS NULL").bind(event.calendarId, user.id).first<{ periodsJson: string }>();
      const scheduleSegments = resolvePeriodTimes(event.scheduleSegments, normalisePeriods(JSON.parse(calendar?.periodsJson ?? "[]")));
      const existing = await db.prepare("SELECT id FROM events WHERE id = ? AND owner_id = ? AND deleted_at IS NULL").bind(mutation.entityId, user.id).first<{ id: string }>();
      if (!existing) throw new HttpError(404, "EVENT_NOT_FOUND", "日程不存在或已删除。");
      await db.batch([
        db.prepare("UPDATE events SET calendar_id = ?, name = ?, category = ?, reminder_minutes = ?, schedule_json = ?, updated_at = ? WHERE id = ? AND owner_id = ? AND deleted_at IS NULL").bind(event.calendarId, event.name, event.category, event.reminderMinutes ?? null, JSON.stringify(scheduleSegments), now, mutation.entityId, user.id),
        markReceipt(db, user.id, mutation.mutationId, now)
      ]);
      return "applied" as const;
    }
    case "event.delete": {
      if (!mutation.entityId) throw new HttpError(422, "INVALID_MUTATION", "缺少日程 ID。");
      const existing = await db.prepare("SELECT id FROM events WHERE id = ? AND owner_id = ?").bind(mutation.entityId, user.id).first<{ id: string }>();
      if (!existing) throw new HttpError(404, "EVENT_NOT_FOUND", "日程不存在。");
      await db.batch([
        db.prepare("UPDATE events SET deleted_at = ?, updated_at = ? WHERE id = ? AND owner_id = ? AND deleted_at IS NULL").bind(now, now, mutation.entityId, user.id),
        markReceipt(db, user.id, mutation.mutationId, now)
      ]);
      return "applied" as const;
    }
    default:
      throw new HttpError(422, "UNKNOWN_MUTATION", `不支持的同步操作：${mutation.type}`);
  }
};

type ReminderRow = {
  ownerId: string;
  eventId: string;
  eventName: string;
  firstWeekDate: string;
  scheduleJson: string;
  reminderMinutes: number | null;
  defaultAdvanceMinutes: number;
  endpoint: string;
  p256dh: string;
  auth: string;
  subscriptionId: string;
};

const localDateTime = (date: Date, timeZone: string) => {
  const parts = new Intl.DateTimeFormat("en-US", { timeZone, weekday: "short", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(date);
  const values = Object.fromEntries(parts.filter(part => part.type !== "literal").map(part => [part.type, part.value]));
  const weekday = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].indexOf(values.weekday);
  return { year: Number(values.year), month: Number(values.month), day: Number(values.day), hour: Number(values.hour), minute: Number(values.minute), dayOfWeek: weekday < 0 ? 0 : weekday, dateKey: `${values.year}-${values.month}-${values.day}` };
};

const datePartsAfterDays = (year: number, month: number, day: number, days: number) => {
  const date = new Date(Date.UTC(year, month - 1, day + days));
  return { year: date.getUTCFullYear(), month: date.getUTCMonth() + 1, day: date.getUTCDate() };
};

const timeZoneOffset = (utcMillis: number, timeZone: string) => {
  const local = localDateTime(new Date(utcMillis), timeZone);
  return Date.UTC(local.year, local.month - 1, local.day, local.hour, local.minute) - utcMillis;
};

const zonedTime = (year: number, month: number, day: number, minute: number, timeZone: string) => {
  const localMillis = Date.UTC(year, month - 1, day, Math.floor(minute / 60), minute % 60);
  let guess = localMillis;
  for (let index = 0; index < 2; index += 1) guess = localMillis - timeZoneOffset(guess, timeZone);
  return guess;
};

const academicWeekNumber = (firstWeekDate: string, current: { year: number; month: number; day: number }) => {
  const first = Date.parse(`${firstWeekDate}T00:00:00Z`);
  const currentMillis = Date.UTC(current.year, current.month - 1, current.day);
  return Math.floor((currentMillis - first) / 604_800_000) + 1;
};

const dispatchDueNotifications = async (env: Env) => {
  if (!env.VAPID_PUBLIC_KEY || !env.VAPID_PRIVATE_KEY || !env.VAPID_SUBJECT) return;
  const timeZone = env.NOTIFICATION_TIME_ZONE ?? "Asia/Singapore";
  const now = Date.now();
  const current = localDateTime(new Date(now), timeZone);
  const rows = (await env.DB.prepare("SELECT p.owner_id AS ownerId, e.id AS eventId, e.name AS eventName, c.first_week_date AS firstWeekDate, e.schedule_json AS scheduleJson, e.reminder_minutes AS reminderMinutes, p.default_advance_minutes AS defaultAdvanceMinutes, s.id AS subscriptionId, s.endpoint, s.p256dh, s.auth FROM notification_preferences p JOIN calendar_preferences cp ON cp.owner_id = p.owner_id JOIN calendars c ON c.id = cp.active_calendar_id AND c.owner_id = p.owner_id AND c.deleted_at IS NULL JOIN events e ON e.calendar_id = c.id AND e.owner_id = p.owner_id AND e.deleted_at IS NULL JOIN push_subscriptions s ON s.owner_id = p.owner_id WHERE p.enabled = 1 AND p.server_blocked = 0 AND s.server_blocked = 0").bind().all<ReminderRow>()).results;
  const due = new Map<string, { row: ReminderRow; segment: ScheduleSegment; dateKey: string; subscriptions: ReminderRow[] }>();
  for (const row of rows) {
    const advance = row.reminderMinutes ?? row.defaultAdvanceMinutes;
    if (advance <= 0) continue;
    const segments = parseStoredSegments(row.scheduleJson);
    const weekNumber = academicWeekNumber(row.firstWeekDate, current);
    for (const segment of segments) {
      if (weekNumber < segment.weekStart || weekNumber > segment.weekEnd) continue;
      const daysUntil = (segment.dayOfWeek - current.dayOfWeek + 7) % 7;
      const targetDate = datePartsAfterDays(current.year, current.month, current.day, daysUntil);
      const targetMillis = zonedTime(targetDate.year, targetDate.month, targetDate.day, parseTime(segment.startTime, "安排段开始时间"), timeZone);
      const dueMillis = targetMillis - advance * 60_000;
      if (now < dueMillis || now >= dueMillis + 120_000) continue;
      const dateKey = `${targetDate.year}-${String(targetDate.month).padStart(2, "0")}-${String(targetDate.day).padStart(2, "0")}`;
      const key = `${row.ownerId}:${row.eventId}:${segment.id}:${dateKey}`;
      const currentGroup = due.get(key);
      if (currentGroup) currentGroup.subscriptions.push(row);
      else due.set(key, { row, segment, dateKey, subscriptions: [row] });
    }
  }
  for (const [key, group] of due) {
    const ownerId = group.row.ownerId;
    const eventId = group.row.eventId;
    const occurrenceKey = `${group.segment.id}:${group.dateKey}`;
    const receipt = await env.DB.prepare("SELECT 1 FROM notification_receipts WHERE owner_id = ? AND event_id = ? AND occurrence_key = ?").bind(ownerId, eventId, occurrenceKey).first();
    if (receipt) continue;
    let delivered = false;
    for (const subscription of group.subscriptions) {
      try {
        const accepted = await sendPushNotification({ endpoint: subscription.endpoint, keys: { p256dh: subscription.p256dh, auth: subscription.auth } }, {
          title: "即将上课",
          body: `${group.row.eventName} 将于 ${group.segment.startTime} 开始${group.segment.location ? ` · ${group.segment.location}` : ""}`,
          url: "/#/week",
          tag: `class-${eventId}-${occurrenceKey}`
        }, { publicKey: env.VAPID_PUBLIC_KEY, privateKey: env.VAPID_PRIVATE_KEY, subject: env.VAPID_SUBJECT }, { ttl: 3600, urgency: "high", topic: await topicFromString(key) });
        if (accepted) delivered = true;
        else await env.DB.prepare("DELETE FROM push_subscriptions WHERE id = ?").bind(subscription.subscriptionId).run();
      } catch (error) {
        if (error instanceof WebPushError && (error.statusCode === 404 || error.statusCode === 410)) await env.DB.prepare("DELETE FROM push_subscriptions WHERE id = ?").bind(subscription.subscriptionId).run();
        else console.error(JSON.stringify({ event: "push_delivery_failed", status: error instanceof WebPushError ? error.statusCode : "network" }));
      }
    }
    if (delivered) await env.DB.prepare("INSERT OR IGNORE INTO notification_receipts(owner_id, event_id, occurrence_key, sent_at) VALUES (?, ?, ?, ?)").bind(ownerId, eventId, occurrenceKey, now).run();
  }
};

const handleApi = async (request: Request, env: Env, user: User) => {
  const url = new URL(request.url);
  await ensureUser(env.DB, user);
  if (url.pathname === "/api/admin/notifications/devices" && request.method === "GET") {
    requireNotificationAdmin(user, env);
    const devices = (await env.DB.prepare("SELECT s.id, u.email AS userEmail, s.server_blocked AS serverBlocked, p.server_blocked AS userServerBlocked, s.created_at AS createdAt, s.updated_at AS updatedAt FROM push_subscriptions s JOIN users u ON u.id = s.owner_id LEFT JOIN notification_preferences p ON p.owner_id = s.owner_id ORDER BY s.updated_at DESC").bind().all<{ id: string; userEmail: string; serverBlocked: number; userServerBlocked: number; createdAt: number; updatedAt: number }>()).results;
    return json({ devices: devices.map(device => ({ ...device, enabled: device.serverBlocked !== 1 && device.userServerBlocked !== 1 })) });
  }
  if ((url.pathname === "/api/admin/notifications/disable" || url.pathname === "/api/admin/notifications/enable") && request.method === "POST") {
    requireNotificationAdmin(user, env);
    assertSameOrigin(request, env);
    const target = requireAdminNotificationTarget(await ensureJsonRequest(request));
    const blocked = url.pathname.endsWith("/disable") ? 1 : 0;
    if (target.scope === "device") {
      const result = await env.DB.prepare("UPDATE push_subscriptions SET server_blocked = ?, updated_at = ? WHERE id = ?")
        .bind(blocked, Date.now(), target.subscriptionId).run();
      if (!result.meta.changes) throw new HttpError(404, "DEVICE_NOT_FOUND", "设备订阅不存在。");
      return json({ scope: "device", blocked: blocked === 1, affected: result.meta.changes });
    }
    const targetUser = await env.DB.prepare("SELECT id FROM users WHERE lower(email) = ?").bind(target.email).first<{ id: string }>();
    if (!targetUser) throw new HttpError(404, "USER_NOT_FOUND", "用户不存在。");
    const result = await env.DB.prepare("UPDATE notification_preferences SET server_blocked = ?, enabled = CASE WHEN ? = 1 THEN 0 ELSE enabled END, updated_at = ? WHERE owner_id = ?")
      .bind(blocked, blocked, Date.now(), targetUser.id).run();
    return json({ scope: "user", blocked: blocked === 1, affected: result.meta.changes });
  }
  if (url.pathname === "/api/admin/notifications/purge" && request.method === "POST") {
    requireNotificationAdmin(user, env);
    assertSameOrigin(request, env);
    const target = requireAdminNotificationTarget(await ensureJsonRequest(request));
    if (target.scope === "device") {
      const result = await env.DB.prepare("DELETE FROM push_subscriptions WHERE id = ?").bind(target.subscriptionId).run();
      if (!result.meta.changes) throw new HttpError(404, "DEVICE_NOT_FOUND", "设备订阅不存在。");
      return json({ scope: "device", purged: true, affected: result.meta.changes });
    }
    const targetUser = await env.DB.prepare("SELECT id FROM users WHERE lower(email) = ?").bind(target.email).first<{ id: string }>();
    if (!targetUser) throw new HttpError(404, "USER_NOT_FOUND", "用户不存在。");
    const results = await env.DB.batch([
      env.DB.prepare("DELETE FROM push_subscriptions WHERE owner_id = ?").bind(targetUser.id),
      env.DB.prepare("DELETE FROM notification_preferences WHERE owner_id = ?").bind(targetUser.id),
      env.DB.prepare("DELETE FROM notification_receipts WHERE owner_id = ?").bind(targetUser.id)
    ]);
    const affected = results.reduce((sum, result) => sum + (result.meta.changes ?? 0), 0);
    return json({ scope: "user", purged: true, affected });
  }
  if (url.pathname === "/api/state" && request.method === "GET") return json(await readState(env.DB, user, env));
  if (url.pathname === "/api/notifications/config" && request.method === "GET") return json({ notifications: await readNotificationState(env.DB, user, env) });
  if (url.pathname === "/api/notifications/preferences" && request.method === "POST") {
    assertSameOrigin(request, env);
    const preferences = requireNotificationPreferences(await ensureJsonRequest(request));
    const current = await env.DB.prepare("SELECT server_blocked AS serverBlocked FROM notification_preferences WHERE owner_id = ?").bind(user.id).first<{ serverBlocked: number }>();
    if (preferences.enabled && current?.serverBlocked === 1) throw new HttpError(403, "USER_SERVER_BLOCKED", "此用户的通知已被服务器管理员关闭。");
    await env.DB.prepare("UPDATE notification_preferences SET enabled = ?, default_advance_minutes = ?, updated_at = ? WHERE owner_id = ?")
      .bind(preferences.enabled ? 1 : 0, preferences.defaultAdvanceMinutes, Date.now(), user.id).run();
    return json({ notifications: await readNotificationState(env.DB, user, env) });
  }
  if (url.pathname === "/api/notifications/subscribe" && request.method === "POST") {
    assertSameOrigin(request, env);
    const subscription = requirePushSubscription(await ensureJsonRequest(request));
    const now = Date.now();
    const id = await stableId(`push-subscription:${subscription.endpoint}`);
    const preference = await env.DB.prepare("SELECT server_blocked AS serverBlocked FROM notification_preferences WHERE owner_id = ?").bind(user.id).first<{ serverBlocked: number }>();
    if (preference?.serverBlocked === 1) throw new HttpError(403, "USER_SERVER_BLOCKED", "此用户的通知已被服务器管理员关闭。");
    const existing = await env.DB.prepare("SELECT server_blocked AS serverBlocked FROM push_subscriptions WHERE owner_id = ? AND endpoint = ?")
      .bind(user.id, subscription.endpoint).first<{ serverBlocked: number }>();
    if (existing?.serverBlocked === 1) throw new HttpError(403, "DEVICE_SERVER_BLOCKED", "此设备的通知已被服务器管理员关闭。");
    await env.DB.prepare("INSERT INTO push_subscriptions(id, owner_id, endpoint, p256dh, auth, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(endpoint) DO UPDATE SET owner_id = excluded.owner_id, p256dh = excluded.p256dh, auth = excluded.auth, updated_at = excluded.updated_at")
      .bind(id, user.id, subscription.endpoint, subscription.keys.p256dh, subscription.keys.auth, now, now).run();
    await env.DB.prepare("UPDATE notification_preferences SET enabled = 1, updated_at = ? WHERE owner_id = ?").bind(now, user.id).run();
    return json({ notifications: await readNotificationState(env.DB, user, env) });
  }
  if (url.pathname === "/api/notifications/unsubscribe" && request.method === "POST") {
    assertSameOrigin(request, env);
    const body = await ensureJsonRequest(request);
    if (!body || typeof body !== "object") throw new HttpError(422, "INVALID_SUBSCRIPTION", "推送订阅数据格式不正确。");
    const endpoint = requireString((body as Record<string, unknown>).endpoint, "推送端点", 2048);
    await env.DB.prepare("DELETE FROM push_subscriptions WHERE owner_id = ? AND endpoint = ?").bind(user.id, endpoint).run();
    return json({ notifications: await readNotificationState(env.DB, user, env) });
  }
  if (url.pathname !== "/api/sync" || request.method !== "POST") throw new HttpError(404, "NOT_FOUND", "API 路径不存在。");
  assertSameOrigin(request, env);
  const body = await ensureJsonRequest(request);
  if (!body || typeof body !== "object" || !Array.isArray((body as Record<string, unknown>).operations)) throw new HttpError(422, "INVALID_SYNC", "同步请求缺少 operations。");
  const operations = (body as Record<string, unknown>).operations as unknown[];
  if (operations.length > 100) throw new HttpError(422, "TOO_MANY_OPERATIONS", "单次同步最多包含 100 个操作。");
  const appliedMutationIds: string[] = [];
  const skippedMutationIds: string[] = [];
  const rejected: Array<{ mutationId: string; code: string; message: string }> = [];
  for (const rawOperation of operations) {
    try {
      const operation = requireMutation(rawOperation);
      const result = await applyMutation(env.DB, user, operation);
      if (result === "skipped") skippedMutationIds.push(operation.mutationId);
      else appliedMutationIds.push(operation.mutationId);
    } catch (error) {
      if (error instanceof HttpError) {
        const candidate = rawOperation && typeof rawOperation === "object" ? (rawOperation as Record<string, unknown>).mutationId : undefined;
        rejected.push({ mutationId: typeof candidate === "string" ? candidate : "unknown", code: error.code, message: error.message });
      } else throw error;
    }
  }
  return json({ appliedMutationIds, skippedMutationIds, rejected, state: await readState(env.DB, user, env) });
};

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname.startsWith("/api/")) {
      try {
        if (env.ENVIRONMENT === "production" && url.hostname !== APP_HOST) throw new HttpError(404, "NOT_FOUND", "资源不存在。");
        const user = await getAccessUser(request, env);
        return await handleApi(request, env, user);
      } catch (error) {
        return errorResponse(error);
      }
    }
    return env.ASSETS.fetch(request);
  },
  async scheduled(_controller: ScheduledController, env: Env, ctx: ExecutionContext) {
    ctx.waitUntil(dispatchDueNotifications(env));
  }
} satisfies ExportedHandler<Env>;
