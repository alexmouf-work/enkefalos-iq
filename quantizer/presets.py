"""The precisions offered, with llama.cpp's own figures.

bpw: bits per weight on Llama-3.1-8B (llama.cpp tools/quantize/README.md).
ppl: perplexity increase on Llama-3-8B (llama.cpp tools/quantize/quantize.cpp), where llama.cpp gives one.
needs_imatrix: llama-quantize refuses these types without an importance matrix.
"""

from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class Preset:
    type: str
    bpw: float
    quality: str
    ppl: float | None = None
    needs_imatrix: bool = False


PRESETS = [
    Preset("Q8_0", 8.5008, "Near lossless", 0.0026),
    Preset("Q6_K", 6.5633, "Very close", 0.0217),
    Preset("Q5_K_M", 5.7036, "Close", 0.0569),
    Preset("Q4_K_M", 4.8944, "Good", 0.1754),
    Preset("IQ4_XS", 4.4597, "Good, smaller"),
    Preset("Q3_K_M", 3.9960, "Some loss", 0.6569),
    Preset("IQ3_XXS", 3.2548, "Some loss, smaller"),
    Preset("Q2_K", 3.1593, "Large loss", 3.5199),
    Preset("IQ2_XS", 2.5882, "Large loss, smallest", needs_imatrix=True),
]

BY_TYPE = {p.type: p for p in PRESETS}

# Bits per weight of the source formats, for size estimates.
SOURCE_BPW = {"F32": 32.0, "F16": 16.0, "BF16": 16.0, "Q8_0": 8.5}


def estimate_bytes(params: int, bpw: float) -> int:
    return int(params * bpw / 8)


def as_dicts(params: int | None) -> list[dict]:
    out = []
    for p in PRESETS:
        d = asdict(p)
        d["bytes"] = estimate_bytes(params, p.bpw) if params else None
        out.append(d)
    return out
