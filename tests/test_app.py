import logging
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from server import QueueWarnings, create_app
from storage import Store, _enable_wal


class DashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "test.sqlite")
        self.addCleanup(self.store.close)
        self.client = create_app(self.store).test_client()

    def test_live_and_ready(self):
        self.assertEqual(self.client.get("/healthz").json, {"status": "ok"})
        self.assertEqual(self.client.get("/readyz").json["database"], "SQLite")
        self.assertEqual(self.client.get("/api/overview").json["count"], 1)

    def test_new_workers_share_one_fresh_database(self):
        path = self.store.path.with_name("shared.sqlite")
        ready = threading.Barrier(4, timeout=10)

        def start(index):
            ready.wait()
            store = Store(path)
            try:
                self.assertEqual(store.query("PRAGMA journal_mode"), [("wal",)])
                store.record("/api/probe", 200, 1, f"worker-{index}", "local")
            finally:
                store.close()

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(start, range(4)))
        check = Store(path)
        self.addCleanup(check.close)
        self.assertEqual(check.query("SELECT count(*) FROM events"), [(4,)])
        self.assertEqual(check.query("SELECT sum(requests) FROM event_seconds"), [(4,)])

    def test_journal_startup_retries_only_temporary_contention(self):
        conn = Mock()
        busy = sqlite3.OperationalError("database is locked")
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
        conn.execute.side_effect = [busy, Mock()]
        with patch("storage.time.sleep") as sleep:
            _enable_wal(conn)
            sleep.assert_called_once_with(.01)
        conn.execute.side_effect = busy
        with patch("storage.time.monotonic", side_effect=[0, 5]), self.assertRaises(sqlite3.OperationalError):
            _enable_wal(conn)
        conn.execute.side_effect = sqlite3.OperationalError("disk I/O error")
        with patch("storage.time.sleep") as sleep, self.assertRaisesRegex(sqlite3.OperationalError, "disk"):
            _enable_wal(conn)
        sleep.assert_not_called()

    def test_local_concurrent_commits_and_reuse(self):
        def probe(_):
            return self.client.application.test_client().get("/api/probe").status_code

        with patch("storage.sqlite3.connect", wraps=sqlite3.connect) as connect:
            with ThreadPoolExecutor(max_workers=16) as pool:
                self.assertEqual(list(pool.map(probe, range(128))), [200] * 128)
            connect.assert_not_called()
        with sqlite3.connect(self.store.path) as independent:
            self.assertEqual(independent.execute("SELECT count(*) FROM events").fetchone()[0], 128)
        independent.close()

    def test_prune_is_periodic_and_reads_see_commits(self):
        with patch("storage.time.time", return_value=100000):
            self.store.record("/", 200, 1, "a", "dev")
        with patch.object(self.store, "query", wraps=self.store.query) as query:
            with patch("storage.time.time", return_value=200000):
                for _ in range(10):
                    self.store.record("/", 200, 1, "b", "dev")
            self.assertEqual(sum(call.args[0].startswith("DELETE") for call in query.call_args_list), 1)
            self.assertEqual(query("SELECT count(*) FROM events"), [(10,)])
            with self.assertRaises(sqlite3.OperationalError):
                query("DELETE FROM events")

    def test_dashboard_lock_does_not_block_probe_or_commit(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.store._reports_lock:
                result = pool.submit(self.client.get, "/api/probe")
                self.assertEqual(result.result(timeout=3).status_code, 200)
        self.assertEqual(self.store.overview(15)["count"], 1)
        with self.assertRaises(sqlite3.OperationalError):
            self.store.query("DELETE FROM events", report=True)

    def test_busy_probe_reader_has_an_independent_read_only_path(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.store._reader_lock:
                response = pool.submit(self.client.get, "/api/probe").result(timeout=3)
                self.assertEqual(response.status_code, 200)
                with self.assertRaises(sqlite3.OperationalError):
                    self.store.query("DELETE FROM events")
        self.assertEqual(self.store.overview(15)["count"], 1)

    def test_dispatch_warnings_sample_only_queue_depth(self):
        warnings = QueueWarnings()
        def depth():
            return logging.LogRecord("waitress.queue", logging.WARNING, "", 1,
                                     "Task queue depth is %d", (4,), None)
        with patch("server.time.monotonic", side_effect=[1, 1.2, 1.7, 2.1]):
            self.assertTrue(warnings.filter(depth()))
            self.assertFalse(warnings.filter(depth()))
            self.assertFalse(warnings.filter(depth()))
            other = depth()
            other.msg = "Other warning"
            self.assertTrue(warnings.filter(other))
            sample = depth()
            self.assertTrue(warnings.filter(sample))
            self.assertIn("2 additional depth warnings", sample.getMessage())

    def test_sqlite_rollup_backfill_reopen_and_corrections(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "old.sqlite"
            conn = sqlite3.connect(path)
            conn.executescript((Path(__file__).resolve().parents[1] / "app/schema.sql").read_text())
            conn.executemany("INSERT INTO events VALUES(?,?,?,?,?,?)",
                             [(11000, "/", 200, 2, "one", "z"), (11000, "/", 503, 6, "one", "z")])
            conn.commit()
            conn.close()
            with patch("storage.time.time", return_value=11000):
                for _ in range(2):
                    store = Store(path)
                    try:
                        data = store.overview(15)
                        self.assertEqual((data["count"], data["latency"], data["failures"]), (2,4,1))
                        self.assertEqual(store.query("SELECT count(*) FROM event_seconds"), [(1,)])
                    finally:
                        store.close()
                store = Store(path)
                try:
                    store.query("UPDATE events SET node='two', status=200, elapsed=10 WHERE status=503",
                                write=True)
                    data = store.overview(15)
                    self.assertEqual((data["nodes"], data["failures"], data["latency"]), (2,0,6))
                    store.query("DELETE FROM events WHERE node='one'", write=True)
                    self.assertEqual(store.overview(15)["count"], 1)
                    self.assertEqual(store.query("SELECT node FROM event_seconds"), [("two",)])
                finally:
                    store.close()

    def test_waiting_writes_commit_or_fail_together(self):
        def blocked_pair(second_route):
            with ThreadPoolExecutor(max_workers=2) as pool:
                with self.store._writer_lock:
                    jobs = [pool.submit(self.store.record, route, 200, 1, "a", "b")
                            for route in ("/", second_route)]
                    deadline = time.monotonic() + 3
                    while time.monotonic() < deadline:
                        with self.store._group_lock:
                            group = self.store._waiting
                            if group and len(group.rows) == 2:
                                break
                        time.sleep(.005)
                    else:
                        self.fail("Both writes should be waiting for the locked writer")
                    self.assertFalse(any(job.done() for job in jobs))
                return [job.exception(timeout=3) for job in jobs]

        # A single NOT NULL violation must roll back the valid row too.
        errors = blocked_pair(None)
        self.assertTrue(all(isinstance(error, sqlite3.DatabaseError) for error in errors))
        self.assertEqual(self.store.overview(15)["count"], 0)
        self.assertEqual(blocked_pair("/api/probe"), [None, None])
        self.assertEqual(self.store.overview(15)["count"], 2)

    def test_commit_window_is_durable_and_metrics_count_only_committed_groups(self):
        self.store._commit_window = .004
        arrived, release = threading.Event(), threading.Event()
        def window(seconds):
            self.assertEqual(seconds, .004)
            arrived.set()
            self.assertTrue(release.wait(3))
        with patch("storage.time.sleep", side_effect=window), ThreadPoolExecutor(2) as pool:
            a = pool.submit(self.store.record, "/api/probe", 200, 1, "a", "b")
            self.assertTrue(arrived.wait(3))
            b = pool.submit(self.store.record, "/api/probe", 200, 1, "a", "b")
            try:
                until = time.monotonic()+2
                while time.monotonic() < until:
                    with self.store._group_lock:
                        if len(self.store._waiting.rows) == 2:
                            break
                    release.wait(.001)
                else:
                    self.fail("Second probe did not join the first")
                self.assertFalse(a.done() or b.done())
                self.assertEqual(self.store.overview(15)["count"], 0)
            finally:
                release.set()
            a.result(timeout=3)
            b.result(timeout=3)
        self.assertEqual((self.store.commits, self.store.committed_rows), (1, 2))
        self.assertEqual(self.store.overview(15)["count"], 2)

    def test_no_user_supplied_paths_recorded(self):
        self.client.get("/doesnotexist")
        result = self.client.get("/api/overview")
        self.assertEqual(result.json["events"], [])
        self.assertIn("frame-ancestors 'none'", result.headers["Content-Security-Policy"])
        self.assertEqual(self.client.get("/api/overview?minutes=0").status_code, 400)

    def test_aggregation(self):
        with patch("storage.time.time", return_value=10000):
            self.store.record("/", 200, 20, "old", "a")
        with patch("storage.time.time", return_value=11000):
            self.store.record("/", 200, 15, "first", "a")
            self.store.record("/", 503, 25, "second", "b")
            data = self.client.get("/api/overview?minutes=15").json
            self.assertEqual(data["count"], sum(data["series"]))
            self.assertEqual([data[k] for k in ("count", "failures", "latency", "nodes")], [2, 1, 20, 2])
            self.assertEqual(data["series"][-1], 2)

    def test_liveness_independent_of_db(self):
        with patch.object(self.store, "query", side_effect=RuntimeError("sensitive")):
            self.assertEqual(self.client.get("/healthz").status_code, 200)
            for path in ("/readyz", "/api/overview", "/api/probe"):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 503)
                self.assertNotIn(b"sensitive", response.data)

    def test_failed_write_fails_readiness(self):
        with patch.object(self.store, "record", side_effect=RuntimeError):
            self.assertEqual(self.client.get("/readyz").status_code, 503)

    def test_production_does_not_fall_back(self):
        with patch.dict(os.environ, CS_ENV="prod", clear=True), patch("storage.subprocess.check_output") as cli:
            self.assertEqual(create_app().test_client().get("/readyz").status_code, 503)
            cli.assert_not_called()
