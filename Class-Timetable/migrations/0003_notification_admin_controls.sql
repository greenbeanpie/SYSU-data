ALTER TABLE notification_preferences ADD COLUMN server_blocked INTEGER NOT NULL DEFAULT 0
  CHECK(server_blocked IN (0, 1));

ALTER TABLE push_subscriptions ADD COLUMN server_blocked INTEGER NOT NULL DEFAULT 0
  CHECK(server_blocked IN (0, 1));

CREATE INDEX push_subscriptions_blocked ON push_subscriptions(server_blocked, updated_at);
