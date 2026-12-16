"""Start Enkefalos IQ: python app.py  (then it opens in your browser at the home page: Infer or Quantize)."""

import argparse
import logging
import threading
import webbrowser

from quantizer import launch
from quantizer.server import serve


def main() -> None:
    ap = argparse.ArgumentParser(description="Enkefalos IQ: chat with, and quantize, language models on this computer.")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ap.add_argument("--demo", action="store_true", help=argparse.SUPPRESS)  # development only: simulated jobs
    a = ap.parse_args()
    launch.setup_logging()
    httpd, port = serve(a.port, demo=a.demo)
    logging.getLogger("quantizer").info("started on port %d", port)
    url = f"http://127.0.0.1:{port}/"
    print(f"Enkefalos IQ is running at {url}  (Ctrl+C to stop)")
    if not a.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        launch.stop(httpd)
        print("Stopped.")


if __name__ == "__main__":
    main()
