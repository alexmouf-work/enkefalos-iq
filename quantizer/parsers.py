"""Turn the text that llama.cpp's tools print into progress.

Each parser takes the tool's output one segment at a time (a segment ends at a newline or a carriage return)
and keeps `done` and `total` in the stage's unit, plus a `phase` name when a tool works in phases.
"""

from __future__ import annotations

import re

_UNITS = {"": 1, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}


def _num(value: str, unit: str = "") -> float:
    return float(value) * _UNITS.get(unit, 1)


class Parser:
    unit = "items"

    def __init__(self) -> None:
        self.done: float = 0
        self.total: float | None = None
        self.phase: str | None = None

    def feed(self, segment: str) -> bool:
        """Read one segment. Returns True when the progress changed."""
        raise NotImplementedError

    @property
    def fraction(self) -> float | None:
        if not self.total:
            return None
        return max(0.0, min(1.0, self.done / self.total))


class ConvertParser(Parser):
    """convert_hf_to_gguf.py: tqdm's 'Writing:  45%|...| 1.23G/2.73G [..]' in bytes."""

    unit = "bytes"
    _bar = re.compile(r"Writing:\s+\d+%\|[^|]*\|\s*([\d.]+)([kMGT]?)/([\d.]+)([kMGT]?)")

    def __init__(self) -> None:
        super().__init__()
        self.phase = "Reading"

    def feed(self, segment: str) -> bool:
        m = self._bar.search(segment)
        if m:
            self.phase = "Writing"
            self.done = _num(m.group(1), m.group(2))
            self.total = _num(m.group(3), m.group(4))
            return True
        if "Model successfully exported" in segment:
            if self.total:
                self.done = self.total
            return True
        return False


class ImatrixParser(Parser):
    """llama-imatrix: 'computing over N chunks', then '[k]ppl,' as each chunk is done."""

    unit = "chunks"
    _total = re.compile(r"computing over (\d+) chunks")
    _chunk = re.compile(r"\[(\d+)\][\d.]+(?:e[+-]?\d+)?,")

    def __init__(self, base: int = 0, total: int | None = None) -> None:
        super().__init__()
        self.phase = "Loading"
        self.base = base            # pieces measured by an earlier run that this one carries on from
        self.done = base
        if total:
            self.total = total

    def feed(self, segment: str) -> bool:
        changed = False
        m = self._total.search(segment)
        if m:
            self.total = self.base + int(m.group(1))
            self.phase = "Measuring"
            changed = True
        for m in self._chunk.finditer(segment):
            k = self.base + int(m.group(1))
            if k > self.done:
                self.done = k
                changed = True
        if "tokenizing the input" in segment:
            self.phase = "Reading text"
            changed = True
        return changed


class QuantizeParser(Parser):
    """llama-quantize, measured in weights (elements).

    With --target-size it first plans: one 'processing tensor NAME ( N elements)' line per tensor.
    Then it writes: '[ i/ N] NAME - [d0, d1, d2, d3], type = ...' at the start of each tensor.
    `total_elements` (from the GGUF header) lets both phases count in weights, so a large tensor counts for
    more than a small one.
    """

    unit = "weights"
    _plan = re.compile(r"processing tensor\s+(\S+)\s+\(\s*(\d+) elements\)")
    _plan_start = re.compile(r"computing tensor quantization mix")
    _tensor = re.compile(r"^\[\s*(\d+)/\s*(\d+)\]\s+(\S+)\s+-\s+\[([\d,\s]+)\]")
    _size = re.compile(r"quant size\s*=\s*([\d.]+) MiB")

    def __init__(self, total_elements: int | None = None, planning: bool = False) -> None:
        super().__init__()
        self.total_elements = total_elements
        self.planning = planning
        self.plan_done = 0
        self.plan_total = total_elements
        self.tensors_done = 0
        self.tensors_total: int | None = None
        self._current = 0
        self.written = 0
        self.quant_mib: float | None = None
        self.phase = "Planning" if planning else "Loading"
        self.total = (total_elements or 0) * (2 if planning else 1) or None

    def feed(self, segment: str) -> bool:
        line = segment.strip("\r")
        if self._plan_start.search(line):
            self.phase = "Planning"
            return True
        m = self._plan.search(line)
        if m:
            self.phase = "Planning"
            self.plan_done += int(m.group(2))
            self._sync()
            return True
        m = self._tensor.match(line.lstrip())
        if m:
            self.phase = "Writing"
            i, n = int(m.group(1)), int(m.group(2))
            dims = [int(d) for d in m.group(4).replace(" ", "").split(",") if d]
            elems = 1
            for d in dims:
                elems *= d
            self.written += self._current      # the tensor before this one is finished
            self._current = elems
            self.tensors_done = i - 1
            self.tensors_total = n
            self._sync()
            return True
        m = self._size.search(line)
        if m:
            self.quant_mib = float(m.group(1))
            self.written += self._current
            self._current = 0
            if self.tensors_total:
                self.tensors_done = self.tensors_total
            self._sync()
            return True
        return False

    def _sync(self) -> None:
        total = self.total_elements
        if not total:
            # no header count: fall back to tensors
            if self.tensors_total:
                self.total = self.tensors_total
                self.done = self.tensors_done
            return
        if self.planning:
            plan = min(self.plan_done, total)
            if self.phase == "Writing" or self.written:
                plan = total
            self.total = 2 * total
            self.done = plan + min(self.written, total)
        else:
            self.total = total
            self.done = min(self.written, total)


class SplitLines:
    """Cut a byte stream into segments at \\n and \\r, keeping the unfinished tail."""

    _chunks = re.compile(r"(?:\[\d+\][-+\d.eE]+,)+")

    def __init__(self) -> None:
        self._tail = ""

    def feed(self, text: str) -> list[str]:
        text = self._tail + text
        parts = re.split(r"[\r\n]", text)
        self._tail = parts.pop()
        # llama-imatrix prints "[k]ppl," per chunk with no newline: hand over the finished entries at once
        m = self._chunks.match(self._tail)
        if m:
            parts.append(m.group(0))
            self._tail = self._tail[m.end():]
        return [p for p in parts if p]

    def flush(self) -> list[str]:
        tail, self._tail = self._tail, ""
        return [tail] if tail else []
