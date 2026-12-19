"""Start the dashboard with an isolated, temporary six-hour history."""
import os
import random
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from server import create_app, serve_local
from storage import Store


def demo(path):
    os.environ.update(CS_ENV="local", CS_SAMPLE="1", CS_NODE="demo-01", CS_ZONE="local-a")
    store = Store(path)
    rng = random.Random(10)
    now = int(time.time())
    records = []
    for minute in range(360):
        volume = [36, 48, 41, 62, 68, 55, 37, 46, 60, 77, 66, 81, 99, 88, 72,
                  53, 68, 76, 62, 55, 44, 57, 74, 92, 87, 105, 91, 63, 69, 81][minute // 2 % 30]
        for _ in range(volume + rng.randint(-8, 8)):
            node = rng.choice([1, 2, 3])
            records.append((now - (360 - minute) * 60 + rng.randrange(60),
                            rng.choice(["/", "/api/overview", "/api/probe", "/readyz"]),
                            503 if rng.random() < 0.003 else 200, rng.lognormvariate(3.48, .46),
                            f"demo-0{node}", "local-b" if node == 2 else "local-a"))
    with sqlite3.connect(path) as conn:
        conn.executemany("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)", records)
    conn.close()
    return create_app(store)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        serve_local(demo(Path(tmp) / "demo.sqlite"))
