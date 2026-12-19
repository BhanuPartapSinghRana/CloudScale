"""Local SQLite capacity ramps, independent repeat tests and strict capacity search."""
import argparse
import csv
import http.client
import json
import math
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit

from exercise import get, local_get, request
from paced import (BURST_WORKERS, HIGH_RATE_LIMIT, HIGH_RATE_WORKERS, MAX_RATE,
                   WORKERS as PACED_WORKERS, Schedule)

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "app/static/capacity-data.json"
OUT = ROOT / ".build"
RATES = (5, 10, 15, 20, 30, 40, 55, 70, 90, 110, 130)
WORKERS = 16
STEP = 15
HOLD = 60
STRICT_RAMP = (110, 125, 150, 180, 220, 270, 330, 400, 480, 580, 700, 840, 1000, MAX_RATE)
RAMP_ABOVE_200 = (220, 250, 280, 320, 360, 400, 450, 500, 560, 630, 700, 800, 900, 1000, 1100, MAX_RATE)
RAMP_ABOVE_500 = (550, 600, 650, 700, 775, 850, 925, 1000, 1100, 1200,
                  1300, 1400, 1550, 1700, 1850, 2000, 2200, HIGH_RATE_LIMIT)
SEARCH_PROFILES = {
    100: (STRICT_RAMP, PACED_WORKERS),
    200: (RAMP_ABOVE_200, BURST_WORKERS),
    500: (RAMP_ABOVE_500, HIGH_RATE_WORKERS),
}
TRACE_COLUMNS = ["run", "slot", "worker", "due_ms", "reserved_ahead_ms",
                 "start_lag_ms", "latency_ms", "outcome"]
clock = time.perf_counter


def host_times():
    """Return cumulative idle and total processor ticks on Windows."""
    if sys.platform != "win32":
        return None
    import ctypes
    idle, kernel, user = (ctypes.c_uint64() for _ in range(3))
    if ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        # Kernel ticks include idle time.
        return idle.value, kernel.value + user.value
    return None


def cpu_percent(previous, current):
    if not previous or not current or current[1] <= previous[1]:
        return None
    busy = 1 - (current[0] - previous[0]) / (current[1] - previous[1])
    return round(max(0.0, min(100.0, 100 * busy)), 1)


class PersistentProbes:
    """One HTTP/1.1 connection per worker, closed after the pool drains."""
    def __init__(self, base):
        self.port = urlsplit(base).port
        self.local = threading.local()
        self.connections = []
        self.lock = threading.Lock()

    def request(self):
        start = clock()
        if not hasattr(self.local, "conn"):
            self.local.conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
            with self.lock:
                self.connections.append(self.local.conn)
        conn = self.local.conn
        try:
            data = local_get(conn, "/api/probe", reuse=True)
            ok = data["status"] == "ok"
        except (OSError, ValueError, KeyError, http.client.HTTPException):
            # Never retry a failed slot. Reset only for the next scheduled probe.
            conn.close()
            ok = False
        return ok, (clock() - start) * 1000

    def close(self):
        for conn in self.connections:
            conn.close()


def write_dashboard(text, final):
    start = clock()
    tmp = LIVE.with_suffix(".json.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(LIVE)
    except PermissionError:
        # A Windows reader may briefly hold the last sample open.
        if final:
            raise
    return (clock() - start) * 1000


def summary(phase, rate, seconds, duration, latencies, errors, busy, late, peak, *, strict=False):
    ordered = sorted(latencies)
    p95 = ordered[math.ceil(len(ordered)*.95)-1] if ordered else None
    delivered = (len(ordered) - errors) / max(duration, .001)
    passed = (len(ordered) + late + busy == seconds*rate and errors == 0
              and (not strict or busy + late == 0)
              and delivered >= rate*.99 and p95 is not None and p95 <= 250)
    return dict(phase=phase, target=rate, seconds=seconds, elapsed=round(duration, 3),
                sent=len(ordered), errors=errors, busy=busy, late=late, peak=peak,
                rps=round(delivered, 2), p95=round(p95, 1) if p95 is not None else None,
                max_ms=round(ordered[-1], 2) if ordered else None, strict=strict, passed=passed)


def display_p95(histogram, count):
    """Nearest-rank p95 at the dashboard's 0.1 ms display resolution."""
    remaining = math.ceil(count * .95)
    for ms in sorted(histogram):
        remaining -= histogram[ms]
        if remaining <= 0:
            return ms
    return None


def strict_search(run, *, baseline=100, budget=1800):
    """Screen above a verified baseline and confirm with two independent holds."""
    if baseline not in SEARCH_PROFILES:
        raise ValueError("Unsupported baseline for the local capacity search")
    begin = clock()
    low, high = baseline, None
    for rate in SEARCH_PROFILES[baseline][0]:
        if not run("Ramp", rate, STEP):
            high = rate
            break
        low = rate
    while high is not None and high-low > 1:
        mid = (low+high)//2
        if run("Refine", mid, STEP):
            low = mid
        else:
            high = mid

    # A screen pass alone is insufficient. If a hold misses, find a
    # repeatable lower rate and then refine between confirmed and missed.
    best, candidate = 0, low
    while candidate >= baseline and clock()-begin + 4*HOLD <= budget:
        if run("Hold 1/2", candidate, 2*HOLD) and run("Hold 2/2", candidate, 2*HOLD):
            best = candidate
            if high is None or high-best == 1:
                break
        else:
            high = candidate
            if high == baseline or high-best == 1:
                break
        candidate = (best+high)//2 if best else max(baseline, high*85//100)
    return best, high


def remaining_bracket(data, now):
    """Continue only a recent, time-limited search with at most two decisions left."""
    if (data["phase"] != "Complete" or "Search time limit reached" not in data["note"]
            or not 0 <= now - data["time"] <= 1800):
        raise ValueError("Expected a time-limited search completed in the last 30 minutes")
    stages = data["stages"]
    if stages[0]["target"] != RAMP_ABOVE_500[0] or any(
            not r["strict"] or r["workers"] != HIGH_RATE_WORKERS for r in stages):
        raise ValueError("Expected the 500 RPS search profile")
    best = max((b["target"] for a, b in zip(stages, stages[1:])
                if a["phase"].endswith("Hold 1/2") and b["phase"].endswith("Hold 2/2")
                and a["target"] == b["target"]
                and all(s["seconds"] == 120 and s["passed"] and not s["untested"]
                        and s["sent"] == s["target"] * 120 and not (s["busy"] or s["late"] or s["errors"])
                        for s in (a, b))), default=0)
    high = min((s["target"] for s in stages if not s["passed"] and s["target"] > best), default=0)
    if best < 500 or best != data["current"]["target"] or not 2 <= high - best <= 4:
        raise ValueError("Expected a confirmed rate 2 to 4 RPS below a miss")
    return best, high


def search(run):
    low = 0
    high = None
    for rate in RATES:
        if run("Ramp", rate, STEP):
            low = rate
        else:
            high = rate
            break
    while high is not None and low+1 < high:
        rate = (low+high)//2
        if run("Refine", rate, STEP):
            low = rate
        else:
            high = rate
    # A short passing step alone never qualifies. Fall back if the longer
    # trial exposes instability and refine the lower bound using full holds.
    best = 0
    candidate = low
    while candidate:
        if run("Hold", candidate, HOLD):
            best = candidate
            if candidate == low:
                break
        else:
            high = candidate
        if best and high-best <= 1:
            break
        candidate = (best+high)//2 if best else int(candidate*.8)
    return best, high


class Trial:
    def __init__(self, base, *, strict=False):
        self.base = base
        self.strict = strict
        self.stages = []
        self.points = [[0, 0, 0]]
        self.readings = []
        self.cpu_samples = []
        self.start = clock()
        self.current = summary("Baseline", 0, 0, 1, [], 0, 0, 0, 0)
        self.observe("Baseline")

    def observe(self, phase):
        d = get(self.base, "/api/overview?minutes=15")
        if d.get("environment") != "local" or d.get("database") != "SQLite" or not d.get("sample"):
            raise RuntimeError("Only the local CloudScale sample dashboard is supported")
        self.volume = d["series"][-1]
        self.success = round(100 - 100*d["failures"]/max(1, d["count"]), 2)
        self.readings.append(dict(utc=time.strftime("%H:%M:%S", time.gmtime()), phase=phase,
                                  elapsed=round(clock()-self.start, 1), requests=d["count"],
                                  latest_30s=self.volume, success_pct=self.success,
                                  avg_handler_ms=d["latency"], nodes=d["nodes"],
                                  **d.get("local_runtime", {})))
        print(json.dumps(self.readings[-1]), flush=True)

    def publish(self, phase, label, note, reporter=None, sample=None):
        payload = dict(phase=phase, label=label, note=note, current=self.current,
                       points=list(self.points), stages=list(self.stages), volume=self.volume,
                       success=self.success, time=time.time())

        def render():
            if sample is not None:
                payload["current"] = summary(*sample, strict=self.strict)
            return write_dashboard(json.dumps(payload), phase == "Complete")

        if reporter is not None:
            return reporter.submit(render)
        render()

    def save(self):
        for name, rows in [("capacity-stages", self.stages), ("capacity-dashboard", self.readings),
                           ("capacity-cpu", self.cpu_samples)]:
            if not rows:
                continue
            with (OUT / f"{name}.csv").open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)

    def run(self, phase, rate, seconds, *, reuse=False):
        if clock()-self.start > 720:
            raise RuntimeError("Local test time limit reached")
        latencies, pending = [], []
        busy = late = peak = errors = 0
        updates = []
        max_lag = max_wake = 0
        previous = 0

        def metrics(duration):
            return summary(phase, rate, seconds, duration, latencies, errors, busy, late, peak,
                           strict=self.strict)

        def reap(wait=False):
            nonlocal errors
            for future in pending.copy():
                if wait or future.done():
                    ok, ms = future.result()
                    latencies.append(ms)
                    errors += int(not ok)
                    pending.remove(future)

        def snapshot(now):
            nonlocal previous, last
            done = len(latencies)-errors
            self.points.append([round(now-self.start, 2), rate,
                                round((done-previous)/max(.001, now-last), 2)])
            previous, last = done, now
            # Sort and serialize in the reporter. The scheduler only snapshots
            # completed measurements, never defers or queues missed requests.
            sample = (phase, rate, seconds, now-start, list(latencies), errors, busy, late, peak)
            updates.append(self.publish(
                phase, f"{phase} · {min(seconds, round(now-start))} / {seconds} s",
                f"{done:,} / {rate*seconds:,} successful · Peak {peak}/{WORKERS} in flight"
                f" · {busy} busy · {late} late", reporter, sample))

        print(f"Starting {phase} {rate}/s for {seconds}s", flush=True)
        self.current = metrics(0)
        self.publish(phase, f"{phase} · {rate}/s", "Starting next stage…")
        # Only the request pool can send probes. Disk I/O cannot block dispatch.
        with ExitStack() as stack:
            if reuse:
                client = PersistentProbes(self.base)
                stack.callback(client.close)
                probe = client.request
            else:
                def probe():
                    return request(self.base)
            reporter = stack.enter_context(ThreadPoolExecutor(max_workers=1))
            pool = stack.enter_context(ThreadPoolExecutor(max_workers=WORKERS))
            start = last = clock()
            tick = start+2
            self.points.append([round(start-self.start, 2), rate, None])
            for i in range(rate*seconds):
                due = start + i/rate
                delay = due-clock()
                if delay > 0:
                    time.sleep(delay)
                max_wake = max(max_wake, clock()-due)
                reap()
                if errors >= 5 or (len(latencies) >= 20 and min(latencies[-20:]) > 2000):
                    raise RuntimeError("Stopped due to repeated failures or prolonged stalls")
                lag = clock()-due
                max_lag = max(max_lag, lag)
                if lag > max(.05, 1/rate):
                    late += 1
                elif len(pending) >= WORKERS:
                    busy += 1
                else:
                    pending.append(pool.submit(probe))
                    peak = max(peak, len(pending))
                now = clock()
                if now >= tick:
                    snapshot(now)
                    tick += 2
            reap(wait=True)
            time.sleep(max(0, start+seconds-clock()))
            end = clock()
            if end-last > .5:
                snapshot(end)
        self.current = metrics(end-start)
        self.current.update(max_dispatch_lag_ms=round(max_lag * 1000, 2),
                            max_wake_lag_ms=round(max_wake * 1000, 2),
                            max_publish_ms=round(max((f.result() for f in updates), default=0), 2))
        return self.record_stage(phase, rate)

    def record_stage(self, phase, rate):
        self.stages.append(self.current)
        print(json.dumps(self.current), flush=True)
        self.observe(f"{phase} {rate}/s")
        self.save()
        self.publish(phase, f"{phase} · {rate}/s", "Stage recorded")
        return self.current["passed"]

    def paced_hold(self, phase, rate, seconds, trace, *, stop_on_miss=False, workers=PACED_WORKERS):
        plan = Schedule(urlsplit(self.base).port, rate, seconds, workers=workers)
        previous = 0
        last = None
        self.current = summary(phase, rate, seconds, 0, [], 0, 0, 0, 0, strict=True)
        self.current["workers"] = plan.workers
        processed = busy = late = errors = 0
        lag = 0.0
        times = []
        histogram = Counter()
        previous_cpu = host_times()
        cpu_readings = []
        print(f"Starting {phase} at {rate}/s for {seconds}s", flush=True)
        self.publish(phase, phase, f"Opening {plan.warm} loopback connections for {plan.workers} workers…")

        def report(now, slots, final=False):
            nonlocal last, previous, processed, busy, late, errors, lag, previous_cpu
            if last is None:
                last = plan.origin
                self.points.append([round(last-self.start, 2), rate, None])
            # The final trace is sorted by slot, while live observations arrive
            # in completion order. Reconcile from scratch exactly once at the end.
            if final:
                processed = busy = late = errors = 0
                lag = 0.0
                times.clear()
            for s in slots[processed:]:
                if s.outcome in {"ok", "failed"}:
                    times.append(s.latency_ms)
                    if not final:
                        histogram[round(s.latency_ms, 1)] += 1
                errors += s.outcome == "failed"
                busy += s.outcome == "busy"
                late += s.outcome == "late"
                lag = max(lag, s.lag_ms)
            processed = len(slots)
            done = len(times)-errors
            duration = now-plan.origin
            if final:
                # Only the full, unrounded trace can certify a pass.
                self.current = summary(phase, rate, seconds, duration, times, errors, busy, late,
                                       plan.peak, strict=True)
            else:
                # Avoid repeatedly sorting up to 60,000 floats while workers
                # are still meeting their deadlines in the same interpreter.
                self.current.update(elapsed=round(duration, 3), sent=len(times), errors=errors,
                                    busy=busy, late=late, peak=plan.peak, rps=round(done/duration, 2),
                                    p95=display_p95(histogram, len(times)))
            self.current.update(workers=plan.workers, max_dispatch_lag_ms=round(lag, 2),
                                warm_connections=plan.warm, extra_connections=plan.extra_connections)
            current_cpu = host_times()
            cpu = cpu_percent(previous_cpu, current_cpu)
            previous_cpu = current_cpu
            if cpu is not None:
                cpu_readings.append(cpu)
                self.cpu_samples.append(dict(phase=phase, elapsed=round(duration, 3), host_pct=cpu,
                                             successful=done, skipped=busy+late, p95_ms=self.current["p95"]))
            self.current["host_cpu_peak"] = max(cpu_readings, default=None)
            self.current["host_cpu"] = cpu
            if now-last > .1:
                self.points.append([round(now-self.start, 2), rate, round((done-previous)/(now-last), 2)])
                previous, last = done, now
            if not final:
                self.publish(phase, f"{phase} · {min(seconds, round(duration))} / {seconds} s",
                             f"{done:,} / {plan.total:,} successful · Peak {plan.peak}/{plan.workers}"
                             f" in flight · {busy} busy · {late} late · Max lag {lag:.1f} ms")

        end, slots = plan.run(report, stop_on_miss=stop_on_miss)
        partial = stop_on_miss and any(s.outcome != "ok" for s in slots)
        if (len(slots) != plan.next_slot or (len(slots) != plan.total and not partial)
                or any(s.index != i for i, s in enumerate(slots))):
            raise RuntimeError("Missing or duplicated slot measurements")
        report(end, slots, final=True)
        self.current["untested"] = plan.total-len(slots)
        for s in slots:
            trace.writerow([phase, s.index, s.worker, round(1000*(s.due-plan.origin), 4),
                            round(1000*(s.due-s.claimed), 4), round(s.lag_ms, 4),
                            round(s.latency_ms, 4), s.outcome])
        del slots
        return self.record_stage(phase, rate)

    def verify_repeats(self, rate, repeats, *, control=True):
        # Separate the control from the pass criterion for the new worker pool.
        control_workers, workers = {200: (PACED_WORKERS, BURST_WORKERS),
                                    500: (BURST_WORKERS, HIGH_RATE_WORKERS)}[rate]
        seconds = 2 * HOLD
        with (OUT / "capacity-slots.csv").open("w", newline="", encoding="utf-8") as output:
            trace = csv.writer(output)
            trace.writerow(TRACE_COLUMNS)
            control_note = ""
            if control:
                passed = self.paced_hold(f"Control {control_workers}", rate, seconds, trace,
                                         workers=control_workers)
                output.flush()
                control_note = f" · {control_workers}-worker control {'passed' if passed else 'missed'}"
            results = []
            for i in range(1, repeats + 1):
                results.append(self.paced_hold(f"Run {i}/{repeats}", rate, seconds, trace,
                                               workers=workers))
                output.flush()
        measured = self.stages[-repeats:]
        good = sum(s["sent"]-s["errors"] for s in measured)
        skipped = sum(s["busy"] + s["late"] for s in measured)
        self.complete(f"{rate} req/s · {sum(results)}/{repeats} holds passed with {workers} workers"
                      f" · {good:,} / {repeats*rate*seconds:,} successful"
                      f" · {skipped:,} skipped{control_note}")
        return all(results)

    def finish_bracket(self):
        data = json.loads(LIVE.read_text(encoding="utf-8"))
        best, high = remaining_bracket(data, time.time())

        def read(name):
            with (OUT / f"capacity-{name}.csv").open(newline="", encoding="utf-8") as f:
                return list(csv.DictReader(f))

        stages = data["stages"]
        if read("stages") != [{k: "" if v is None else str(v) for k, v in s.items()} for s in stages]:
            raise ValueError("Stage history differs from the dashboard")
        trace_file = OUT / "capacity-slots.csv"
        with trace_file.open(encoding="utf-8") as f:
            rows = csv.reader(f)
            if next(rows) != TRACE_COLUMNS or Counter(r[0] for r in rows) != {
                    s["phase"]: s["sent"] + s["busy"] + s["late"] for s in stages}:
                raise ValueError("Slot history is incomplete")
        self.cpu_samples = read("cpu") if (OUT / "capacity-cpu.csv").exists() else []
        self.points = data["points"]
        # Show time between searches as idle, including the previous cooldown.
        self.start = clock() - (self.points[-1][0] + time.time() - data["time"])
        self.readings = read("dashboard")
        self.observe("Resume")
        self.points.append([round(clock() - self.start, 2), 0, 0])
        self.stages = stages
        with trace_file.open("a", newline="", encoding="utf-8") as output:
            trace = csv.writer(output)
            while high - best > 1:
                candidate = (best + high) // 2
                for i in (1, 2):
                    passed = self.paced_hold(f"{len(self.stages)+1:02} Hold {i}/2", candidate,
                                             2 * HOLD, trace, stop_on_miss=True,
                                             workers=HIGH_RATE_WORKERS)
                    output.flush()
                    if not passed:
                        high = candidate
                        break
                else:
                    best = candidate
        return self.finish_limit(best, high, 500)

    def find_limit(self, baseline=100):
        workers = SEARCH_PROFILES[baseline][1]
        with (OUT / "capacity-slots.csv").open("w", newline="", encoding="utf-8") as output:
            trace = csv.writer(output)
            trace.writerow(TRACE_COLUMNS)

            def run(label, rate, seconds):
                phase = f"{len(self.stages)+1:02} {label}"
                passed = self.paced_hold(phase, rate, seconds, trace, stop_on_miss=seconds > STEP,
                                         workers=workers)
                output.flush()
                return passed

            best, high = strict_search(run, baseline=baseline)
        return self.finish_limit(best, high, baseline)

    def finish_limit(self, best, high, baseline):
        if best:
            self.current = next(r for r in reversed(self.stages)
                                if r["target"] == best and "Hold 2/2" in r["phase"] and r["passed"])
            note = f"{best} req/s confirmed twice for 120 s · Zero skips and errors"
            note += f" · {high} req/s missed" if high else " · Test ceiling reached"
            if high and high > best + 1:
                note += " · Search time limit reached"
        else:
            note = f"No rate confirmed twice at or above {baseline} req/s"
        self.complete(note)
        return bool(best)

    def paced_series(self, repeats):
        rates = [100] * repeats if repeats else [88, 100]
        with (OUT / "capacity-slots.csv").open("w", newline="", encoding="utf-8") as output:
            trace = csv.writer(output)
            trace.writerow(TRACE_COLUMNS)
            for i, rate in enumerate(rates, 1):
                seconds = 2*HOLD if rate == 100 else HOLD
                self.paced_hold(f"Run {i}/{len(rates)}", rate, seconds, trace)
                output.flush()
        passed = sum(s["passed"] for s in self.stages)
        done = sum(s["sent"]-s["errors"] for s in self.stages)
        total = sum(s["seconds"]*s["target"] for s in self.stages)
        self.complete(f"{passed}/{len(rates)} holds passed · {done:,} / {total:,} successful"
                      " · Cards show the last hold")
        return passed == len(rates)

    def compare_tcp(self):
        self.run("Fresh TCP", 88, HOLD)
        self.run("Fresh TCP", 100, HOLD)
        for label in ("Keep-alive 1", "Keep-alive 2"):
            self.run(label, 100, HOLD, reuse=True)
        holds = [stage for stage in self.stages if stage["target"] == 100]
        passed = sum(stage["passed"] for stage in holds)
        self.complete(f"100 req/s · {passed}/{len(holds)} one-minute holds passed · Cards show the last hold")
        return all(stage["passed"] for stage in self.stages)

    def finish(self, best, high):
        final = next((r for r in self.stages if r["phase"] == "Hold" and r["target"] == best), self.current)
        note = (f"Best confirmed stage · {best} req/s for 60 seconds" if best
                else "No rate confirmed for 60 seconds")
        note += f" · {high} req/s missed the target" if high else " · Test ceiling reached"
        self.current = final
        self.complete(note)

    def complete(self, note):
        self.points.append([round(clock()-self.start, 2), 0, 0])
        for pause in (15, 17):
            self.publish("Cooling", "Load stopped", note)
            time.sleep(pause)
            self.observe("Cooling" if pause == 15 else "After")
            self.points.append([round(clock()-self.start, 2), 0, 0])
        self.save()
        self.publish("Complete", "Complete", note)
        print(note, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--no-control", action="store_true",
                        help="Run only the independent 500 RPS verification holds")
    parser.add_argument("--prefer-cpu", action="store_true",
                        help="On Windows, use AboveNormal scheduling for this local driver process")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--finish-bracket", action="store_true",
                      help="Resolve the last 2–4 RPS gap of a recent --find-limit 500 search")
    mode.add_argument("--find-limit", type=int, nargs="?", const=100, choices=tuple(SEARCH_PROFILES),
                      help="Ramp above a baseline, then require two clean 120-second holds")
    mode.add_argument("--repeat-100", type=int, choices=range(2, 6), metavar="N",
                      help="Run 2 to 5 independent 120s holds at 100 RPS with strict slot accounting")
    mode.add_argument("--repeat-200", type=int, choices=range(2, 6), metavar="N",
                      help="One 32-worker control and 2 to 5 strict 64-worker holds at 200 RPS")
    mode.add_argument("--repeat-500", type=int, choices=range(2, 6), metavar="N",
                      help="One 64-worker control and 2 to 5 strict 160-worker holds at 500 RPS")
    mode.add_argument("--zero-skips", action="store_true",
                      help="Verify 88 RPS for 60s and 100 RPS for 120s with keep-alive")
    mode.add_argument("--compare-tcp", action="store_true",
                      help="Compare fresh TCP and keep-alive with strict one-minute holds")
    args = parser.parse_args()
    if args.no_control and not args.repeat_500:
        parser.error("--no-control requires --repeat-500")
    if not 1 <= args.port <= 65535:
        parser.error("Invalid local port")
    repeats = args.repeat_500 or args.repeat_200
    if args.prefer_cpu and (sys.platform != "win32" or not (
            args.repeat_100 or repeats or args.find_limit or args.finish_bracket)):
        parser.error("--prefer-cpu requires Windows and a repeat or limit test")
    base = f"http://127.0.0.1:{args.port}"
    ready = get(base, "/readyz")
    if ready.get("database") != "SQLite" or ready.get("status") != "ok":
        raise SystemExit("Expected a healthy local demo")
    OUT.mkdir(exist_ok=True)
    trial = Trial(base, strict=bool(args.find_limit or args.finish_bracket or args.repeat_100 or repeats
                                   or args.zero_skips or args.compare_tcp))
    if args.prefer_cpu:
        # Scope the scheduling preference to this short-lived benchmark process.
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.SetPriorityClass.restype = wintypes.BOOL
        above_normal = 0x00008000
        if not kernel.SetPriorityClass(kernel.GetCurrentProcess(), above_normal):
            raise ctypes.WinError(ctypes.get_last_error())
        print("Driver priority AboveNormal", flush=True)
    try:
        if repeats:
            rate = 500 if args.repeat_500 else 200
            if not trial.verify_repeats(rate, repeats, control=not args.no_control):
                raise SystemExit(f"At least one {rate} RPS verification hold missed. See capacity-stages.csv")
        elif args.finish_bracket:
            trial.finish_bracket()
        elif args.find_limit:
            if not trial.find_limit(args.find_limit):
                raise SystemExit("No repeated zero-skip rate confirmed")
        elif trial.strict:
            passed = trial.compare_tcp() if args.compare_tcp else trial.paced_series(args.repeat_100)
            if not passed:
                raise SystemExit("At least one strict stage missed. See capacity-stages.csv")
        else:
            trial.finish(*search(trial.run))
    except (Exception, KeyboardInterrupt):
        if args.finish_bracket and not trial.stages:
            raise
        trial.save()
        trial.publish("Stopped", "Stopped", "Partial results only · Check the test log")
        raise


if __name__ == "__main__":
    main()
