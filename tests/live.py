"""Repeat the two-stage local demo test. Run while scripts/demo.py is serving."""
import argparse
import csv
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from exercise import get, measure_load


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port")
    base = f"http://127.0.0.1:{args.port}"
    ready = get(base, "/readyz")
    if ready.get("database") != "SQLite" or ready.get("status") != "ok":
        raise SystemExit("Start the local SQLite demo before testing")

    folder = Path(__file__).resolve().parents[1] / ".build"
    folder.mkdir(exist_ok=True)
    readings, reports = [], []
    start = time.monotonic()

    def sample(phase):
        d = get(base, "/api/overview?minutes=15")
        if d.get("environment") != "local" or not d.get("sample"):
            raise SystemExit("Only the local CloudScale sample dashboard is supported")
        row = dict(utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   elapsed=round(time.monotonic()-start, 1), phase=phase,
                   requests=d["count"], last30=d["series"][-1],
                   success=round(100 - 100*d["failures"]/max(1,d["count"]), 2),
                   avg_ms=d["latency"], nodes=d["nodes"])
        readings.append(row)
        print(json.dumps(row), flush=True)

    sample("Before")
    with ThreadPoolExecutor(max_workers=1) as executor:
        for rate in (3, 9):
            begin = time.monotonic()
            task = executor.submit(measure_load, base, 30, rate)
            time.sleep(15)
            sample(f"{rate}/s")
            report = task.result()
            reports.append(report)
            print(json.dumps(report), flush=True)
            time.sleep(max(0, begin+30-time.monotonic()))
            sample(f"{rate}/s")
    time.sleep(15)
    sample("Cooling")
    time.sleep(17)
    sample("After")

    for name, rows in [("live-metrics", readings), ("live-probes", reports)]:
        with (folder / f"{name}.csv").open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    if any(r["failed"] or r["skipped"] for r in reports):
        raise SystemExit("Load target missed or probe failed")


if __name__ == "__main__":
    main()
