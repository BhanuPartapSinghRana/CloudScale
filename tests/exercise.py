"""Bounded HTTP tests and opt-in dev-only AWS scaling/recovery drills."""
import argparse
import concurrent.futures
import http.client
import json
import math
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from cloud import aws, deployment, fleet


class Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def get(base, path):
    url = urllib.parse.urlsplit(base)
    if url.scheme == "http" and url.hostname == "127.0.0.1":
        # Preserve the original fresh-connection workload for comparisons.
        conn = http.client.HTTPConnection("127.0.0.1", url.port, timeout=20)
        try:
            return local_get(conn, path, reuse=False)
        finally:
            conn.close()
    with urllib.request.build_opener(Direct).open(base + path, timeout=20) as response:
        if response.status != 200:
            raise ValueError(f"HTTP {response.status}")
        return json.load(response)


def local_get(conn, path, *, reuse):
    conn.request("GET", path, headers={} if reuse else {"Connection": "close"})
    with conn.getresponse() as response:
        if response.status != 200:
            raise ValueError(f"HTTP {response.status}")
        return json.load(response)


def smoke(base, cloud):
    for route in ["/healthz", "/readyz", "/api/probe"]:
        data = get(base, route)
        if data.get("status") != "ok" or (cloud and route != "/healthz" and data.get("database") != "PostgreSQL"):
            raise RuntimeError(f"Unexpected {route} response")
    data = get(base, "/api/overview?minutes=15")
    if sum(data["series"]) != data["count"] or not data["events"]:
        raise RuntimeError("Telemetry did not include any events or had an invalid total")
    print(json.dumps({"smoke": "passed", "database": data["database"], "environment": data["environment"]}))


def request(base):
    start = time.perf_counter()
    try:
        success = get(base, "/api/probe")["status"] == "ok"
    except (OSError, ValueError, KeyError, http.client.HTTPException):
        success = False
    return success, 1000 * (time.perf_counter() - start)


def measure_load(base, seconds, rps):
    workers = 8
    missed = busy = peak = 0
    jobs = []
    active = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        start = time.monotonic()
        for i in range(seconds * rps):
            deadline = start + i / rps
            time.sleep(max(deadline - time.monotonic(), 0))
            if time.monotonic() >= deadline + 1 / rps:
                missed += 1
                continue
            # Wait for each scheduled slot even when the previous one was full.
            active = [job for job in active if not job.done()]
            if len(active) >= workers:
                busy += 1
                continue
            job = pool.submit(request, base)
            active.append(job)
            jobs.append(job)
            peak = max(peak, len(active))
    samples = [job.result() for job in jobs]
    ms = sorted(latency for _, latency in samples)
    failures = sum(not ok for ok, _ in samples)
    return dict(target_rps=rps, scheduled=seconds * rps, sent=len(jobs), failed=failures,
                skipped=busy + missed, skipped_busy=busy, skipped_late=missed,
                peak_in_flight=peak, seconds=round(time.monotonic()-start, 2),
                p95_ms=round(ms[math.ceil(.95 * len(ms))-1], 2) if ms else None)


def load(base, seconds, rps):
    report = measure_load(base, seconds, rps)
    print(json.dumps(report), flush=True)
    if report["failed"] or report["skipped"]:
        raise SystemExit("Load target missed or probe failed")


def recovered(before, current, victim, desired):
    return (victim not in current and len(current) >= len(before)
            and desired >= len(before) and bool(current - before))


def drill(config, mode):
    group, before = fleet(config)
    count = len(before)
    if not count or count != group["DesiredCapacity"] or count != len(group["Instances"]):
        raise SystemExit("Wait for a stable fleet")
    refreshes = aws(config, "autoscaling", "describe-instance-refreshes",
                    "--auto-scaling-group-name", config["asg"], "--max-records", "1")
    if any(r["Status"] not in {"Successful","Failed","Cancelled","RollbackSuccessful","RollbackFailed"}
           for r in refreshes["InstanceRefreshes"]):
        raise SystemExit("Wait for the current refresh to finish")
    start = time.monotonic()
    failures = 0
    if mode == "scale":
        if count >= group["MaxSize"]:
            raise SystemExit("Fleet already at capacity")
        load(config["url"], 420, 6)
    else:
        if count < 2 or group["MinSize"] < 2:
            raise SystemExit("Apply min_instances = 2 before the recovery drill")
        victim = sorted(before)[0]
        print("Replacing one healthy dev instance without reducing desired capacity", flush=True)
        aws(config, "autoscaling", "terminate-instance-in-auto-scaling-group",
            "--instance-id", victim, "--no-should-decrement-desired-capacity")
    while time.monotonic() - start < 1200:
        group, now = fleet(config)
        desired = group["DesiredCapacity"]
        if not request(config["url"])[0]:
            failures += 1
        elapsed = round(time.monotonic()-start)
        print(json.dumps(dict(elapsed=elapsed, initial=count, healthy=len(now),
                              desired=desired, probe_failures=failures)), flush=True)
        if mode == "scale":
            passed = desired > count and len(now) > count and bool(now - before)
        else:
            passed = recovered(before, now, victim, desired)
        if passed:
            if failures:
                raise SystemExit("Fleet changed but availability probes failed")
            print(mode, "passed")
            return
        time.sleep(15)
    raise SystemExit("Timed out. Review ASG activity and target health.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["smoke", "load", "scale", "recover"])
    parser.add_argument("--env", choices=["local", "dev", "prod"], default="local")
    parser.add_argument("--seconds", type=int, default=15)
    parser.add_argument("--rps", type=int, default=4)
    parser.add_argument("--approve", choices=["load-dev","scale-dev","recover-dev"])
    args = parser.parse_args()
    if not (1 <= args.seconds <= 600 and 1 <= args.rps <= 10):
        parser.error("Use 1-600 seconds and 1-10 requests per second")
    if args.mode in {"recover","scale"} and args.env != "dev":
        parser.error("Drills are dev-only")
    if args.mode != "smoke" and args.env != "local":
        if args.env != "dev" or args.approve != args.mode + "-dev":
            parser.error("Cloud exercises require dev and explicit matching --approve")
    config = deployment(args.env) if args.env != "local" else None
    base = config["url"] if config else "http://127.0.0.1:8080"
    smoke(base, bool(config))
    if args.mode == "load":
        load(base, args.seconds, args.rps)
    elif args.mode in {"scale","recover"}:
        drill(config, args.mode)


if __name__ == "__main__":
    main()
