"""converter/fast_convert.py: large reads give the same bytes; with llama.cpp present, the same GGUF as stock."""

import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import numpy as np
except ImportError:  # the app itself does not need numpy; only the converter's Python has it
    np = None

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "converter"))
import fast_convert as fc  # noqa: E402


@unittest.skipIf(np is None, "numpy is not installed")
class ReaderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "data.bin"
        rng = np.random.default_rng(1)
        self.data = rng.integers(0, 256, 5000, dtype=np.uint8)
        self.path.write_bytes(self.data.tobytes())

    def tearDown(self):
        for f in getattr(self, "reader", fc.Reader(1)).files.values():
            f.close()
        self.tmp.cleanup()

    def test_every_range_is_right(self):
        self.reader = r = fc.Reader(budget=2000, window=256)
        ranges = [(0, 10), (250, 20), (256, 256), (700, 1500), (10, 300), (4990, 10), (0, 5000), (1000, 1)]
        for off, size in ranges:
            got = r.bytes(self.path, off, size)
            self.assertTrue(np.array_equal(got, self.data[off:off + size]), (off, size))

    def test_a_large_read_reuses_a_window(self):
        self.reader = r = fc.Reader(budget=10_000, window=256)
        r.bytes(self.path, 10, 5)                   # reads the window 0..256
        before = fc.STATS["read_bytes"]
        got = r.bytes(self.path, 100, 1000)         # 100..256 comes from memory
        self.assertTrue(np.array_equal(got, self.data[100:1100]))
        self.assertEqual(fc.STATS["read_bytes"] - before, 1100 - 256)

    def test_second_use_is_from_memory_and_copies_are_separate(self):
        self.reader = r = fc.Reader(budget=10_000, window=256)
        a = r.bytes(self.path, 0, 3000)
        before = fc.STATS["read_calls"]
        b = r.bytes(self.path, 0, 3000)
        self.assertEqual(fc.STATS["read_calls"], before)
        a[:] = 0                                     # the converter may change what it gets
        self.assertTrue(np.array_equal(b, self.data[:3000]))
        self.assertTrue(np.array_equal(r.bytes(self.path, 0, 3000), self.data[:3000]))

    def test_memory_stays_in_budget(self):
        self.reader = r = fc.Reader(budget=1000, window=256)
        for off in range(0, 4800, 300):
            r.bytes(self.path, off, 200)
        self.assertLessEqual(r.kept_bytes, 1000)

    def test_pending_writes_go_out_before_a_read(self):
        order = []
        out = fc.Output()
        with open(Path(self.tmp.name) / "out.bin", "wb") as fp:
            fp.write(b"x" * 100)
            out.wrote(fp, 100)
            out.push = (lambda push=out.push: (order.append("push"), push()))
            self.reader = r = fc.Reader(budget=1000, window=256, before_read=lambda: out.push())
            r.bytes(self.path, 0, 10)
        self.assertEqual(order, ["push"])
        self.assertEqual(out.pending, 0)

    def test_no_push_when_off(self):
        out = fc.Output(enabled=False)
        with open(Path(self.tmp.name) / "out.bin", "wb") as fp:
            out.wrote(fp, 10)
            out.push()
        self.assertEqual(out.pending, 10)

    def test_disk_kind_and_outfile(self):
        self.assertIn(fc.spins(Path(self.tmp.name)), (True, False, None))
        self.assertEqual(fc._outfile(["m", "--outtype", "bf16", "--outfile", "o/x.gguf"]), Path("o/x.gguf"))
        self.assertEqual(fc._outfile(["m", "--outfile=o/y.gguf"]), Path("o/y.gguf"))
        self.assertIsNone(fc._outfile(["m"]))


SRC = os.environ.get("QUANTIZER_LLAMA_SRC")
PY = os.environ.get("QUANTIZER_CONVERTER_PYTHON")
MODEL = os.environ.get("QUANTIZER_TEST_MODEL")


@unittest.skipUnless(SRC and PY and MODEL, "set QUANTIZER_LLAMA_SRC, QUANTIZER_CONVERTER_PYTHON, QUANTIZER_TEST_MODEL")
class SameAsStockTest(unittest.TestCase):
    def convert(self, out: Path, fast: bool, **env) -> str:
        conv = str(Path(SRC) / "convert_hf_to_gguf.py")
        cmd = [PY] + ([str(ROOT / "converter" / "fast_convert.py")] if fast else []) + [
            conv, MODEL, "--outtype", "bf16", "--outfile", str(out)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900, env={**os.environ, **env})
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        return r.stdout + r.stderr

    def test_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as d:
            stock, fast, fast_ssd = Path(d) / "stock.gguf", Path(d) / "fast.gguf", Path(d) / "fast2.gguf"
            self.convert(stock, False)
            log = self.convert(fast, True, EIQ_PUSH="1")
            self.assertIn("large reads", log)
            self.convert(fast_ssd, True, EIQ_PUSH="0")
            h = [hashlib.sha256(p.read_bytes()).hexdigest() for p in (stock, fast, fast_ssd)]
            self.assertEqual(h[0], h[1])
            self.assertEqual(h[0], h[2])


if __name__ == "__main__":
    unittest.main()
