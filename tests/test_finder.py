"""Models already on the disk: saved jobs, model folders and GGUF files, and carrying on a saved job offline."""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from quantizer import finder, jobs


def safetensors(path: Path, n: int = 4) -> None:
    head = json.dumps({"w": {"dtype": "BF16", "shape": [n], "data_offsets": [0, 2 * n]}}).encode()
    path.write_bytes(struct.pack("<Q", len(head)) + head + b"\0" * (2 * n))


def model_dir(path: Path, shards=("model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors"),
              present=None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "config.json").write_text(json.dumps({"architectures": ["Qwen3_5MoeForConditionalGeneration"]}))
    (path / "model.safetensors.index.json").write_text(json.dumps({"weight_map": {f"t{i}": s for i, s in
                                                                                   enumerate(shards)}}))
    for s in (shards if present is None else present):
        safetensors(path / s)
    return path


class Find(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = "huihui-ai/Huihui-Qwen3.6-35B-A3B-abliterated"
        self.name = "Huihui-Qwen3.6-35B-A3B-abliterated"
        # as v0.1.2 left it: the download finished, the conversion was stopped
        self.work = jobs.work_dir_for(self.root, self.source, self.name)
        model_dir(self.work / "download")
        (self.work / jobs.CHECKPOINT).write_text(json.dumps({
            "source": self.source, "name": self.name, "updated": 100,
            "stages": {"download": {"done": True, "path": "download"}},
            "last": {"stage": "convert", "title": "Convert to GGUF", "state": "cancelled"}}))
        model_dir(self.root / "other-model")
        model_dir(self.root / "half", present=["model-00001-of-00002.safetensors"])
        (self.root / "small.gguf").write_bytes(b"GGUF" + b"\0" * 60)
        (self.root / "split-00001-of-00002.gguf").write_bytes(b"GGUF" + b"\0" * 10)
        model_dir(self.root / ".hidden" / "m")
        model_dir(self.root / ".quantizer-work-ad3090a2" / "download")     # v0.1.1: no saved progress

    def tearDown(self):
        self.tmp.cleanup()

    def test_finds_each_kind_saved_jobs_first(self):
        r = finder.find(self.root)
        self.assertTrue(r["complete"])
        by = {f["path"]: f for f in r["found"]}
        self.assertEqual(r["found"][0]["kind"], "saved")
        saved = by[str(self.work)]
        self.assertEqual((saved["source"], saved["downloaded"], saved["done"]), (self.source, True, ["download"]))
        self.assertEqual(saved["last"]["title"], "Convert to GGUF")
        self.assertTrue(by[str(self.root / "other-model")]["complete"])
        half = by[str(self.root / "half")]
        self.assertEqual((half["complete"], half["missing"]), (False, 1))
        self.assertEqual(by[str(self.root / "small.gguf")]["kind"], "gguf")
        self.assertFalse(by[str(self.root / "split-00001-of-00002.gguf")]["complete"])
        old = by[str(self.root / ".quantizer-work-ad3090a2" / "download")]
        self.assertEqual(old["kind"], "folder")
        self.assertNotIn(str(self.root / ".hidden" / "m"), by)
        self.assertNotIn(str(self.work / "download"), by, "a saved job's download is listed once, as the job")

    def test_limits_and_missing_folder(self):
        self.assertEqual(finder.find(self.root / "nope")["found"], [])
        r = finder.find(self.root, max_folders=2)
        self.assertFalse(r["complete"])

    def test_carry_on_without_asking_hugging_face(self):
        info = finder.saved_model(self.work, self.source)
        self.assertIsNotNone(info)
        self.assertEqual((info.kind, info.source, info.name), ("hf", self.source, self.name))
        self.assertEqual(info.params, 8)
        self.assertIsNone(finder.saved_model(self.work, "someone/else"))
        with mock.patch.object(jobs.system, "total_ram", return_value=10**12):
            j = jobs.Job(jobs.Options.from_dict({"source": self.source, "output_dir": str(self.root)}), info, {})
        self.assertEqual(j.work_dir, self.work, "the same model into the same folder finds the saved job")
        self.assertEqual({s.key: s.state for s in j.stages}["download"], "skipped")
        self.assertEqual(j.saved_summary()["next"], "Convert to GGUF")

    def test_saved_model_details_are_used_first(self):
        data = json.loads((self.work / jobs.CHECKPOINT).read_text())
        data["model"] = {"kind": "hf", "source": self.source, "name": self.name, "bytes": 71903645408,
                         "params": 35951822704, "precision": "BF16", "quantized": False}
        (self.work / jobs.CHECKPOINT).write_text(json.dumps(data))
        info = finder.saved_model(self.work, self.source)
        self.assertEqual((info.bytes, info.params), (71903645408, 35951822704))

    def test_a_job_saves_its_model(self):
        with mock.patch.object(jobs.system, "total_ram", return_value=10**12):
            info = finder.saved_model(self.work, self.source)
            j = jobs.Job(jobs.Options.from_dict({"source": self.source, "output_dir": str(self.root)}), info, {})
            j._checkpoint()
        saved = json.loads((self.work / jobs.CHECKPOINT).read_text())
        self.assertEqual(saved["model"]["source"], self.source)


if __name__ == "__main__":
    unittest.main()
