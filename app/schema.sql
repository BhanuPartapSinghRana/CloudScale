CREATE TABLE IF NOT EXISTS events (
  happened bigint NOT NULL,
  route varchar(32) NOT NULL,
  status integer NOT NULL,
  elapsed real NOT NULL,
  node varchar(32) NOT NULL,
  zone varchar(32) NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_time ON events (happened);
