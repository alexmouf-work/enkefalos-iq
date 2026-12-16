"""The installer must carry every module llama.cpp's converter imports."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packaging"))
import fetch_llama as f  # noqa: E402

FILES = {
    "convert_hf_to_gguf.py": b"import sys\nimport torch\nimport gguf\nfrom conversion import base\n",
    "conversion/__init__.py": b"from conversion.base import Model\nimport helpers\n",
    "conversion/base.py": b"import numpy\n",
    "helpers.py": b"import json\n",
    "tools/server/thing.py": b"import conversion\n",
    "gguf-py/gguf/__init__.py": b"",
}


class ConverterKeep(unittest.TestCase):
    def test_follows_imports(self):
        keep = f.converter_keep(FILES)
        self.assertIn("conversion/", keep)
        self.assertIn("helpers.py", keep)          # imported by the package, not by the script
        self.assertNotIn("tools/", keep)
        for k in f.SRC_KEEP:
            self.assertIn(k, keep)

    def test_old_layout_needs_nothing_more(self):
        keep = f.converter_keep({"convert_hf_to_gguf.py": b"import torch\nimport gguf\n"})
        self.assertEqual(set(keep), set(f.SRC_KEEP))

    def test_missing_module_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d)
            (src / "convert_hf_to_gguf.py").write_text("import os\nimport torch\nfrom conversion import x\n")
            self.assertEqual(f.missing_modules(src), ["conversion"])
            (src / "conversion").mkdir()
            (src / "conversion" / "__init__.py").write_text("import newdep\n")
            self.assertEqual(f.missing_modules(src), ["newdep"])


if __name__ == "__main__":
    unittest.main()
