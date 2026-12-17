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


def imatrix_part(path: Path, chunks: int) -> None:
    """A GGUF header with imatrix.chunk_count, as llama-imatrix writes."""
    import struct

    def s(x: str) -> bytes:
        b = x.encode()
        return struct.pack("<Q", len(b)) + b
    path.write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + s("imatrix.chunk_count") + struct.pack("<II", 4, chunks))


class Pause(Base):
    def setUp(self):
        super().setUp()
        self.paused = mock.patch.object(jobs, "PAUSED_FILE", self.out / "settings" / "paused.json")
        self.paused.start()

    def tearDown(self):
        self.paused.stop()
        super().tearDown()

    def run_until_paused(self, j, at="convert"):
        """Run the job with fake stages; pause it while stage `at` runs."""
        started = __import__("threading").Event()

        def fake(stage):
            if stage.key == at:
                started.set()
                j.cancelled.wait(5)
                return
            if stage.key == "download":
                (j.work_dir / "download").mkdir(exist_ok=True)
                j._downloaded = j.work_dir / "download"
        with mock.patch.object(jobs.Job, "_stage_download", lambda self, st: fake(st)), \
                mock.patch.object(jobs.Job, "_stage_convert", lambda self, st: fake(st)):
            j.start()
            self.assertTrue(started.wait(5))
            j.pause()
            j.wait(5)

    def test_pause_keeps_progress_and_writes_the_record(self):
        j = self.job(type="Q4_K_M")
        self.run_until_paused(j)
        self.assertEqual(j.state, "paused")
        states = {s.key: s.state for s in j.stages}
        self.assertEqual((states["download"], states["convert"], states["imatrix"]), ("done", "paused", "waiting"))
        rec = jobs.read_paused()
        self.assertEqual(rec["work_dir"], str(j.work_dir))
        self.assertEqual(rec["stage"], "Convert to GGUF")
        self.assertEqual(rec["options"]["type"], "Q4_K_M")
        self.assertEqual(jobs.model_from_dict(rec["model"]), j.info)
        self.assertEqual(jobs.read_checkpoint(j.work_dir, j.options.source)["last"]["state"], "paused")
        self.assertTrue((j.work_dir / "download").is_dir(), "the download is kept")
        self.assertEqual(j.snapshot()["state"], "paused")

    def test_cancel_writes_no_record(self):
        j = self.job()
        with mock.patch.object(jobs.Job, "pause", jobs.Job.cancel):
            self.run_until_paused(j)
        self.assertEqual(j.state, "cancelled")
        self.assertIsNone(jobs.read_paused())

    def test_record_goes_when_the_folder_goes(self):
        j = self.job()
        self.run_until_paused(j)
        self.assertIsNotNone(jobs.read_paused())
        import shutil
        shutil.rmtree(j.work_dir)
        self.assertIsNone(jobs.read_paused())
        self.assertFalse(jobs.PAUSED_FILE.exists())

    def test_clear_only_for_its_own_folder(self):
        j = self.job()
        self.run_until_paused(j)
        jobs.clear_paused(self.out / "other")
        self.assertIsNotNone(jobs.read_paused())
        jobs.clear_paused(j.work_dir)
        self.assertIsNone(jobs.read_paused())


class ImatrixPart(Base):
    def test_carries_on_from_the_saved_part(self):
        j = self.job(chunks=64)
        j.work_dir.mkdir(parents=True)
        imatrix_part(j.work_dir / jobs.IMATRIX_PART, 20)
        j.saved["partial"] = {"imatrix": {"chunks": 64, "calibration": "", "measured_on": "model"}}
        self.assertEqual(j._imatrix_part_from(), 20)

    def test_starts_again_for_another_measurement_or_a_bad_file(self):
        j = self.job(chunks=64)
        j.work_dir.mkdir(parents=True)
        part = j.work_dir / jobs.IMATRIX_PART
        imatrix_part(part, 20)
        j.saved["partial"] = {"imatrix": {"chunks": 32, "calibration": "", "measured_on": "model"}}
        self.assertEqual(j._imatrix_part_from(), 0)
        j.saved["partial"]["imatrix"]["chunks"] = 64
        imatrix_part(part, 64)                      # already complete: nothing to carry on
        self.assertEqual(j._imatrix_part_from(), 0)
        part.write_bytes(b"GGUF\x03")               # cut short while it was written
        self.assertEqual(j._imatrix_part_from(), 0)

    def test_parser_counts_from_the_base(self):
        from quantizer import parsers
        p = parsers.ImatrixParser(base=20, total=64)
        self.assertEqual((p.done, p.total), (20, 64))
        p.feed("compute_imatrix: computing over 44 chunks, n_ctx=512")
        p.feed("[1]5.12,[2]5.10,")
        self.assertEqual((p.done, p.total), (22, 64))
