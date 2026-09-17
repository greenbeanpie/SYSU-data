ALTER TABLE events ADD COLUMN reminder_minutes INTEGER
  CHECK(reminder_minutes IS NULL OR reminder_minutes BETWEEN 0 AND 180);

CREATE TABLE notification_preferences (
  owner_id TEXT PRIMARY KEY REFERENCES users(id),
  enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
  default_advance_minutes INTEGER NOT NULL DEFAULT 10 CHECK(default_advance_minutes BETWEEN 0 AND 180),
  updated_at INTEGER NOT NULL
);

CREATE TABLE push_subscriptions (
  id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL REFERENCES users(id),
  endpoint TEXT NOT NULL UNIQUE,
  p256dh TEXT NOT NULL,
  auth TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE INDEX push_subscriptions_owner ON push_subscriptions(owner_id, updated_at);

CREATE TABLE notification_receipts (
  owner_id TEXT NOT NULL REFERENCES users(id),
  event_id TEXT NOT NULL REFERENCES events(id),
  occurrence_key TEXT NOT NULL,
  sent_at INTEGER NOT NULL,
  PRIMARY KEY(owner_id, event_id, occurrence_key)
);

CREATE INDEX notification_receipts_recent ON notification_receipts(sent_at);
