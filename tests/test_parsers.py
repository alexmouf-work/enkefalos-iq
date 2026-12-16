"""The parsers read real output, saved from llama.cpp runs in tests/fixtures/."""

import re
import unittest
from pathlib import Path

from quantizer import parsers

FIX = Path(__file__).parent / "fixtures"


def segments(name: str, chunk: int = 37) -> list[str]:
    """Feed the file through SplitLines in small pieces, as a pipe would deliver it."""
    text = (FIX / name).read_text(encoding="utf-8", errors="replace")
    split = parsers.SplitLines()
    out = []
    for i in range(0, len(text), chunk):
        out += split.feed(text[i:i + chunk])
    return out + split.flush()


def run(parser: parsers.Parser, name: str) -> list[float]:
    seen = []
    for seg in segments(name):
        if parser.feed(seg):
            seen.append(parser.done)
    return seen


class ConvertTest(unittest.TestCase):
    def test_reads_tqdm_bytes(self):
        p = parsers.ConvertParser()
        seen = run(p, "convert.txt")
        self.assertTrue(seen)
        self.assertEqual(p.phase, "Writing")
        self.assertAlmostEqual(p.total, 165e6, delta=1e6)  # "165M" from tqdm
        self.assertEqual(p.done, p.total)
        self.assertEqual(seen, sorted(seen))

    def test_units(self):
        p = parsers.ConvertParser()
        p.feed("\rWriting:  45%|####5     | 1.23G/2.73G [00:05<00:06, 245Mbyte/s]")
        self.assertAlmostEqual(p.done, 1.23e9)
        self.assertAlmostEqual(p.total, 2.73e9)
        self.assertAlmostEqual(p.fraction, 1.23 / 2.73)


class ImatrixTest(unittest.TestCase):
    def test_counts_chunks(self):
        p = parsers.ImatrixParser()
        seen = run(p, "imatrix.txt")
        self.assertEqual(p.total, 20)
        self.assertEqual(p.done, 20)
        self.assertEqual(p.phase, "Measuring")
        self.assertEqual(seen, sorted(seen))

    def test_chunks_without_newline(self):
        # the tool prints [k]ppl, as each chunk ends, with no newline after it
        split = parsers.SplitLines()
        p = parsers.ImatrixParser()
        p.feed("compute_imatrix: computing over 8 chunks, n_ctx=512")
        for seg in split.feed("[1]9.1234,[2]8.9"):
            p.feed(seg)
        self.assertEqual(p.done, 1)
        for seg in split.feed("876,[3]8.7,"):
            p.feed(seg)
        self.assertEqual(p.done, 3)

    def test_comma_inside_a_line_waits_for_its_end(self):
        split = parsers.SplitLines()
        self.assertEqual(split.feed("[   3/  69] blk.0.x - [  256,"), [])
        self.assertEqual(split.feed("   1,  1,  1], type =   bf16,\n"), ["[   3/  69] blk.0.x - [  256,   1,  1,  1], type =   bf16,"])


class QuantizeTest(unittest.TestCase):
    def test_type_counts_weights(self):
        total = 82_513_920
        p = parsers.QuantizeParser(total)
        seen = run(p, "quantize_q4km.txt")
        self.assertEqual(p.tensors_total, 69)
        self.assertEqual(p.done, total)
        self.assertEqual(p.phase, "Writing")
        self.assertEqual(seen, sorted(seen))
        self.assertIsNotNone(p.quant_mib)

    def test_target_size_plans_then_writes(self):
        total = 82_513_920
        p = parsers.QuantizeParser(total, planning=True)
        phases = []
        for seg in segments("quantize_target.txt"):
            if p.feed(seg):
                phases.append((p.phase, p.done))
        self.assertEqual(p.total, 2 * total)
        self.assertEqual(p.done, 2 * total)
        names = [ph for ph, _ in phases]
        self.assertIn("Planning", names)
        self.assertIn("Writing", names)
        self.assertLess(names.index("Planning"), names.index("Writing"))
        dones = [d for _, d in phases]
        self.assertEqual(dones, sorted(dones))
        # planning ends near half way
        last_plan = max(d for ph, d in phases if ph == "Planning")
        self.assertGreater(last_plan, 0.4 * p.total)
        self.assertLessEqual(last_plan, 0.5 * p.total)

    def test_without_header_count_falls_back_to_tensors(self):
        p = parsers.QuantizeParser(None)
        p.feed("[   3/  10] blk.0.attn_q.weight - [  256,   256,     1,     1], type =   bf16, converting to q4_K")
        self.assertEqual((p.done, p.total), (2, 10))


class SplitTest(unittest.TestCase):
    def test_cr_and_lf(self):
        s = parsers.SplitLines()
        self.assertEqual(s.feed("a\rb\nc"), ["a", "b"])
        self.assertEqual(s.flush(), ["c"])

    def test_fixture_has_no_lost_text(self):
        text = (FIX / "convert.txt").read_text(encoding="utf-8", errors="replace")
        joined = "".join(segments("convert.txt"))
        self.assertEqual(joined, re.sub(r"[\r\n]", "", text))


if __name__ == "__main__":
    unittest.main()
