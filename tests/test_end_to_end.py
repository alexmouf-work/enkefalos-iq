"""A real run with llama.cpp, when it is installed.

Set QUANTIZER_LLAMA_BIN, QUANTIZER_LLAMA_SRC and QUANTIZER_TEST_MODEL (a small safetensors model folder) to run it.
Skipped otherwise.
"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from quantizer import jobs, modelinfo

MODEL = os.environ.get("QUANTIZER_TEST_MODEL")
READY = MODEL and os.environ.get("QUANTIZER_LLAMA_BIN") and os.environ.get("QUANTIZER_LLAMA_SRC")


@unittest.skipUnless(READY, "llama.cpp or the test model is not set")
class EndToEndTest(unittest.TestCase):
    def run_job(self, opts: dict) -> dict:
        with tempfile.TemporaryDirectory() as out:
            o = jobs.Options.from_dict({"source": MODEL, "output_dir": out, **opts})
            info = modelinfo.inspect(MODEL)
            j = jobs.Job(o, info, {})
            j.check()
            j.start()
            fractions = []
            while j.thread.is_alive():
                fractions.append(j.snapshot()["fraction"])
                time.sleep(0.2)
            snap = j.snapshot()
            self.assertEqual(snap["state"], "done", snap["error"])
            self.assertEqual(fractions, sorted(fractions), "the bar moved back")
            path = Path(snap["output"]["path"])
            self.assertTrue(path.exists())
            q = modelinfo.inspect(str(path))
            self.assertFalse(any(Path(out).glob(".quantizer-work-*")), "working files were left")
            return {"snap": snap, "info": q, "bytes": path.stat().st_size}

    def test_precision_with_imatrix(self):
        r = self.run_job({"type": "Q4_K_M", "imatrix": True, "chunks": 8})
        self.assertTrue(r["info"].quantized)
        self.assertEqual([s["state"] for s in r["snap"]["stages"]], ["done"] * 4)

    def test_target_size(self):
        info = modelinfo.inspect(MODEL)
        target = info.params * 4 / 8 / 1e9          # 4 bits per weight
        r = self.run_job({"mode": "size", "size_gb": round(target, 3), "imatrix": True, "chunks": 8})
        self.assertLess(r["bytes"], info.bytes)

    def test_cancel_keeps_progress(self):
        with tempfile.TemporaryDirectory() as out:
            o = jobs.Options.from_dict({"source": MODEL, "output_dir": out, "type": "Q8_0", "imatrix": True,
                                        "chunks": 64})
            j = jobs.Job(o, modelinfo.inspect(MODEL), {})
            j.start()
            time.sleep(3)
            j.cancel()
            j.thread.join(60)
            self.assertEqual(j.state, "cancelled")
            self.assertEqual([p.name for p in Path(out).iterdir()], [j.work_dir.name])   # no half-written output
            saved = jobs.read_checkpoint(j.work_dir, MODEL)
            self.assertEqual(saved["last"]["state"], "cancelled")
            self.assertTrue((j.work_dir / jobs.JOB_LOG).is_file())

    def test_failure_then_resume(self):
        """The importance step fails; started again, the job skips the conversion and finishes."""
        with tempfile.TemporaryDirectory() as out:
            opts = {"source": MODEL, "output_dir": out, "type": "Q4_K_M", "imatrix": True, "chunks": 8}
            real = jobs.tools.program
            broken = lambda settings, name: "/nonexistent/llama-imatrix" if name == "llama-imatrix" else real(settings, name)
            with mock.patch.object(jobs.tools, "program", side_effect=broken):
                j = jobs.Job(jobs.Options.from_dict(opts), modelinfo.inspect(MODEL), {})
                j.start()
                j.thread.join(300)
            self.assertEqual(j.state, "failed")
            self.assertEqual(jobs.read_checkpoint(j.work_dir, MODEL)["last"]["stage"], "imatrix")
            gguf = j.model_gguf
            self.assertTrue(gguf.is_file(), "the converted model was kept")
            before = gguf.stat().st_mtime_ns

            again = jobs.Job(jobs.Options.from_dict(opts), modelinfo.inspect(MODEL), {})
            self.assertEqual({s.key: s.state for s in again.stages}["convert"], "skipped")
            again.start()
            again.thread.join(300)
            snap = again.snapshot()
            self.assertEqual(snap["state"], "done", snap["error"])
            self.assertEqual(snap["resumed"], ["convert"])
            self.assertTrue(Path(snap["output"]["path"]).is_file())
            self.assertFalse(again.work_dir.exists(), "a finished job removes its working folder")
            self.assertGreater(before, 0)

    def test_pause_in_importance_then_resume(self):
        """Paused while measuring importance, the job carries on from the last saved piece, not from the start."""
        with tempfile.TemporaryDirectory() as out, \
                mock.patch.object(jobs, "PAUSED_FILE", Path(out) / "settings" / "paused.json"):
            opts = {"source": MODEL, "output_dir": out, "type": "Q4_K_M", "imatrix": True, "chunks": 48}
            j = jobs.Job(jobs.Options.from_dict(opts), modelinfo.inspect(MODEL), {})
            j.start()
            imx = next(s for s in j.stages if s.key == "imatrix")
            deadline = time.time() + 300
            while imx.done < jobs.PART_EVERY * 2 + 1 and j.thread.is_alive() and time.time() < deadline:
                time.sleep(0.05)
            j.pause()
            j.thread.join(60)
            self.assertEqual(j.state, "paused")
            self.assertEqual(imx.state, "paused")
            rec = jobs.read_paused()
            self.assertEqual(rec["stage"], "Measure importance")

            again = jobs.Job(jobs.Options.from_dict(rec["options"]), jobs.model_from_dict(rec["model"]), {})
            start = again._imatrix_part_from()
            self.assertGreaterEqual(start, jobs.PART_EVERY * 2)
            again.start()
            again.thread.join(300)
            snap = again.snapshot()
            self.assertEqual(snap["state"], "done", snap["error"])
            self.assertIn(f"Carrying on after piece {start} of 48.", snap["log"])
            self.assertTrue(Path(snap["output"]["path"]).is_file())
            self.assertIsNone(jobs.read_paused(), "a finished job forgets the pause")


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(os.environ.get("QUANTIZER_LLAMA_BIN") and os.environ.get("QUANTIZER_TEST_GGUF"),
                     "set QUANTIZER_LLAMA_BIN and QUANTIZER_TEST_GGUF to run the real llama-server")
class RealServerTest(unittest.TestCase):
    def test_load_count_and_stream(self):
        import threading as _t
        from quantizer.infer.runtime import Runtime
        rt = Runtime()
        settings = {"llama_bin": os.environ["QUANTIZER_LLAMA_BIN"], "ctx_size": "2048"}
        try:
            rt.ensure(os.environ["QUANTIZER_TEST_GGUF"], settings)
            self.assertEqual(rt.state, "ready")
            self.assertEqual(rt.n_ctx, 2048)
            body = {"messages": [{"role": "user", "content": "Hello"}], "max_tokens": 8}
            self.assertGreater(rt.count(body), 0)
            chunks = [c for c in rt.stream(body, _t.Event()) if c.get("choices")]
            pieces = [ch["delta"].get("content") for c in chunks for ch in c["choices"] if ch["delta"].get("content")]
            self.assertGreaterEqual(len(pieces), 2, "tokens arrive one by one")
        finally:
            rt.stop()
