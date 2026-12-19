import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import capacity
import paced


class CapacityTests(unittest.TestCase):
    def bracket(self):
        def stage(name, target, passed, seconds=120):
            return dict(phase=name, target=target, strict=True, workers=160, passed=passed,
                        seconds=seconds, sent=target*seconds-int(not passed), busy=0,
                        late=int(not passed), errors=0, untested=0)
        return dict(phase="Complete", note="Search time limit reached", time=100,
                    current={"target": 500}, points=[[1,0,0]],
                    stages=[stage("01 Ramp", 550, True, 15), stage("02 Hold 1/2", 500, True),
                            stage("03 Hold 2/2", 500, True), stage("04 Hold 1/2", 504, False)])

    def test_finish_requires_recent_matching_pair_and_narrow_gap(self):
        data = self.bracket()
        self.assertEqual(capacity.remaining_bracket(data, 120), (500, 504))
        for bad in (dict(time=-1900), dict(phase="Stopped"), dict(note="Complete")):
            with self.assertRaises(ValueError):
                capacity.remaining_bracket({**data, **bad}, 120)
        for i, bad in ((2, dict(late=1)), (1, dict(passed=False)), (3, dict(target=505)),
                       (3, dict(target=501)), (0, dict(workers=64))):
            invalid = self.bracket()
            invalid["stages"][i].update(**bad)
            with self.assertRaises(ValueError):
                capacity.remaining_bracket(invalid, 120)

    def test_finish_preserves_trace_and_requires_both_holds(self):
        trial = capacity.Trial.__new__(capacity.Trial)
        data = self.bracket()
        calls = []

        def hold(phase, rate, seconds, trace, *, stop_on_miss, workers):
            self.assertEqual((seconds, stop_on_miss, workers), (120, True, 160))
            calls.append(rate)
            trial.stages.append(dict(phase=phase, target=rate, passed=True))
            return rate == 501 or phase.endswith("1/2")

        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            live = out / "data.json"
            live.write_text(json.dumps(data), encoding="utf-8")
            with (out / "capacity-stages.csv").open("w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=data["stages"][0].keys())
                writer.writeheader()
                writer.writerows(data["stages"])
            (out / "capacity-dashboard.csv").write_text("phase\nBaseline\n")
            trace = out / "capacity-slots.csv"
            with trace.open("w", newline="") as f:
                csv.writer(f).writerow(capacity.TRACE_COLUMNS)
                for s in data["stages"]:
                    f.write((s["phase"] + ",0\n") * (s["sent"] + s["late"]))
            size = trace.stat().st_size
            with patch("capacity.LIVE", live), patch("capacity.OUT", out), \
                    patch("capacity.time.time", return_value=123), patch.object(trial, "observe"), \
                    patch.object(trial, "paced_hold", side_effect=hold), patch.object(trial, "complete"):
                self.assertTrue(trial.finish_bracket())
            self.assertEqual(calls, [502, 502, 501, 501])
            self.assertEqual(trial.current["target"], 501)
            self.assertEqual(trace.stat().st_size, size)

    def test_500_search_keeps_the_verified_pool_and_requires_a_clean_pair(self):
        trial = capacity.Trial.__new__(capacity.Trial)
        trial.stages = []

        def hold(phase, rate, seconds, trace, *, stop_on_miss, workers):
            self.assertEqual(workers, 160)
            self.assertEqual(stop_on_miss, seconds == 120)
            self.assertEqual(paced.Schedule(8081, rate, seconds, workers).warm, 32)
            ok = rate <= (1237 if phase.endswith("Hold 2/2") else 1295)
            trial.stages.append(dict(phase=phase, target=rate, passed=ok))
            return ok

        with patch.object(trial, "paced_hold", side_effect=hold), \
                patch.object(trial, "complete"), patch("capacity.OUT"):
            self.assertTrue(trial.find_limit(500))
        self.assertEqual([r["target"] for r in trial.stages[:3]], [550, 600, 650])
        self.assertEqual(trial.current["target"], 1237)
        self.assertIn("Hold 2/2", trial.current["phase"])
        self.assertTrue(any(r["target"] == 1238 and not r["passed"] for r in trial.stages))

    def test_500_search_ceiling_and_fallback(self):
        self.assertEqual(capacity.strict_search(lambda *_: True, baseline=500),
                         (paced.HIGH_RATE_LIMIT, None))
        self.assertEqual(capacity.strict_search(lambda _, r, __: r <= 500, baseline=500),
                         (500, 501))
        self.assertEqual(capacity.strict_search(lambda *_: False, baseline=500), (0, 500))
        with self.assertRaises(ValueError):
            paced.Schedule(8081, paced.HIGH_RATE_LIMIT+1, 120, 160)

    def test_host_cpu_excludes_idle_ticks(self):
        self.assertEqual(capacity.cpu_percent((60, 150), (80, 250)), 80.0)
        self.assertIsNone(capacity.cpu_percent(None, None))
        self.assertIsNone(capacity.cpu_percent((60, 150), (60, 150)))

    def test_three_holds_without_control_include_every_miss(self):
        trial = capacity.Trial.__new__(capacity.Trial)
        trial.stages = []
        def hold(phase, rate, seconds, trace, *, workers):
            self.assertEqual((rate, seconds, workers), (500, 120, 160))
            miss = int(phase == "Run 2/3")
            trial.stages.append(dict(sent=60000-miss, errors=0, late=miss, busy=0))
            return not miss
        with patch.object(trial, "paced_hold", side_effect=hold), \
                patch.object(trial, "complete") as complete, patch("capacity.OUT"):
            self.assertFalse(trial.verify_repeats(500, 3, control=False))
        self.assertEqual(len(trial.stages), 3)
        self.assertIn("1 skipped", complete.call_args.args[0])
        self.assertNotIn("control", complete.call_args.args[0])

    def test_incremental_dashboard_p95_matches_final_display(self):
        histogram = capacity.Counter()
        self.assertIsNone(capacity.display_p95(histogram, 0))
        times = [2.34, 4.95, 4.96, 11.001] * 250 + [250.01] * 60
        for count, ms in enumerate(times, 1):
            histogram[round(ms, 1)] += 1
            if count in (1, 10, 1000, len(times)):
                full = capacity.summary("Test", count, 1, 1, times[:count], 0, 0, 0, 4, strict=True)
                self.assertEqual(capacity.display_p95(histogram, count), full["p95"])
        self.assertEqual(full["p95"], 250.0)
        self.assertFalse(full["passed"])

    def test_search_above_200_reuses_verified_worker_limit(self):
        trial = capacity.Trial.__new__(capacity.Trial)
        trial.stages = []
        def hold(phase, rate, seconds, trace, *, stop_on_miss, workers):
            self.assertEqual(workers, 64)
            self.assertGreaterEqual(rate, 200)
            self.assertEqual(stop_on_miss, seconds == 120)
            ok = rate <= 245 and (seconds < 120 or rate <= 233)
            trial.stages.append(dict(phase=phase, target=rate, passed=ok))
            return ok
        with patch.object(trial, "paced_hold", side_effect=hold), \
                patch.object(trial, "complete"), patch("capacity.OUT"):
            self.assertTrue(trial.find_limit(200))
        self.assertEqual(trial.stages[0]["target"], 220)
        self.assertEqual(trial.current["target"], 233)
        self.assertEqual(sum(s["target"]==233 and "Hold" in s["phase"] and s["passed"]
                             for s in trial.stages), 2)
        self.assertTrue(any(s["target"]==234 and not s["passed"] for s in trial.stages))

    def test_search_above_200_requires_current_confirmation(self):
        self.assertEqual(capacity.strict_search(lambda *_: False, baseline=200), (0, 200))
        self.assertEqual(capacity.strict_search(lambda _, r, __: r <= 200, baseline=200), (200, 201))
        with self.assertRaises(ValueError):
            capacity.strict_search(lambda *_: True, baseline=201)

    def test_200_worker_control_and_strict_repeats(self):
        trial = capacity.Trial.__new__(capacity.Trial)
        def hold(phase, rate, seconds, trace, *, workers):
            self.assertEqual((rate, seconds), (200,120))
            trial.stages.append(dict(phase=phase, sent=23999 if phase==miss else 24000,
                                     errors=0, workers=workers, busy=int(phase == miss), late=0))
            return phase != miss
        for miss, success in [("Control 32", True), ("Run 2/3", False), (None, True)]:
            trial.stages = []
            with patch.object(trial, "paced_hold", side_effect=hold), \
                    patch.object(trial, "complete"), patch("capacity.OUT"):
                self.assertEqual(trial.verify_repeats(200, 3), success)
            self.assertEqual([s["workers"] for s in trial.stages], [32,64,64,64])
        self.assertEqual(paced.Schedule(8081, 200, 120, 64).deadline, .05)
        with self.assertRaises(ValueError):
            paced.Schedule(8081, 200, 120, 65)

    def test_500_control_does_not_mask_a_missed_repeat(self):
        trial = capacity.Trial.__new__(capacity.Trial)
        def hold(phase, rate, seconds, trace, *, workers):
            self.assertEqual((rate, seconds), (500, 120))
            trial.stages.append(dict(sent=59999 if phase == miss else 60000,
                                     errors=0, workers=workers, busy=int(phase == miss), late=0))
            return phase != miss
        for miss, success in [("Control 64", True), ("Run 2/3", False), (None, True)]:
            trial.stages = []
            with patch.object(trial, "paced_hold", side_effect=hold), \
                    patch.object(trial, "complete") as complete, patch("capacity.OUT"):
                self.assertEqual(trial.verify_repeats(500, 3), success)
            self.assertEqual([s["workers"] for s in trial.stages], [64, 160, 160, 160])
            self.assertIn("180,000 / 180,000" if success else "179,999 / 180,000",
                          complete.call_args.args[0])
        plan = paced.Schedule(8081, 500, 120, 160)
        self.assertEqual((plan.total, plan.deadline), (60000, .05))
        with self.assertRaises(ValueError):
            paced.Schedule(8081, 500, 120, 161)

    def test_strict_bracket_needs_two_holds(self):
        runs = []
        def trial(label, rate, seconds):
            runs.append((label, rate, seconds))
            return rate <= 347
        self.assertEqual(capacity.strict_search(trial), (347, 348))
        self.assertEqual(runs[-2:], [("Hold 1/2",347,120), ("Hold 2/2",347,120)])

    def test_warm_connections_are_shared_and_closed_after_drain(self):
        plan = paced.Schedule(8081, 500, 1, workers=160)
        conn = Mock()
        plan.idle.put_nowait(conn)
        with patch("paced.clock", return_value=1.001), \
                patch("paced.local_get", return_value={"status":"ok","database":"SQLite"}) as get:
            for i in range(2):
                self.assertEqual(plan.perform(None, i, i, 1, 0).outcome, "ok")
            self.assertEqual([c.args[0] for c in get.call_args_list], [conn, conn])
        self.assertEqual((plan.warm, plan.extra_connections), (32, 0))
        plan.close_idle()
        conn.close.assert_called_once()

    def test_500_pool_drains_real_workers_after_the_last_slot(self):
        plan = paced.Schedule(8081, 500, 1, workers=160)
        with patch("paced.http.client.HTTPConnection") as http, \
                patch("paced.local_get", return_value={"status":"ok","database":"SQLite"}) as get:
            end, slots = plan.run(lambda *args: None)
        self.assertEqual([s.index for s in slots], list(range(500)))
        self.assertEqual(get.call_count, sum(s.outcome == "ok" for s in slots))
        self.assertEqual(http.call_count, 32 + plan.extra_connections)
        self.assertEqual(http.return_value.close.call_count, http.call_count)
        self.assertTrue(plan.idle.empty())
        self.assertGreaterEqual(end-plan.origin, 1)

    def test_overflow_connection_cannot_hide_a_missed_deadline(self):
        plan = paced.Schedule(8081, 500, 1, workers=160)
        with patch.object(plan, "connect") as connect, patch("paced.local_get") as get, \
                patch("paced.clock", side_effect=[1, 1, 1.051]):
            slot = plan.perform(None, 0, 0, 1, 0)
        self.assertEqual((slot.outcome, plan.extra_connections), ("late", 1))
        get.assert_not_called()
        plan.close_idle()
        connect.return_value.close.assert_called_once()

    def test_burst_sockets_survive_until_drain(self):
        plan = paced.Schedule(8081, 500, 1, workers=160)
        connections = [Mock() for _ in range(40)]
        def burst(conn, path, *, reuse):
            self.assertTrue(reuse)
            for other in connections[1:]:
                plan.idle.put_nowait(other)
            return {"status":"ok", "database":"SQLite"}
        with patch.object(plan, "connect", return_value=connections[0]), \
                patch("paced.clock", return_value=1.001), patch("paced.local_get", side_effect=burst):
            self.assertEqual(plan.perform(None, 0, 0, 1, 0).outcome, "ok")
        self.assertEqual(plan.idle.qsize(), 40)
        plan.close_idle()
        for conn in connections:
            conn.close.assert_called_once()

    def test_overflow_connect_error_is_recorded_once(self):
        plan = paced.Schedule(8081, 500, 1, workers=160)
        with patch.object(plan, "connect", side_effect=ConnectionResetError) as connect, \
                patch("paced.clock", return_value=1.001):
            self.assertEqual(plan.perform(None, 0, 0, 1, 0).outcome, "failed")
        connect.assert_called_once()

    def test_failed_second_hold_reduces_limit(self):
        def trial(label, rate, seconds):
            return rate <= (181 if label == "Hold 2/2" else 210)
        self.assertEqual(capacity.strict_search(trial), (181, 182))

    def test_search_cannot_assume_prior_baseline(self):
        self.assertEqual(capacity.strict_search(lambda *_: False), (0, 100))
        self.assertEqual(capacity.strict_search(lambda *_: True), (paced.MAX_RATE, None))
        with self.assertRaises(ValueError):
            paced.Schedule(8081, paced.MAX_RATE+1, 120)

    def test_stop_on_miss_drains_only_reserved_slots(self):
        with patch("paced.http.client.HTTPConnection"), \
                patch("paced.local_get", return_value={"status":"failed"}):
            plan = paced.Schedule(8081, 110, 5, workers=2)
            end, slots = plan.run(lambda *args: None, stop_on_miss=True)
            self.assertTrue(any(s.outcome != "ok" for s in slots))
            self.assertEqual([s.index for s in slots], list(range(plan.next_slot)))
            self.assertLess(len(slots), plan.total)
            self.assertGreaterEqual(end, max(s.end for s in slots))

    def test_overdue_and_exhausted_slots_are_dropped_without_sending(self):
        plan = paced.Schedule(8081, 100, 120)
        conn = Mock()
        with patch("paced.clock", return_value=1.051):
            self.assertEqual(plan.perform(conn, 1, 0, 1, .2).outcome, "late")
            self.assertEqual(plan.perform(conn, 1, 1, 1.01, 1.011).outcome, "busy")
        conn.request.assert_not_called()
        self.assertEqual(plan.active, 0)

    def test_paced_failure_is_counted_once(self):
        plan = paced.Schedule(8081, 100, 120)
        conn = Mock()
        with patch("paced.clock", return_value=1.002), \
                patch("paced.local_get", side_effect=ConnectionResetError) as get:
            self.assertEqual(plan.perform(conn, 0, 0, 1, .9).outcome, "failed")
            get.assert_called_once_with(conn, "/api/probe", reuse=True)
            conn.close.assert_called_once()
        self.assertEqual((plan.active, plan.peak), (0, 1))

    def test_worker_reservations_and_reconciliation(self):
        with patch("paced.http.client.HTTPConnection") as http, \
                patch("paced.local_get", return_value={"status":"ok", "database":"SQLite"}) as get:
            plan = paced.Schedule(8081, 100, 1, workers=4)
            end, slots = plan.run(lambda *args: None)
            self.assertEqual([s.index for s in slots], list(range(100)))
            self.assertEqual(http.return_value.connect.call_count, 4)
            self.assertEqual(http.return_value.close.call_count, 4)
            self.assertEqual(get.call_count, sum(s.outcome == "ok" for s in slots))
            self.assertGreaterEqual(end-plan.origin, 1)
            self.assertLessEqual(plan.peak, 4)
            for s in slots:
                self.assertAlmostEqual(s.due-plan.origin, s.index/100, places=5)
                if s.outcome == "ok":
                    self.assertLessEqual(s.lag_ms, 50)

    def test_repeat_requires_all_holds_and_preserves_misses(self):
        trial = capacity.Trial.__new__(capacity.Trial)
        trial.stages = []
        def hold(phase, rate, seconds, trace):
            trial.stages.append(dict(target=rate, seconds=seconds, sent=12000, errors=0,
                                     passed=phase != "Run 2/3"))
        with patch.object(trial, "paced_hold", side_effect=hold), \
                patch.object(trial, "complete"), patch("capacity.OUT"):
            self.assertFalse(trial.paced_series(3))
        self.assertEqual([(s["target"],s["seconds"]) for s in trial.stages], [(100,120)]*3)

    def test_strict_requires_every_slot(self):
        def strict(sent, busy=0, late=0, failures=0):
            return capacity.summary("Hold", 100, 60, 60, [4]*sent, failures, busy, late,
                                    16, strict=True)["passed"]
        self.assertTrue(strict(6000))
        self.assertFalse(strict(5999, busy=1))
        self.assertFalse(strict(5999, late=1))
        self.assertFalse(strict(5999))
        self.assertFalse(strict(6000, failures=1))

    def test_connection_reuse_and_no_retry(self):
        with patch("capacity.http.client.HTTPConnection") as http:
            client = capacity.PersistentProbes("http://127.0.0.1:8081")
            conn = http.return_value
            response = conn.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b'{"status":"ok"}'
            self.assertTrue(client.request()[0])
            self.assertTrue(client.request()[0])
            http.assert_called_once_with("127.0.0.1", 8081, timeout=20)
            conn.request.assert_called_with("GET", "/api/probe", headers={})
            conn.close.assert_not_called()
            conn.request.side_effect = ConnectionResetError()
            self.assertFalse(client.request()[0])
            self.assertEqual(conn.request.call_count, 3)
            conn.close.assert_called_once()
            client.close()

    def test_rate_threshold_and_latency(self):
        def check(samples, errors=0):
            return capacity.summary("Hold", 10, 60, 60, samples, errors, 600-len(samples), 0, 2)["passed"]
        self.assertTrue(check([250]*594))
        self.assertFalse(check([251]*600))
        self.assertFalse(check([1]*593))
        self.assertFalse(check([5]*600, errors=1))

    def test_refine_then_hold(self):
        runs = []
        def trial(phase, rate, duration):
            runs.append((phase, rate, duration))
            return rate <= 23
        self.assertEqual(capacity.search(trial), (23, 24))
        self.assertEqual(runs[-1], ("Hold", 23, 60))

    def test_longer_hold_can_lower_result(self):
        def trial(phase, rate, duration):
            return rate <= (12 if duration == 60 else 19)
        self.assertEqual(capacity.search(trial), (12, 13))

    def test_limits(self):
        self.assertEqual(capacity.search(lambda *_: False), (0, 1))
        self.assertEqual(capacity.search(lambda *_: True), (max(capacity.RATES), None))
