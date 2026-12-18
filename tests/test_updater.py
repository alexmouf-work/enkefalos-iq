"""The installed app finds, downloads, checks and installs a newer version."""

import hashlib
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from quantizer import updater

PAYLOAD = b"MZ fake installer " * 5000


class FakeReleases(BaseHTTPRequestHandler):
    latest = "0.2.0"
    sha = hashlib.sha256(PAYLOAD).hexdigest()
    hits = 0

    def log_message(self, *a):
        pass

    def _go(self, body: bool):
        type(self).hits += 1
        p = self.path
        if p == "/releases/latest":
            self.send_response(302)
            self.send_header("Location", f"http://{self.headers['Host']}/releases/tag/v{self.latest}")
            self.end_headers()
            return
        if p.endswith("/Enkefalos-IQ-Setup.exe.sha256"):
            data = f"{self.sha}  Enkefalos-IQ-Setup.exe\n".encode()
        elif p.endswith("/Enkefalos-IQ-Setup.exe"):
            data = PAYLOAD
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if body:
            self.wfile.write(data)

    def do_GET(self):
        self._go(True)

    def do_HEAD(self):
        self._go(False)


class Base(unittest.TestCase):
    def setUp(self):
        FakeReleases.latest, FakeReleases.sha = "0.2.0", hashlib.sha256(PAYLOAD).hexdigest()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeReleases)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}/releases"
        self.tmp = tempfile.TemporaryDirectory()
        self.u = updater.Updater(enabled=True, base=self.base, folder=Path(self.tmp.name), current="0.1.2")

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()


class Versions(unittest.TestCase):
    def test_newer(self):
        self.assertTrue(updater.newer("0.1.10", "0.1.9"))
        self.assertTrue(updater.newer("v0.2", "0.1.9"))
        self.assertFalse(updater.newer("0.1.2", "0.1.2"))
        self.assertFalse(updater.newer("0.1.2.0", "0.1.2"))
        self.assertFalse(updater.newer("garbage", "0.1.2"))


class Schedule(unittest.TestCase):
    def at(self, hh, mm, ss):
        t = time.mktime((2026, 12, 16, hh, mm, ss, 0, 0, -1))
        return updater.seconds_to_next_mark(t)

    def test_next_five_minute_mark(self):
        self.assertAlmostEqual(self.at(13, 2, 17), 163)      # 13:02:17 -> 13:05:00
        self.assertAlmostEqual(self.at(13, 4, 59), 1)
        self.assertAlmostEqual(self.at(13, 5, 0), 300)       # on the mark: the next one
        self.assertAlmostEqual(self.at(13, 57, 30), 150)     # 13:57:30 -> 14:00:00

    def test_off_in_the_source(self):
        u = updater.Updater()
        if not (updater.bundle.FROZEN and os.name == "nt"):
            self.assertEqual(u.snapshot()["state"], "off")
            u.check()                                       # does nothing
            self.assertIsNone(u.snapshot()["checked"])


class Check(Base):
    def test_latest_from_redirect(self):
        self.assertEqual(updater.latest_version(self.base), "0.2.0")

    def test_downloads_and_verifies(self):
        self.u.check()
        s = self.u.snapshot()
        self.assertEqual((s["state"], s["latest"], s["error"]), ("ready", "0.2.0", None))
        self.assertEqual(self.u.installer.read_bytes(), PAYLOAD)
        self.assertEqual(s["done"], len(PAYLOAD))
        hits = FakeReleases.hits
        self.u.check()                                      # already ready: no second download
        self.assertEqual(self.u.snapshot()["state"], "ready")
        self.assertLessEqual(FakeReleases.hits - hits, 1)

    def test_up_to_date(self):
        self.u.current = "0.2.0"
        self.u.check()
        s = self.u.snapshot()
        self.assertEqual((s["state"], s["latest"]), ("idle", "0.2.0"))
        self.assertIsNotNone(s["checked"])

    def test_bad_hash_is_refused(self):
        FakeReleases.sha = "0" * 64
        self.u.check()
        s = self.u.snapshot()
        self.assertEqual(s["state"], "error")
        self.assertIn("SHA-256", s["error"])
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_offline_is_an_error_not_a_crash(self):
        u = updater.Updater(enabled=True, base="http://127.0.0.1:9/releases", folder=Path(self.tmp.name), current="0.1.2")
        u.check()
        self.assertEqual(u.snapshot()["state"], "error")

    def test_newer_release_replaces_a_ready_one(self):
        self.u.check()
        first = self.u.installer
        FakeReleases.latest = "0.3.0"
        self.u.check()
        self.assertEqual(self.u.snapshot()["latest"], "0.3.0")
        self.assertFalse(first.exists())


class Install(Base):
    def test_args_and_once_only(self):
        self.u.check()
        self.u.mode, self.u.app_dir = "user", Path("D:/Apps/Enkefalos IQ")
        with mock.patch.object(updater.subprocess, "Popen") as popen:
            self.assertTrue(self.u.apply(relaunch=True))
            self.assertFalse(self.u.apply(relaunch=False))  # already started
        args = popen.call_args[0][0]
        self.assertEqual(args[0], str(self.u.installer))
        for a in ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/CURRENTUSER", "/update=1", "/relaunch=1"):
            self.assertIn(a, args)
        self.assertNotIn("/ALLUSERS", args)
        self.assertIn(f"/DIR={Path('D:/Apps/Enkefalos IQ')}", args, "installs over this copy, not a second one")
        self.assertEqual(self.u.snapshot()["state"], "installing")

    def test_nothing_ready(self):
        with mock.patch.object(updater.subprocess, "Popen") as popen:
            self.assertFalse(self.u.apply(relaunch=False))
        popen.assert_not_called()

    def test_all_users_waits_for_restart_now(self):
        """An install for all users needs permission: not on every close, only when the user asks."""
        self.u.check()
        self.u.mode = "all"
        with mock.patch.object(updater, "running_as_admin", return_value=False), \
             mock.patch.object(updater.subprocess, "Popen") as popen:
            self.assertTrue(self.u.snapshot()["needs_admin"])
            self.assertFalse(self.u.apply(relaunch=False))
            popen.assert_not_called()
            self.assertTrue(self.u.apply(relaunch=True))
        self.assertIn("/ALLUSERS", popen.call_args[0][0])


class Mode(unittest.TestCase):
    def test_the_installers_record_decides(self):
        with tempfile.TemporaryDirectory() as d:
            here = Path(d) / "Enkefalos IQ"
            here.mkdir()
            # a one-user install in a folder the user chose: not "all users", whatever the path looks like
            self.assertEqual(updater.install_mode(here, {"user": str(here) + os.sep}), "user")
            self.assertEqual(updater.install_mode(here, {"all": str(here), "user": "/elsewhere"}), "all")
            # both records (the old bug made a second copy): this copy's own record wins
            self.assertEqual(updater.install_mode(here, {"all": "/opt/Program Files/Enkefalos IQ", "user": str(here)}), "user")

    def test_no_record_uses_write_access(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(updater.install_mode(Path(d), {}), "user")
            self.assertEqual(updater.install_mode(Path(d) / "missing", {}), "all")


if __name__ == "__main__":
    unittest.main()
