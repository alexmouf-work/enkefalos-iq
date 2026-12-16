"""Time estimates, and reading models without loading them."""

import json
import struct
import tempfile
import unittest
from pathlib import Path

from quantizer import jobs, modelinfo, presets, progress


class RateTest(unittest.TestCase):
    def test_rate_needs_a_few_seconds(self):
        m = progress.RateMeter()
        m.add(0, now=0.0)
        m.add(10, now=1.0)
        self.assertIsNone(m.rate(now=1.0))
        m.add(40, now=4.0)
        self.assertAlmostEqual(m.rate(now=4.0), 10.0)

    def test_window_forgets_old_speed(self):
        m = progress.RateMeter()
        for t in range(0, 30):
            m.add(t * 100, now=float(t))          # 100/s for 30 s
        for t in range(30, 60):
            m.add(2900 + (t - 29) * 10, now=float(t))  # then 10/s
        self.assertLess(m.rate(now=59.0), 20)

    def test_stage_left(self):
        self.assertAlmostEqual(progress.stage_left(25, 100, 5.0, None, 5), 15.0)
        self.assertAlmostEqual(progress.stage_left(25, 100, None, 40.0, 5), 30.0)
        self.assertAlmostEqual(progress.stage_left(0, 100, None, 40.0, 10), 30.0)

    def test_overall_is_time_weighted(self):
        rows = [{"state": "done"}, {"state": "running", "left": 30.0}, {"state": "waiting", "guess": 60.0}]
        frac, left = progress.overall(rows, 30.0)
        self.assertAlmostEqual(left, 90.0)
        self.assertAlmostEqual(frac, 0.25)
        frac, left = progress.overall([{"state": "done"}, {"state": "done"}], 10.0)
        self.assertEqual((frac, left), (1.0, 0.0))


def write_gguf(path: Path, tensors: list[tuple[str, list[int], int]], name: str = "tiny") -> None:
    """A minimal GGUF v3 header: one string key, then the tensor list."""
    def s(x: str) -> bytes:
        b = x.encode()
        return struct.pack("<Q", len(b)) + b
    out = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), 3)
    out += s("general.name") + struct.pack("<I", 8) + s(name)
    out += s("general.architecture") + struct.pack("<I", 8) + s("llama")
    out += s("tokenizer.ggml.tokens") + struct.pack("<IIQ", 9, 8, 3) + s("a") + s("b") + s("c")
    for n, dims, t in tensors:
        out += s(n) + struct.pack("<I", len(dims)) + b"".join(struct.pack("<Q", d) for d in dims)
        out += struct.pack("<IQ", t, 0)
    path.write_bytes(out + b"\0" * 64)


class InfoTest(unittest.TestCase):
    def test_gguf_full_precision(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "m-BF16.gguf"
            write_gguf(p, [("a", [256, 4096], 30), ("b", [256], 0)])
            info = modelinfo.inspect(str(p))
            self.assertEqual(info.kind, "gguf")
            self.assertEqual(info.params, 256 * 4096 + 256)
            self.assertEqual(info.precision, "BF16")
            self.assertFalse(info.quantized)
            self.assertEqual(info.architecture, "llama")

    def test_gguf_quantized_and_shards(self):
        with tempfile.TemporaryDirectory() as d:
            for i in (1, 2):
                write_gguf(Path(d) / f"m-0000{i}-of-00002.gguf", [(f"t{i}", [256, 256], 12)])
            info = modelinfo.inspect(str(Path(d) / "m-00001-of-00002.gguf"))
            self.assertEqual(info.files, 2)
            self.assertEqual(info.params, 2 * 256 * 256)
            self.assertTrue(info.quantized)
            self.assertEqual(info.precision, "Q4_K")
            self.assertEqual(info.name, "m")
            (Path(d) / "m-00002-of-00002.gguf").unlink()
            with self.assertRaises(modelinfo.InspectError):
                modelinfo.inspect(str(Path(d) / "m-00001-of-00002.gguf"))

    def test_safetensors_folder(self):
        with tempfile.TemporaryDirectory() as d:
            header = {"w": {"dtype": "BF16", "shape": [64, 32], "data_offsets": [0, 4096]},
                      "__metadata__": {"format": "pt"}}
            h = json.dumps(header).encode()
            (Path(d) / "model.safetensors").write_bytes(struct.pack("<Q", len(h)) + h + b"\0" * 4096)
            (Path(d) / "config.json").write_text(json.dumps({"architectures": ["LlamaForCausalLM"]}))
            info = modelinfo.inspect(d)
            self.assertEqual((info.kind, info.params, info.precision), ("safetensors", 64 * 32, "BF16"))
            self.assertEqual(info.architecture, "LlamaForCausalLM")

    def test_bad_sources(self):
        for src in ("", "/no/such/path/here", "not a name"):
            with self.assertRaises(modelinfo.InspectError):
                modelinfo.inspect(src)


class OptionsTest(unittest.TestCase):
    def info(self, kind="safetensors", params=8_000_000_000):
        return modelinfo.ModelInfo(kind, "/x", "m", params * 2, params, "BF16", False)

    def test_plan_for_folder(self):
        o = jobs.Options.from_dict({"source": "/x", "output_dir": "/tmp/o", "type": "q4_k_m"})
        j = jobs.Job(o, self.info(), {}, demo=True)
        self.assertEqual(o.type, "Q4_K_M")
        keys = [s.key for s in j.stages]
        self.assertEqual(keys[0], "convert")
        self.assertIn("imatrix", keys)
        self.assertEqual(keys[-2:], ["quantize", "finish"])

    def test_gguf_skips_convert(self):
        o = jobs.Options.from_dict({"source": "/x", "output_dir": "/tmp/o", "imatrix": False})
        j = jobs.Job(o, self.info("gguf"), {}, demo=True)
        self.assertEqual([s.key for s in j.stages], ["quantize", "finish"])

    def test_checks(self):
        o = jobs.Options.from_dict({"source": "/x", "output_dir": "/tmp/o", "type": "IQ2_XS", "imatrix": False})
        with self.assertRaises(jobs.JobError):
            jobs.Job(o, self.info(), {}, demo=True).check()
        o = jobs.Options.from_dict({"source": "/x", "output_dir": "/tmp/o", "mode": "size", "size_gb": 20})
        with self.assertRaises(jobs.JobError):   # 20 GB is not smaller than 8B weights at 16 bits
            jobs.Job(o, self.info(), {}, demo=True).check()

    def test_presets_estimate(self):
        d = {p["type"]: p["bytes"] for p in presets.as_dicts(8_000_000_000)}
        self.assertAlmostEqual(d["Q8_0"] / 1e9, 8.5, places=1)
        self.assertAlmostEqual(d["Q4_K_M"] / 1e9, 4.89, places=1)


if __name__ == "__main__":
    unittest.main()
