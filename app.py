"""Start Enkefalos IQ: python app.py  (then it opens in your browser at the home page: Infer or Quantize)."""

import argparse
import logging
import threading
import webbrowser
from logging.handlers import RotatingFileHandler

from quantizer import system
from quantizer.server import serve


def setup_logging() -> None:
    system.SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(system.LOG_FILE, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger("quantizer")
    root.setLevel(logging.INFO)
    root.addHandler(handler)


def main() -> None:
    ap = argparse.ArgumentParser(description="Enkefalos IQ: chat with, and quantize, language models on this computer.")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ap.add_argument("--demo", action="store_true", help=argparse.SUPPRESS)  # development only: simulated jobs
    a = ap.parse_args()
    setup_logging()
    httpd, port = serve(a.port, demo=a.demo)
    logging.getLogger("quantizer").info("started on port %d", port)
    url = f"http://127.0.0.1:{port}/"
    print(f"Enkefalos IQ is running at {url}  (Ctrl+C to stop)")
    if not a.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        state = httpd.RequestHandlerClass.state
        job = state.job
        if job and job.state == "running":
            print("Stopping the running job...")
            job.cancel()
            job.wait(timeout=15)
        state.infer.shutdown()
        print("Stopped.")


if __name__ == "__main__":
    main()
