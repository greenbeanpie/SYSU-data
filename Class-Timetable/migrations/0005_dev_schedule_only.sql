PRAGMA foreign_keys = OFF;

DROP TABLE IF EXISTS notification_receipts;
DROP TABLE IF EXISTS events;

CREATE TABLE events (
  id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL REFERENCES users(id),
  calendar_id TEXT NOT NULL REFERENCES calendars(id),
  name TEXT NOT NULL,
  category TEXT NOT NULL CHECK(category IN ("必修", "选修", "实践")),
  status TEXT NOT NULL DEFAULT "正常",
  reminder_minutes INTEGER CHECK(reminder_minutes IS NULL OR reminder_minutes BETWEEN 0 AND 180),
  schedule_json TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  deleted_at INTEGER
);

CREATE INDEX events_owner_calendar_active
  ON events(owner_id, calendar_id, deleted_at, created_at);

CREATE TABLE notification_receipts (
  owner_id TEXT NOT NULL REFERENCES users(id),
  event_id TEXT NOT NULL REFERENCES events(id),
  occurrence_key TEXT NOT NULL,
  sent_at INTEGER NOT NULL,
  PRIMARY KEY(owner_id, event_id, occurrence_key)
);

CREATE INDEX notification_receipts_recent ON notification_receipts(sent_at);

PRAGMA foreign_keys = ON;
