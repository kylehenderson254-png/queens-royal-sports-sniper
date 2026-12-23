"""Optional launcher on the existing service. No keep-alive or paid odds requests."""
import os
import sys
import threading


def collect_loop(collect, connection, stop):
    failures = 0
    while not stop.is_set():
        try:
            url = connection()
            if not url:
                print("Sports unattended collection disabled or DB missing", flush=True)
                return
            snapshot = collect(url, "")
            if not snapshot[6]:
                raise ConnectionError("journal unavailable")
            print("Sports journal committed", len(snapshot[5]), "rows;",
                  len(snapshot[1]), "indexed games", flush=True)
            failures = 0
        except Exception as exc:
            failures = min(5, failures + 1)
            print("Sports collection failed", type(exc).__name__, flush=True)
        stop.wait(min(900, 60 * 2**(failures - 1)) if failures else 900)


def serve(collect, connection):
    from streamlit.web import cli
    stop = threading.Event()
    worker = threading.Thread(target=collect_loop, args=(collect, connection, stop),
                              daemon=True, name="sports-collector")
    sys.argv = ["streamlit", "run", "app.py", "--global.developmentMode=false", "--server.address", "0.0.0.0",
                "--server.port", os.environ["PORT"]]
    worker.start()
    try:
        cli.main()
    finally:
        stop.set()
