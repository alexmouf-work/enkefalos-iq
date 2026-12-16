"""A real run with llama.cpp, when it is installed.

Set QUANTIZER_LLAMA_BIN, QUANTIZER_LLAMA_SRC and QUANTIZER_TEST_MODEL (a small safetensors model folder) to run it.
Skipped otherwise.
"""

import os
import tempfile
import time
import unittest
from pathlib import Path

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

    def test_cancel_removes_everything(self):
        with tempfile.TemporaryDirectory() as out:
            o = jobs.Options.from_dict({"source": MODEL, "output_dir": out, "type": "Q8_0", "imatrix": True,
                                        "chunks": 64})
            j = jobs.Job(o, modelinfo.inspect(MODEL), {})
            j.start()
            time.sleep(3)
            j.cancel()
            j.thread.join(60)
            self.assertEqual(j.state, "cancelled")
            self.assertEqual(list(Path(out).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
