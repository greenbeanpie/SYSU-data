PRAGMA foreign_keys = ON;

CREATE TABLE users (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL,
  seeded_at INTEGER,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE TABLE calendars (
  id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL REFERENCES users(id),
  name TEXT NOT NULL,
  accent TEXT NOT NULL DEFAULT "#2997ff",
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  deleted_at INTEGER
);

CREATE UNIQUE INDEX calendars_owner_name_active
  ON calendars(owner_id, name) WHERE deleted_at IS NULL;
CREATE INDEX calendars_owner_active ON calendars(owner_id, deleted_at, updated_at);

CREATE TABLE calendar_preferences (
  owner_id TEXT PRIMARY KEY REFERENCES users(id),
  active_calendar_id TEXT NOT NULL REFERENCES calendars(id),
  updated_at INTEGER NOT NULL
);

CREATE TABLE events (
  id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL REFERENCES users(id),
  calendar_id TEXT NOT NULL REFERENCES calendars(id),
  name TEXT NOT NULL,
  day_of_week INTEGER NOT NULL CHECK(day_of_week BETWEEN 0 AND 6),
  start_minute INTEGER NOT NULL CHECK(start_minute BETWEEN 0 AND 1439),
  end_minute INTEGER NOT NULL CHECK(end_minute BETWEEN 1 AND 1440),
  teacher TEXT NOT NULL DEFAULT "",
  location TEXT NOT NULL DEFAULT "",
  category TEXT NOT NULL CHECK(category IN ("必修", "选修", "实践")),
  status TEXT NOT NULL DEFAULT "正常",
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  deleted_at INTEGER,
  CHECK(start_minute < end_minute)
);

CREATE INDEX events_owner_calendar_active
  ON events(owner_id, calendar_id, deleted_at, day_of_week, start_minute);

CREATE TABLE mutation_receipts (
  owner_id TEXT NOT NULL REFERENCES users(id),
  mutation_id TEXT NOT NULL,
  applied_at INTEGER NOT NULL,
  PRIMARY KEY(owner_id, mutation_id)
);
