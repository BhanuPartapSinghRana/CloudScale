"""Fixed-rate, loopback-only load with independent worker deadlines."""
import http.client
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from typing import NamedTuple

from exercise import local_get


WORKERS = 32
# At 200/s a 250 ms response window can occupy 50 connections. Reserve
# room for start jitter without changing the 50 ms deadline or request rate.
BURST_WORKERS = 64
# At 500/s the same 250 ms window spans 125 starts. Keep room for
# scheduling jitter and for slow responses beyond the p95 objective.
HIGH_RATE_WORKERS = 160
WARM_CONNECTIONS = 32
MAX_RATE = 1200
HIGH_RATE_LIMIT = 2400
clock = time.perf_counter


class Slot(NamedTuple):
    index: int
    worker: int
    due: float
    claimed: float
    start: float
    end: float
    outcome: str

    @property
    def lag_ms(self):
        return (self.start - self.due) * 1000

    @property
    def latency_ms(self):
        return (self.end - self.start) * 1000


class Schedule:
    """Claim the next *future* slot when a worker becomes free.

    No centralized dispatch thread, delayed work queue, or retry loop. Each
    worker owns at most one reservation and uses a connection exclusively.
    """
    def __init__(self, port, rate, seconds, workers=WORKERS):
        limit = HIGH_RATE_LIMIT if workers == HIGH_RATE_WORKERS else MAX_RATE
        if not (1 <= port <= 65535 and 1 <= rate <= limit and 1 <= seconds <= 120
                and 1 <= workers <= (HIGH_RATE_WORKERS if rate >= 500 else BURST_WORKERS)):
            raise ValueError("Invalid local test bounds")
        self.port, self.rate, self.seconds = port, rate, seconds
        self.total = rate * seconds
        self.workers = workers
        self.deadline = max(.05, 1 / rate)
        self.lock = threading.Lock()
        self.ready = threading.Barrier(workers + 1, action=self.arm, timeout=30)
        self.results = queue.SimpleQueue()
        self.stop = threading.Event()
        self.next_slot = self.active = self.peak = 0
        # Start with a small pool. Retain burst sockets to the end of the
        # hold so oscillating load cannot cause repeated connect/close waves.
        self.idle = queue.Queue(workers) if workers > BURST_WORKERS else None
        self.warm = WARM_CONNECTIONS if self.idle is not None else workers
        self.extra_connections = 0

    def arm(self):
        # All warm connections and worker threads exist before measurement.
        self.origin = clock() + .25

    def claim(self):
        with self.lock:
            if self.next_slot == self.total or self.stop.is_set():
                return None
            index = self.next_slot
            self.next_slot += 1
            return index, self.origin + index/self.rate, clock()

    def perform(self, conn, worker, index, due, claimed):
        if claimed > due:
            # All workers held earlier reservations when this slot came due.
            return Slot(index, worker, due, claimed, claimed, claimed, "busy")
        delay = due - clock()
        if delay > 0:
            time.sleep(delay)
        if self.idle is None:
            return self.send(conn, worker, index, due, claimed)
        try:
            conn = self.idle.get_nowait()
        except queue.Empty:
            before = clock()
            if before - due > self.deadline:
                return Slot(index, worker, due, claimed, before, before, "late")
            try:
                conn = self.connect()
            except OSError:
                return Slot(index, worker, due, claimed, before, clock(), "failed")
            with self.lock:
                self.extra_connections += 1
        try:
            # Check the deadline *after* acquiring or opening the socket.
            # A slow connect cannot turn a late start into a successful slot.
            return self.send(conn, worker, index, due, claimed)
        finally:
            if conn.sock is not None:
                try:
                    self.idle.put_nowait(conn)
                except queue.Full:
                    conn.close()

    def send(self, conn, worker, index, due, claimed):
        with self.lock:
            start = clock()
            if start - due > self.deadline:
                return Slot(index, worker, due, claimed, start, start, "late")
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            data = local_get(conn, "/api/probe", reuse=True)
            ok = data["status"] == "ok" and data["database"] == "SQLite"
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            conn.close()
            ok = False
        finally:
            end = clock()
            with self.lock:
                self.active -= 1
        return Slot(index, worker, due, claimed, start, end, "ok" if ok else "failed")

    def connect(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            conn.connect()
            return conn
        except BaseException:
            conn.close()
            raise

    def close_idle(self):
        if self.idle is not None:
            while True:
                try:
                    self.idle.get_nowait().close()
                except queue.Empty:
                    return

    def worker(self, number):
        conn = None
        try:
            if self.idle is None:
                conn = self.connect()
            elif number < self.warm:
                self.idle.put_nowait(self.connect())
            self.ready.wait()
            while reservation := self.claim():
                self.results.put(self.perform(conn, number, *reservation))
        except BaseException as error:
            self.results.put(error)
            self.stop.set()
            self.ready.abort()
            raise
        finally:
            if conn is not None:
                conn.close()

    def run(self, report, *, stop_on_miss=False):
        slots, times = [], []
        failures = 0
        expected = self.total
        with ExitStack() as stack:
            stack.callback(self.close_idle)
            pool = stack.enter_context(ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="probe"))
            jobs = [pool.submit(self.worker, i) for i in range(self.workers)]
            try:
                self.ready.wait()
                tick = self.origin + 2
                while len(slots) < expected:
                    try:
                        slot = self.results.get(timeout=max(0, tick-clock()))
                    except queue.Empty:
                        slot = None
                    if isinstance(slot, BaseException):
                        raise slot
                    if slot is not None:
                        slots.append(slot)
                        if stop_on_miss and slot.outcome != "ok":
                            # No perfect hold is possible. Drain every claimed
                            # slot, leaving the unreserved tail explicitly untested.
                            with self.lock:
                                self.stop.set()
                                expected = self.next_slot
                        if slot.outcome in {"ok", "failed"}:
                            times.append(slot.latency_ms)
                            failures += slot.outcome == "failed"
                            if failures >= 5 or (len(times) >= 20 and min(times[-20:]) > 2000):
                                raise RuntimeError("Stopped due to repeated failures or prolonged stalls")
                    now = clock()
                    if now >= tick and len(slots) < expected:
                        report(now, slots)
                        tick = now + 2
                for job in jobs:
                    job.result()
            finally:
                self.stop.set()
                self.ready.abort()
        # Include the final response even when it drains after the last deadline.
        end = max(self.origin + expected/self.rate, max(s.end for s in slots))
        time.sleep(max(0, end-clock()))
        return end, sorted(slots, key=lambda s: s.index)
