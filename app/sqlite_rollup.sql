-- Local SQLite only. Backfill and install triggers under one write lock.
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS event_seconds (
    happened INTEGER NOT NULL,
    node TEXT NOT NULL,
    requests INTEGER NOT NULL,
    failures INTEGER NOT NULL,
    duration REAL NOT NULL,
    PRIMARY KEY (happened, node)
) WITHOUT ROWID;

INSERT INTO event_seconds
SELECT happened, node, count(*), sum(status >= 400), sum(elapsed)
FROM events WHERE NOT EXISTS (SELECT 1 FROM event_seconds)
GROUP BY happened, node;

CREATE TRIGGER IF NOT EXISTS events_add AFTER INSERT ON events BEGIN
    INSERT INTO event_seconds VALUES (NEW.happened, NEW.node, 1, NEW.status >= 400, NEW.elapsed)
    ON CONFLICT(happened, node) DO UPDATE SET
        requests=requests+1, failures=failures+excluded.failures, duration=duration+excluded.duration;
END;

CREATE TRIGGER IF NOT EXISTS events_remove AFTER DELETE ON events BEGIN
    UPDATE event_seconds SET requests=requests-1, failures=failures-(OLD.status >= 400),
        duration=duration-OLD.elapsed WHERE happened=OLD.happened AND node=OLD.node;
    DELETE FROM event_seconds WHERE happened=OLD.happened AND node=OLD.node AND requests=0;
END;

CREATE TRIGGER IF NOT EXISTS events_change AFTER UPDATE OF happened, node, status, elapsed ON events BEGIN
    UPDATE event_seconds SET requests=requests-1, failures=failures-(OLD.status >= 400),
        duration=duration-OLD.elapsed WHERE happened=OLD.happened AND node=OLD.node;
    DELETE FROM event_seconds WHERE happened=OLD.happened AND node=OLD.node AND requests=0;
    INSERT INTO event_seconds VALUES (NEW.happened, NEW.node, 1, NEW.status >= 400, NEW.elapsed)
    ON CONFLICT(happened, node) DO UPDATE SET
        requests=requests+1, failures=failures+excluded.failures, duration=duration+excluded.duration;
END;
COMMIT;
