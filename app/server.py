import os
import time
from pathlib import Path

from flask import Flask, g, request, send_file
from storage import Store


def create_app(store=None):
    app = Flask(__name__)
    env = os.getenv("CS_ENV", "local")
    if store is None:
        store = Store(os.getenv("CS_SQLITE", "cloudscale.sqlite") if env == "local" else None)
    node = os.getenv("CS_NODE", "local-01")
    zone = os.getenv("CS_ZONE", "localhost")
    engine = "SQLite" if store.path else "PostgreSQL"

    app.extensions["cloudscale_store"] = store

    @app.before_request
    def clock():
        g.start = time.perf_counter()

    @app.after_request
    def complete(response):
        response.headers.update({
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        })
        if request.endpoint in {"home", "overview", "probe"}:
            try:
                store.record(request.path, response.status_code,
                             round(1000 * (time.perf_counter() - g.start), 2), node, zone)
            except Exception as exc:
                app.logger.warning("telemetry write failed (%s)", type(exc).__name__)
                if request.endpoint == "probe":
                    response.status_code = 503
                    response.set_data('{"status":"unavailable"}')
        return response

    @app.get("/")
    def home():
        return send_file(Path(__file__).with_name("index.html"))

    @app.get("/healthz")
    def health():
        # Liveness deliberately survives an RDS failover.
        return {"status": "ok"}

    @app.get("/readyz")
    @app.get("/api/probe")
    def probe():
        try:
            store.query("SELECT 1 FROM events LIMIT 1")
            return {"status": "ok", "database": engine, "node": node, "zone": zone}
        except Exception:
            return {"status": "unavailable"}, 503

    @app.get("/api/overview")
    def overview():
        window = request.args.get("minutes", "60")
        if window not in {"15", "60", "360"}:
            return {"error": "Choose 15, 60 or 360 minutes"}, 400
        try:
            result = dict(store.overview(int(window)), environment=env, zone=zone, node=node,
                          database=engine, sample=env == "local" and os.getenv("CS_SAMPLE") == "1")
            if result["sample"] and store.path:
                result["local_runtime"] = dict(cpu_seconds=time.process_time(),
                                               commits=store.commits, rows=store.committed_rows)
            return result
        except Exception:
            return {"status": "unavailable"}, 503

    return app


class QueueWarnings:
    """Sample recurring Waitress depth warnings while its dispatcher is locked."""
    def __init__(self):
        self.next_log = 0
        self.suppressed = 0

    def filter(self, record):
        if record.msg != "Task queue depth is %d":
            return True
        now = time.monotonic()
        if now < self.next_log:
            self.suppressed += 1
            return False
        if self.suppressed:
            record.msg += f" ({self.suppressed} additional depth warnings since last sample)"
            self.suppressed = 0
        self.next_log = now + 1
        return True


def serve_local(app):
    """Serve loopback only. AWS uses the existing Gunicorn entry point."""
    import logging
    from waitress import serve

    logging.getLogger("waitress").setLevel(logging.INFO)
    queue_log = logging.getLogger("waitress.queue")
    warnings = QueueWarnings()
    queue_log.addFilter(warnings)
    try:
        # Allow concurrent requests to join a waiting SQLite write group.
        # Leave room for 160 load workers plus dashboard and health checks.
        serve(app, host="127.0.0.1", port=int(os.getenv("PORT", "8080")), threads=16,
              connection_limit=192)
    finally:
        queue_log.removeFilter(warnings)
        if warnings.suppressed:
            queue_log.warning("%d additional depth warnings before shutdown", warnings.suppressed)
        app.extensions["cloudscale_store"].close()


if __name__ == "__main__":
    serve_local(create_app())
