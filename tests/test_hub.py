"""Infer: GGUF models from Hugging Face. Grouping and fit offline; a real download with EIQ_NET=1."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from quantizer.infer import hub


class Choices(unittest.TestCase):
    def test_groups_split_files_and_skips_helpers(self):
        sib = [("big/Model-Q4_K_M-00001-of-00002.gguf", 10), ("big/Model-Q4_K_M-00002-of-00002.gguf", 5),
               ("Model-Q6_K.gguf", 20), ("mmproj-BF16.gguf", 1), ("mtp-Model-Q8_0.gguf", 1),
               ("Model.imatrix.gguf", 1), ("README.md", 1), ("half/X-Q8_0-00001-of-00003.gguf", 7)]
        ch = {c["name"]: c for c in hub.choices(sib)}
        self.assertEqual(set(ch), {"Model-Q4_K_M", "Model-Q6_K", "X-Q8_0"})
        q4 = ch["Model-Q4_K_M"]
        self.assertEqual((q4["bytes"], q4["parts"], q4["complete"], q4["quant"], q4["folder"]),
                         (15, 2, True, "Q4_K_M", "big"))
        self.assertFalse(ch["X-Q8_0"]["complete"])
        self.assertEqual([c["name"] for c in hub.choices(sib)], ["X-Q8_0", "Model-Q4_K_M", "Model-Q6_K"])

    def test_quant_names(self):
        names = {"gemma-4-12b-heretic-Q6_K.gguf": "Q6_K", "a/UD-Q4_K_M/Qwen4-UD-Q4_K_M-00001-of-00002.gguf": "UD-Q4_K_M",
                 "Huihui-Qwen3.5-9B-abliterated.IQ4_XS.gguf": "IQ4_XS", "x-bf16.gguf": "BF16", "y-MXFP4.gguf": "MXFP4"}
        for n, q in names.items():
            self.assertEqual(hub.quant_of(n), q, n)

    def test_fit(self):
        G = 1e9
        self.assertEqual(hub.fit(9.8 * G, 12 * G, 32 * G), "gpu")          # Gemma 4 12B Q6_K on a 12 GB card
        self.assertEqual(hub.fit(14.4 * G, 12 * G, 32 * G), "split")       # Qwen3.8 27B IQ4_XS
        self.assertEqual(hub.fit(38 * G, 12 * G, 32 * G), "too_big")
        self.assertEqual(hub.fit(5 * G, None, 32 * G), "cpu")

    def test_names_and_urls(self):
        with mock.patch.object(hub, "_api", side_effect=AssertionError("no network for a bad name")):
            with self.assertRaises(hub.HubError):
                hub.files("not a name")

    def test_a_slow_answer_does_not_hang_the_page(self):
        with mock.patch.object(hub, "WAIT", 0.3), \
                mock.patch.object(hub, "_api", return_value=mock.Mock(list_models=lambda **k: time.sleep(3) or [])):
            start = time.time()
            with self.assertRaises(hub.HubError):
                hub.search("anything")
            self.assertLess(time.time() - start, 2)

    def test_lookup_tables_are_left_out_of_the_fit(self):
        import struct

        def gguf(tensors):  # (name, offset): a header with no metadata, as in a later part of a split file
            b = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), 0)
            for name, off in tensors:
                b += struct.pack("<Q", len(name)) + name.encode() + struct.pack("<I", 1) + struct.pack("<Q", 8)
                b += struct.pack("<IQ", 20, off)
            return b
        head = gguf([("per_layer_token_embd.weight", 0)])
        start = (len(head) + 31) // 32 * 32
        self.assertEqual(hub.gguf_tensor_bytes(head, start + 11_520_000_000), {"per_layer_token_embd.weight": 11_520_000_000})
        two = gguf([("a.weight", 0), ("b.weight", 4096)])
        start = (len(two) + 31) // 32 * 32
        self.assertEqual(hub.gguf_tensor_bytes(two, start + 5000), {"a.weight": 4096, "b.weight": 904})
        with self.assertRaises(ValueError):
            hub.gguf_tensor_bytes(two[:20], 10**9)                      # header cut short: unknown, not a guess
        gib = 1024 ** 3
        # Qwen4-35B-A3B UD-Q4_K_XL on a 12 GiB card with 31 GiB of memory: 36.2 GB, 11.5 GB of it a lookup table
        self.assertEqual(hub.fit(36_240_000_000, 12 * gib, 31 * gib), "too_big")
        self.assertEqual(hub.fit(36_240_000_000, 12 * gib, 31 * gib, lookup=11_520_000_000), "split")

    def test_flatten_and_skip_finished(self):
        with tempfile.TemporaryDirectory() as d:
            dl = hub.Download()
            dl.folder = Path(d)
            dl.files = ["a/b/M-00001-of-00002.gguf", "a/b/M-00002-of-00002.gguf"]
            for f in dl.files:
                (dl.folder / f).parent.mkdir(parents=True, exist_ok=True)
                (dl.folder / f).write_bytes(b"x" * 5)
            (dl.folder / ".cache" / "huggingface").mkdir(parents=True)
            first = dl._flatten()
            self.assertEqual(first.name, "M-00001-of-00002.gguf")
            self.assertTrue((dl.folder / "M-00002-of-00002.gguf").is_file())
            self.assertFalse((dl.folder / "a").exists(), "empty subfolders are removed")
            self.assertFalse((dl.folder / ".cache").exists(), "download notes are removed")
            self.assertTrue(hub._complete(dl.folder, dl.files[0], 5))
            self.assertFalse(hub._complete(dl.folder, dl.files[0], 6))


    def test_progress_counts_part_files_with_either_name(self):
        name = "Qwen3.8-27B-Uncensored-Heretic-v3-UD-IQ3_XXS.gguf"
        etag = "6b87954f6d3ad5187cee1c134703ff39ba093cb65f6883c0643814dce570ee14"
        # The name huggingface_hub 2.7 gave this file's part on a real download
        self.assertEqual(hub.part_prefixes(name)[1], "-P7Pp5Ue-QIjiBgfjId766svLaE=.")
        with tempfile.TemporaryDirectory() as d:
            dl = hub.Download()
            dl.folder, dl.files = Path(d), [name]
            cache = dl.folder / ".cache" / "huggingface" / "download"
            cache.mkdir(parents=True)
            (cache / f"-P7Pp5Ue-QIjiBgfjId766svLaE=.{etag}.0f9ff4b6.incomplete").write_bytes(b"x" * 7)
            (cache / f"{name}.lock").write_bytes(b"")
            (cache / f"other.gguf.{etag}.incomplete").write_bytes(b"x" * 100)   # another file: not counted
            self.assertEqual(dl._bytes_now(), 7)
            (cache / f"{name}.{etag}.incomplete").write_bytes(b"x" * 3)        # the older name
            self.assertEqual(dl._bytes_now(), 10)

    def test_part_file_names_match_the_library(self):
        try:
            from huggingface_hub._local_folder import get_local_download_paths
        except ImportError:
            self.skipTest("huggingface_hub is not here")
        with tempfile.TemporaryDirectory() as d:
            for f in ["M.gguf", "UD-Q4_K_XL/M-00001-of-00002.gguf"]:
                got = get_local_download_paths(Path(d), f).incomplete_path("e").name
                self.assertTrue(any(got.startswith(p) for p in hub.part_prefixes(Path(f).name)), got)

@unittest.skipUnless(os.environ.get("EIQ_NET") == "1", "set EIQ_NET=1 to download from Hugging Face")
class RealDownload(unittest.TestCase):
    def run_download(self, repo, key, folder):
        listing = hub.files(repo)
        choice = next(c for c in listing["choices"] if c["key"] == key)
        dl = hub.Download()
        dl.start(listing["repo"], choice, folder, None)
        end = time.time() + 300
        while dl.snapshot()["state"] == "downloading" and time.time() < end:
            time.sleep(0.5)
        snap = dl.snapshot()
        self.assertEqual(snap["state"], "done", snap["error"])
        self.assertEqual(snap["done"], choice["bytes"])
        return snap, choice

    def test_one_file_then_a_split_file_from_a_subfolder(self):
        from quantizer.infer import models
        with tempfile.TemporaryDirectory() as d:
            snap, _ = self.run_download("aladar/tiny-random-LlamaForCausalLM-GGUF", "tiny-random-LlamaForCausalLM.gguf", d)
            self.assertTrue(Path(snap["path"]).is_file())
            snap, choice = self.run_download("ggml-org/models-moved", "tinyllamas/split/stories15M", d)
            self.assertEqual(Path(snap["path"]).name, "stories15M-00001-of-00003.gguf")
            self.assertEqual(Path(snap["path"]).parent, Path(d) / "models-moved")
            found = {m["file"]: m for m in models.scan([d])}
            self.assertIn("stories15M-00001-of-00003.gguf", found)
            self.assertEqual(found["stories15M-00001-of-00003.gguf"]["parts"], 3)
            self.assertIn("tiny-random-LlamaForCausalLM.gguf", found)

    def test_search(self):
        r = hub.search("tiny-random-LlamaForCausalLM-GGUF")
        self.assertTrue(any(x["repo"] == "aladar/tiny-random-LlamaForCausalLM-GGUF" for x in r))


if __name__ == "__main__":
    unittest.main()
