"""Run the same local Flask sample with a native HTTP/1.1 event loop."""
import os
import tempfile
from pathlib import Path

from granian import Granian
from granian.constants import HTTPModes, Interfaces

from demo import create_app, demo
from storage import Store


def application():
    # Build the store in the worker, never pass live connections across spawn.
    os.environ.update(CS_ENV="local", CS_SAMPLE="1", CS_NODE="demo-01", CS_ZONE="local-a")
    return create_app(Store(os.environ["CS_SQLITE"], commit_window=.004))


def serve(path):
    if not path.exists():
        seeded = demo(path)
        seeded.extensions["cloudscale_store"].close()
    os.environ["CS_SQLITE"] = str(path.resolve())
    Granian(
        "native_demo:application", working_dir=Path(__file__).resolve().parent,
        address="127.0.0.1", port=int(os.getenv("PORT", "8080")),
        interface=Interfaces.WSGI, factory=True, http=HTTPModes.http1,
        workers=1, runtime_threads=1, blocking_threads=16, backpressure=192,
        websockets=False, log_access=False,
    ).serve()


if __name__ == "__main__":
    if os.getenv("CS_SQLITE"):
        serve(Path(os.environ["CS_SQLITE"]))
    else:
        with tempfile.TemporaryDirectory() as folder:
            serve(Path(folder) / "demo.sqlite")
