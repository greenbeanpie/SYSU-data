import assert from "node:assert/strict";
import test from "node:test";

const baseUrl = process.env.CLASS_TIMETABLE_TEST_URL ?? "http://127.0.0.1:8787";
const userHeaders = email => ({ Origin: baseUrl, "X-Dev-User": email });
const requestJson = async (path, options = {}) => {
  const response = await fetch(`${baseUrl}${path}`, {
    ...options,
    headers: { ...(options.body ? { "content-type": "application/json" } : {}), ...(options.headers ?? {}) }
  });
  const body = await response.json();
  assert.equal(response.ok, true, `${response.status}: ${JSON.stringify(body)}`);
  return body;
};

const sync = (email, operations) => requestJson("/api/sync", {
  method: "POST",
  headers: userHeaders(email),
  body: JSON.stringify({ operations })
});

test("local API seeds users independently and applies idempotent CRUD", async () => {
  const userA = `test-a-${Date.now()}@example.com`;
  const userB = `test-b-${Date.now()}@example.com`;
  const initialA = await requestJson("/api/state", { headers: userHeaders(userA) });
  const initialB = await requestJson("/api/state", { headers: userHeaders(userB) });
  assert.equal(initialA.user.email, userA);
  assert.equal(initialB.user.email, userB);
  assert.equal(initialA.calendars.length, 1);
  assert.equal(initialA.events.length, 0);
  assert.notEqual(initialA.calendars[0].id, initialB.calendars[0].id);

  const calendarId = `test-calendar-${Date.now()}`;
  const periods = Array.from({ length: 12 }, (_, index) => { const start = 8 * 60 + index * 60; const end = start + 45; return { period: index + 1, startTime: `${String(Math.floor(start / 60)).padStart(2, "0")}:${String(start % 60).padStart(2, "0")}`, endTime: `${String(Math.floor(end / 60)).padStart(2, "0")}:${String(end % 60).padStart(2, "0")}` }; });
  const createCalendar = { mutationId: `m-${Date.now()}-calendar`, type: "calendar.create", entityId: calendarId, payload: { name: "测试日历", accent: "#30d158", firstWeekDate: "2026-09-07", periods } };
  const created = await sync(userA, [createCalendar]);
  assert.deepEqual(created.appliedMutationIds, [createCalendar.mutationId]);
  const repeated = await sync(userA, [createCalendar]);
  assert.deepEqual(repeated.skippedMutationIds, [createCalendar.mutationId]);
  assert.equal(repeated.state.calendars.filter(calendar => calendar.id === calendarId).length, 1);
  assert.equal(repeated.state.calendars.find(calendar => calendar.id === calendarId).firstWeekDate, "2026-09-07");
  assert.equal(repeated.state.calendars.find(calendar => calendar.id === calendarId).periods.length, 12);

  const activation = { mutationId: `m-${Date.now()}-activate`, type: "calendar.activate", entityId: calendarId, payload: {} };
  const activated = await sync(userA, [activation]);
  assert.equal(activated.state.activeCalendarId, calendarId);

  const eventId = `test-event-${Date.now()}`;
  const createEvent = { mutationId: `m-${Date.now()}-event`, type: "event.create", entityId: eventId, payload: { calendarId, name: "测试课程", category: "实践", reminderMinutes: 15, scheduleSegments: [{ id: "segment-1", weekStart: 1, weekEnd: 8, dayOfWeek: 1, inputMode: "period", startPeriod: 5, endPeriod: 6, startTime: "14:00", endTime: "14:55", teacher: "测试老师", location: "会议室" }, { id: "segment-2", weekStart: 10, weekEnd: 17, dayOfWeek: 1, inputMode: "time", startTime: "13:30", endTime: "14:00", teacher: "另一位老师", location: "另一间教室" }] } };
  const withEvent = await sync(userA, [createEvent]);
  const createdEvent = withEvent.state.events.find(event => event.id === eventId);
  assert.equal(createdEvent?.calendarId, calendarId);
  assert.equal(createdEvent?.reminderMinutes, 15);
  assert.equal(createdEvent?.scheduleSegments.length, 2);
  assert.equal(createdEvent?.scheduleSegments[0].inputMode, "period");

  const deleted = await sync(userA, [{ mutationId: `m-${Date.now()}-delete`, type: "calendar.delete", entityId: calendarId, payload: {} }]);
  assert.equal(deleted.state.calendars.some(calendar => calendar.id === calendarId), false);
  assert.equal(deleted.state.events.some(event => event.id === eventId), false);
  assert.equal(deleted.state.activeCalendarId, deleted.state.calendars[0].id);
});

test("local API protects the last calendar", async () => {
  const email = `test-last-${Date.now()}@example.com`;
  const state = await requestJson("/api/state", { headers: userHeaders(email) });
  const onlyCalendar = state.calendars[0].id;
  const mutation = { mutationId: `m-${Date.now()}-last`, type: "calendar.delete", entityId: onlyCalendar, payload: {} };
  const response = await fetch(`${baseUrl}/api/sync`, { method: "POST", headers: { ...userHeaders(email), "content-type": "application/json" }, body: JSON.stringify({ operations: [mutation] }) });
  assert.equal(response.ok, true);
  const body = await response.json();
  assert.equal(body.rejected[0].code, "LAST_CALENDAR");
  assert.equal(body.state.calendars.length, 1);
});

test("local API validates week and period schedule ranges", async () => {
  const email = `test-schedule-validation-${Date.now()}@example.com`;
  const state = await requestJson("/api/state", { headers: userHeaders(email) });
  const mutation = { mutationId: `m-${Date.now()}-invalid-calendar`, type: "calendar.settings.update", entityId: state.calendars[0].id, payload: { firstWeekDate: "2026-09-08", periods: [] } };
  const response = await fetch(`${baseUrl}/api/sync`, { method: "POST", headers: { ...userHeaders(email), "content-type": "application/json" }, body: JSON.stringify({ operations: [mutation] }) });
  assert.equal(response.ok, true);
  const body = await response.json();
  assert.equal(body.rejected[0].code, "INVALID_FIRST_WEEK");
});

test("local API stores notification preferences and rejects unsafe subscriptions", async () => {
  const email = `test-notify-${Date.now()}@example.com`;
  const initial = await requestJson("/api/state", { headers: userHeaders(email) });
  assert.equal(initial.notifications.enabled, false);
  assert.equal(initial.notifications.defaultAdvanceMinutes, 10);
  assert.match(initial.notifications.publicKey, /^[A-Za-z0-9_-]+$/);

  const preferenceResponse = await requestJson("/api/notifications/preferences", {
    method: "POST",
    headers: userHeaders(email),
    body: JSON.stringify({ enabled: false, defaultAdvanceMinutes: 25 })
  });
  assert.equal(preferenceResponse.notifications.defaultAdvanceMinutes, 25);

  const unsafeResponse = await fetch(`${baseUrl}/api/notifications/subscribe`, {
    method: "POST",
    headers: { ...userHeaders(email), "content-type": "application/json" },
    body: JSON.stringify({ endpoint: "https://example.com/push", keys: { p256dh: "abc", auth: "def" } })
  });
  assert.equal(unsafeResponse.status, 422);
  const unsafeBody = await unsafeResponse.json();
  assert.equal(unsafeBody.error.code, "INVALID_SUBSCRIPTION");
});

test("notification admin can purge a device or zombie user record", async () => {
  const email = `test-purge-${Date.now()}@example.com`;
  await requestJson("/api/state", { headers: userHeaders(email) });
  await requestJson("/api/notifications/subscribe", {
    method: "POST",
    headers: userHeaders(email),
    body: JSON.stringify({ endpoint: "https://fcm.googleapis.com/fake-push-endpoint", keys: { p256dh: "B".repeat(87), auth: "A".repeat(22) } })
  });
  const devices = await requestJson("/api/admin/notifications/devices", { headers: userHeaders("dev@example.com") });
  const device = devices.devices.find(item => item.userEmail === email);
  assert.ok(device?.id);
  const purgedDevice = await requestJson("/api/admin/notifications/purge", {
    method: "POST",
    headers: userHeaders("dev@example.com"),
    body: JSON.stringify({ scope: "device", subscriptionId: device.id })
  });
  assert.equal(purgedDevice.purged, true);

  await requestJson("/api/notifications/preferences", {
    method: "POST",
    headers: userHeaders(email),
    body: JSON.stringify({ enabled: false, defaultAdvanceMinutes: 35 })
  });
  const purgedUser = await requestJson("/api/admin/notifications/purge", {
    method: "POST",
    headers: userHeaders("dev@example.com"),
    body: JSON.stringify({ scope: "user", email })
  });
  assert.equal(purgedUser.purged, true);
  const recreated = await requestJson("/api/state", { headers: userHeaders(email) });
  assert.equal(recreated.notifications.enabled, false);
  assert.equal(recreated.notifications.defaultAdvanceMinutes, 10);
});

test("notification admin API rejects non-admin users", async () => {
  const response = await fetch(`${baseUrl}/api/admin/notifications/devices`, { headers: userHeaders(`not-admin-${Date.now()}@example.com`) });
  assert.equal(response.status, 403);
  const body = await response.json();
  assert.equal(body.error.code, "ADMIN_REQUIRED");
});
