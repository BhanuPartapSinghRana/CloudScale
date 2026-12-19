"""Thread-local PostgreSQL sessions and separate SQLite probe, reporting and write handles."""
import json
import os
import sqlite3
import ssl
import subprocess
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
INSERT = "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)"


def _enable_wal(conn):
    # Two fresh workers can race to change journal mode. SQLite can report
    # BUSY immediately for this lock upgrade despite its normal busy timeout.
    deadline = time.monotonic() + 5
    delay = .01
    while True:
        try:
            conn.execute("PRAGMA journal_mode=WAL").fetchone()
            return
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                raise
            if time.monotonic() + delay >= deadline:
                raise
            time.sleep(delay)
            delay = min(.2, 2 * delay)


class _WriteGroup:
    def __init__(self):
        self.rows = []
        self.finished = threading.Event()
        self.committed = False


def connect_pg(user, password):
    import pg8000.dbapi
    return pg8000.dbapi.connect(
        host=os.environ["DB_HOST"], database="cloudscale", user=user, password=password,
        timeout=5, ssl_context=ssl.create_default_context(cafile=str(HERE / "rds.pem"))
    )


def runtime_connection():
    value = subprocess.check_output([
        "aws", "secretsmanager", "get-secret-value", "--secret-id",
        os.environ["APP_SECRET"], "--output", "json", "--no-cli-pager"
    ], timeout=12)
    conn = connect_pg("cs_app", json.loads(value)["SecretString"])
    conn.autocommit = True
    return conn


class Store:
    def __init__(self, sqlite_path=None, factory=runtime_connection, *, commit_window=0):
        self.local = threading.local()
        self.path = sqlite_path
        self.factory = factory
        if self.path:
            self._commit_window = commit_window
            self.commits = self.committed_rows = 0
            # Waitress may dispatch successive calls to different threads.
            # Keep WAL open and protect each handle for the entire cursor lifetime.
            self._reader_lock = threading.Lock()
            self._overflow_lock = threading.Lock()
            self._reports_lock = threading.Lock()
            self._writer_lock = threading.RLock()
            self._group_lock = threading.Lock()
            self._waiting = None
            self._next_prune = 0
            self._writer = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
            try:
                _enable_wal(self._writer)
                self._writer.executescript((HERE / "schema.sql").read_text())
                self._writer.executescript((HERE / "sqlite_rollup.sql").read_text())
            except Exception:
                self._writer.close()
                raise
            self._reader = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
            self._reader.execute("PRAGMA query_only=ON")
            self._overflow = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
            self._overflow.execute("PRAGMA query_only=ON")
            # A wide dashboard scan must not own the readiness/probe read lock.
            self._reports = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
            self._reports.execute("PRAGMA query_only=ON")

    @staticmethod
    def _sqlite_query(conn, sql, args):
        cursor = conn.execute(sql, args)
        try:
            return cursor.fetchall() if cursor.description else []
        finally:
            cursor.close()

    def query(self, sql, args=(), *, write=False, report=False):
        if self.path:
            if report:
                with self._reports_lock:
                    return self._sqlite_query(self._reports, sql, args)
            if write:
                with self._writer_lock:
                    return self._sqlite_query(self._writer, sql, args)
            # Reuse the hot connection unless a read is in progress. Avoid
            # timed lock waits, which can overshoot on Windows.
            if self._reader_lock.acquire(blocking=False):
                try:
                    return self._sqlite_query(self._reader, sql, args)
                finally:
                    self._reader_lock.release()
            with self._overflow_lock:
                return self._sqlite_query(self._overflow, sql, args)
        if not hasattr(self.local, "conn"):
            self.local.conn = self.factory()
        conn = self.local.conn
        try:
            cursor = conn.cursor()
            cursor.execute(sql.replace("?", "%s"), args)
            return cursor.fetchall() if cursor.description else []
        except Exception:
            self.close()
            raise

    def close(self):
        if self.path:
            with self._reader_lock, self._overflow_lock, self._reports_lock, self._writer_lock:
                self._reader.close()
                self._overflow.close()
                self._reports.close()
                self._writer.close()
            return
        conn = getattr(self.local, "conn", None)
        if conn:
            del self.local.conn
            conn.close()

    def record(self, route, status, elapsed, node, zone):
        now = int(time.time())
        row = (now, route, status, elapsed, node, zone)
        if not self.path:
            self.query(INSERT, row, write=True)
            return

        # Only requests already waiting for the writer share a transaction.
        # The first caller takes the writer immediately if idle. No batch timer.
        with self._group_lock:
            leader = self._waiting is None
            if leader:
                self._waiting = _WriteGroup()
            group = self._waiting
            group.rows.append(row)
        if not leader:
            group.finished.wait()
            if not group.committed:
                raise sqlite3.OperationalError("SQLite group commit failed")
            return
        try:
            # Only the native local sample coalesces closely spaced probes.
            # Overlap the window with any in-progress commit. Never hold a
            # lock while sleeping, and never acknowledge an uncommitted row.
            if self._commit_window and route == "/api/probe":
                time.sleep(self._commit_window)
            with self._writer_lock:
                with self._group_lock:
                    self._waiting = None
                self._commit_group(group.rows, now)
                self.commits += 1
                self.committed_rows += len(group.rows)
                group.committed = True
        finally:
            group.finished.set()

    def _commit_group(self, rows, now):
        prune = now >= self._next_prune
        if len(rows) == 1 and not prune:
            self.query(INSERT, rows[0], write=True)
            return
        # Explicit BEGIN is needed with isolation_level=None. The connection
        # context commits on exit or rolls back the whole group on error.
        with self._writer:
            self._writer.execute("BEGIN IMMEDIATE")
            self._writer.executemany(INSERT, rows)
            if prune:
                self.query("DELETE FROM events WHERE happened < ?", (now - 86400,), write=True)
        if prune:
            self._next_prune = now + 60

    def overview(self, minutes):
        end = int(time.time()) + 1
        start = end - minutes * 60
        step = minutes * 2
        # Preserve full event history and read only the small per-second
        # totals for local charts. PostgreSQL continues to use the raw events.
        aggregate = """
          SELECT (happened - ?) / ? AS slot, sum(requests), sum(failures), sum(duration)
          FROM event_seconds WHERE happened >= ? AND happened < ?
          GROUP BY 1 ORDER BY 1""" if self.path else """
          SELECT (happened - ?) / ? AS slot, count(*),
                 sum(CASE WHEN status >= 400 THEN 1 ELSE 0 END), sum(elapsed)
          FROM events WHERE happened >= ? AND happened < ?
          GROUP BY 1 ORDER BY 1"""
        rows = self.query(aggregate, (start, step, start, end), report=True)
        series = [0] * 30
        failures = duration = 0
        for slot, count, errors, elapsed in rows:
            series[int(slot)] = count
            failures += errors
            duration += elapsed
        count = sum(series)
        source = "event_seconds" if self.path else "events"
        nodes = self.query(f"SELECT count(DISTINCT node) FROM {source} WHERE happened >= ? AND happened < ?",
                           (start, end), report=True)[0][0]
        latest = self.query("""
          SELECT happened, route, status, elapsed, node, zone FROM events
          WHERE happened >= ? ORDER BY happened DESC LIMIT 30""", (start,), report=True)
        return dict(start=start, step=step, series=series, count=count, failures=failures,
                    latency=round(duration / count, 2) if count else None,
                    nodes=nodes, events=[dict(zip(("time", "route", "status", "ms", "node", "zone"), row))
                                        for row in latest])
