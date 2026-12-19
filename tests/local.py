"""HTTP checks against a disposable localhost database and port."""
import logging
import sys
import tempfile
import threading
from pathlib import Path

from werkzeug.serving import make_server

from exercise import load, smoke
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from server import create_app
from storage import Store


def main():
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "requests.sqlite")
        app = create_app(store)
        server = make_server("127.0.0.1", 0, app, threaded=True)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            smoke(base, False)
            load(base, 15, 4)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            store.close()


if __name__ == "__main__":
    main()
