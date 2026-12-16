"""Gated Hugging Face models: what the app sees and says, with Hugging Face replaced by a stand-in."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QUANTIZER_HOME", tempfile.mkdtemp(prefix="eiq-test-"))

try:
    from huggingface_hub.utils import GatedRepoError
except ImportError:  # the app works without it; these tests need it
    raise unittest.SkipTest("huggingface_hub is not installed")

from quantizer import launch, modelinfo, system  # noqa: E402
from quantizer.server import serve  # noqa: E402


def gated_error():
    return GatedRepoError("gated", response=mock.Mock(status_code=403, headers={}, request=None))


def info(gated=True):
    files = [SimpleNamespace(rfilename="model-00001.safetensors", size=2_000_000)]
    return SimpleNamespace(siblings=files, safetensors=SimpleNamespace(total=1_000_000, parameters={"BF16": 1}),
                           config={"architectures": ["Qwen"]}, gated=gated)


class FakeApi:
    """model_info visible or hidden; auth_check passes only with the right token."""
    hide = False

    def __init__(self, token=None):
        self.token = token

    def model_info(self, repo_id, files_metadata=False):
        if FakeApi.hide and self.token != "hf_good":
            raise gated_error()
        return info()

    def auth_check(self, repo_id):
        if self.token != "hf_good":
            raise gated_error()

    def whoami(self, token=None):
        if token != "hf_good":
            raise ValueError("bad token")
        return {"name": "someone"}


class InspectTest(unittest.TestCase):
    def setUp(self):
        FakeApi.hide = False
        p = mock.patch("huggingface_hub.HfApi", FakeApi)
        p.start()
        self.addCleanup(p.stop)

    def test_no_token_asks_for_one(self):
        with mock.patch("huggingface_hub.get_token", return_value=None):
            m = modelinfo.inspect_hf("owner/model")
        self.assertEqual(m.access, "token")

    def test_token_without_terms_asks_for_terms(self):
        m = modelinfo.inspect_hf("owner/model", "hf_other")
        self.assertEqual(m.access, "terms")

    def test_token_with_access(self):
        m = modelinfo.inspect_hf("owner/model", "hf_good")
        self.assertEqual((m.access, m.params), ("ok", 1_000_000))

    def test_hidden_details_are_a_gated_error(self):
        FakeApi.hide = True
        with mock.patch("huggingface_hub.get_token", return_value=None), \
                self.assertRaises(modelinfo.GatedError) as c:
            modelinfo.inspect_hf("owner/model")
        self.assertEqual((c.exception.repo_id, c.exception.access), ("owner/model", "token"))


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd, cls.port = serve(8990)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        launch.stop(cls.httpd, say=lambda *_: None)

    def setUp(self):
        FakeApi.hide = False
        system.save_settings({"hf_token": "", "hf_user": ""})
        for p in (mock.patch("huggingface_hub.HfApi", FakeApi), mock.patch("huggingface_hub.get_token", return_value=None)):
            p.start()
            self.addCleanup(p.stop)

    def post(self, path, body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=json.dumps(body).encode(),
                                     headers={"X-Quantizer": "1", "Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_token_is_checked_saved_and_hidden(self):
        code, r = self.post("/api/hf/token", {"token": "hf_bad"})
        self.assertEqual(code, 400)
        self.assertNotIn("hf_bad", json.dumps(r))
        code, r = self.post("/api/hf/token", {"token": "hf_good"})
        self.assertEqual((code, r["user"]), (200, "someone"))
        self.assertEqual(system.load_settings()["hf_token"], "hf_good")
        self.assertEqual(system.public_settings(system.load_settings())["hf_token"], "set")
        code, r = self.post("/api/hf/token", {"token": ""})
        self.assertEqual(system.load_settings().get("hf_token"), "")

    def test_gated_flow(self):
        code, r = self.post("/api/inspect", {"source": "owner/model"})
        self.assertEqual((code, r["model"]["access"]), (200, "token"))
        code, r = self.post("/api/start", {"source": "owner/model", "output": tempfile.mkdtemp(), "type": "Q4_K_M"})
        self.assertEqual(code, 400)
        self.assertIn("access", r["error"])
        self.post("/api/hf/token", {"token": "hf_good"})
        code, r = self.post("/api/inspect", {"source": "owner/model"})
        self.assertEqual(r["model"]["access"], "ok")
        FakeApi.hide = True
        self.post("/api/hf/token", {"token": ""})
        code, r = self.post("/api/inspect", {"source": "owner/model"})
        self.assertEqual((code, r["code"], r["repo"], r["access"]), (400, "gated", "owner/model", "token"))


if __name__ == "__main__":
    unittest.main()
