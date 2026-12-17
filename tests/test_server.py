"""The local server: it answers only this computer's pages, and bad input cannot break it."""

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from quantizer import jobs, system


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.TemporaryDirectory()
        os.environ["QUANTIZER_HOME"] = cls.home.name
        system.SETTINGS_DIR = system.Path(cls.home.name)
        system.SETTINGS_FILE = system.SETTINGS_DIR / "settings.json"
        system.LOG_FILE = system.SETTINGS_DIR / "quantizer.log"
        from quantizer.server import serve
        cls.httpd, cls.port = serve(18765)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.httpd.RequestHandlerClass.state.infer.shutdown()  # Windows cannot delete an open database
        cls.home.cleanup()

    def call(self, path, body=None, headers=None):
        h = {"X-Quantizer": "1"} if body is not None else {}
        h.update(headers or {})
        data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_page_has_security_headers(self):
        code, headers, _ = self.call("/")
        self.assertEqual(code, 200)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Frame-Options"], "DENY")

    def test_other_hosts_and_missing_header_are_refused(self):
        self.assertEqual(self.call("/api/state", headers={"Host": "evil.example:80"})[0], 403)
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/cancel", data=b"{}")
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(cm.exception.code, 403)

    def test_bad_bodies_get_answers_not_crashes(self):
        self.assertEqual(self.call("/api/inspect", b"[1, 2]")[0], 400)
        self.assertEqual(self.call("/api/inspect", b"not json")[0], 400)
        code, _, body = self.call("/api/settings", {"llama_bin": {"x": 1}, "other": "y", "theme": "dark"})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["settings"], {"theme": "dark"})

    def test_pause_and_resume_with_nothing_paused(self):
        code, _, body = self.call("/api/paused")
        self.assertEqual((code, json.loads(body)), (200, {"paused": None}))
        self.assertEqual(self.call("/api/pause", {})[0], 200)          # no job: nothing to do
        self.assertEqual(self.call("/api/resume", {})[0], 404)
        self.assertEqual(self.call("/api/paused/discard", {})[0], 200)

    def test_found_and_offline_continue(self):
        from tests.test_finder import model_dir
        from quantizer import jobs
        with tempfile.TemporaryDirectory() as d:
            work = jobs.work_dir_for(Path(d), "org/m", "m")
            model_dir(work / "download")
            (work / jobs.CHECKPOINT).write_text(json.dumps(
                {"source": "org/m", "name": "m", "stages": {"download": {"done": True, "path": "download"}}}))
            code, _, body = self.call("/api/found", {"dir": d})
            found = json.loads(body)["found"]
            self.assertEqual((code, found[0]["kind"], found[0]["source"]), (200, "saved", "org/m"))
            code, _, body = self.call("/api/inspect", {"source": "org/m", "saved": str(work)})
            r = json.loads(body)
            self.assertEqual((code, r["model"]["kind"], r.get("from_saved")), (200, "hf", True))
            code, _, body = self.call("/api/saved", {"source": "org/m", "output_dir": d})
            self.assertEqual(json.loads(body)["saved"]["next"], "Convert to GGUF")
        self.assertEqual(json.loads(self.call("/api/found", {"dir": "relative/path"})[2])["found"], [])

    def test_version_font_is_served(self):
        code, headers, body = self.call("/fonts/Spectral-Regular.woff2")
        self.assertEqual(code, 200)
        self.assertEqual(body[:4], b"wOF2")

    def test_static_files_stay_inside_web(self):
        self.assertEqual(self.call("/../app.py")[0], 404)
        self.assertEqual(self.call("/%2e%2e/app.py")[0], 404)

    def test_damaged_settings_file_is_ignored(self):
        system.SETTINGS_FILE.write_text('{"llama_bin": [1], "theme": "light"}', encoding="utf-8")
        self.assertEqual(system.load_settings(), {"theme": "light"})
        system.SETTINGS_FILE.write_text("[]", encoding="utf-8")
        self.assertEqual(system.load_settings(), {})


class OptionGuardTest(unittest.TestCase):
    def test_size_must_be_a_finite_number(self):
        for v in ("nan", "inf", "-inf", "x"):
            self.assertIsNone(jobs.Options.from_dict({"mode": "size", "size_gb": v}).size_gb)


if __name__ == "__main__":
    unittest.main()
