"""A stopped job keeps what it finished; the same job started again carries on from there."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from quantizer import jobs, modelinfo


def info(kind="hf", params=1_000_000, name="tiny"):
    return modelinfo.ModelInfo(kind, "org/tiny" if kind == "hf" else "/m/tiny", name, 2_000_000, params, "BF16", False)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self.ram = mock.patch.object(jobs.system, "total_ram", return_value=10**12)   # no measuring copy
        self.ram.start()

    def tearDown(self):
        self.ram.stop()
        self.tmp.cleanup()

    def job(self, **opts):
        i = info()
        o = jobs.Options.from_dict({"source": i.source, "output_dir": str(self.out), **opts})
        return jobs.Job(o, i, {})

    def save(self, job, stages, last=None):
        job.work_dir.mkdir(parents=True, exist_ok=True)
        data = {"source": job.options.source, "stages": stages}
        if last:
            data["last"] = last
        (job.work_dir / jobs.CHECKPOINT).write_text(json.dumps(data))


class WorkFolder(Base):
    def test_same_model_same_folder(self):
        a, b = self.job(), self.job(type="Q5_K_M")
        self.assertEqual(a.work_dir, b.work_dir)
        self.assertTrue(a.work_dir.name.startswith(".enkefalos-work-tiny-"))
        self.assertNotEqual(jobs.work_dir_for(self.out, "org/other", "tiny"), a.work_dir)

    def test_nothing_saved(self):
        j = self.job()
        self.assertEqual([s.state for s in j.stages], ["waiting"] * len(j.stages))
        self.assertIsNone(j.saved_summary())


class Resume(Base):
    def test_converted_model_skips_download_and_convert(self):
        j = self.job()
        gguf = j.work_dir / "tiny-BF16.gguf"
        j.work_dir.mkdir(parents=True)
        gguf.write_bytes(b"x" * 100)
        self.save(j, {"download": {"done": True, "path": "download"},
                      "convert": {"done": True, "path": gguf.name, "bytes": 100, "elements": 1_000_000}},
                  last={"stage": "imatrix", "title": "Measure importance", "state": "failed"})
        j = self.job()                                   # the download folder is gone: convert stands in for it
        states = {s.key: s.state for s in j.stages}
        self.assertEqual((states["download"], states["convert"], states["imatrix"]), ("skipped", "skipped", "waiting"))
        self.assertEqual(j.model_gguf, gguf)
        s = j.saved_summary()
        self.assertEqual(s["next"], "Measure importance")
        self.assertEqual(s["last"]["state"], "failed")

    def test_changed_file_is_not_trusted(self):
        j = self.job()
        j.work_dir.mkdir(parents=True)
        (j.work_dir / "tiny-BF16.gguf").write_bytes(b"x" * 99)
        self.save(j, {"convert": {"done": True, "path": "tiny-BF16.gguf", "bytes": 100}})
        self.assertEqual({s.key: s.state for s in self.job().stages}["convert"], "waiting")

    def test_imatrix_reused_only_for_the_same_measurement(self):
        j = self.job(chunks=64)
        j.work_dir.mkdir(parents=True)
        (j.work_dir / "tiny-BF16.gguf").write_bytes(b"x" * 10)
        (j.work_dir / "imatrix.gguf").write_bytes(b"y" * 5)
        self.save(j, {"convert": {"done": True, "path": "tiny-BF16.gguf", "bytes": 10},
                      "imatrix": {"done": True, "path": "imatrix.gguf", "bytes": 5, "chunks": 64,
                                  "calibration": "", "measured_on": "model"}})
        self.assertEqual({s.key: s.state for s in self.job(chunks=64).stages}["imatrix"], "skipped")
        self.assertEqual({s.key: s.state for s in self.job(chunks=128).stages}["imatrix"], "waiting")

    def test_partial_download_is_counted_as_on_disk(self):
        j = self.job()
        (j.work_dir / "download").mkdir(parents=True)
        (j.work_dir / "download" / "part.safetensors").write_bytes(b"z" * 500_000)
        self.save(j, {}, last={"stage": "download", "title": "Download", "state": "running"})
        j2 = self.job()
        self.assertEqual({s.key: s.state for s in j2.stages}["download"], "waiting")   # snapshot_download resumes
        full = self.job()
        full.work_dir = self.out / "elsewhere"
        self.assertEqual(full.needed_bytes() - j2.needed_bytes(), 500_000)
        self.assertEqual(j2.saved_summary()["last"]["state"], "running")

    def test_another_source_in_the_folder_is_ignored(self):
        j = self.job()
        j.work_dir.mkdir(parents=True)
        (j.work_dir / jobs.CHECKPOINT).write_text(json.dumps({"source": "org/else", "stages": {"download": {"done": True, "path": "download"}}}))
        self.assertEqual(jobs.read_checkpoint(j.work_dir, "org/tiny"), {})


if __name__ == "__main__":
    unittest.main()
