# How fast the GGUF conversion can be

This note gives the speed limit of the "Convert to GGUF" step on one hard disk. It also shows how close the app's converter (`converter/fast_convert.py`) gets to that limit.

## The case

- Model: `huihui-ai/Huihui-Qwen3.6-35B-A3B-abliterated`, 26 safetensors files, 71.90 GB.
- The converter reads 71.01 GB of text-model weights. It does not read the vision weights.
- The converter writes a BF16 GGUF file of 71.1 GB.
- The disk: one hard disk. It reads or writes 70 to 100 MB/s in one long stream.
- The download and the GGUF file are on the same disk.
- llama.cpp's converter showed this: `Writing: 4% | 2.76G/71.1G [13:46<5:29:13, 3.46Mbyte/s]`. That is 5 h 43 min in total.

## The limit

A hard disk has one set of heads. It cannot read and write at the same time. Each byte that the converter reads, and each byte that it writes, uses the heads once.

The converter must read 71.01 GB and write 71.1 GB. That is 142.1 GB through the heads.

| Disk speed | Shortest possible time | Best speed-up on 5 h 43 min |
|---|---|---|
| 100 MB/s | 142.1 GB ÷ 100 MB/s = 1,421 s = 23.7 min | 14.5 times |
| 70 MB/s | 142.1 GB ÷ 70 MB/s = 2,030 s = 33.8 min | 10.1 times |

No converter can do better on this disk. All of the data must move, and the heads move it at 100 MB/s at most.

A 100-times speed-up needs the whole conversion in 3.4 min (206 s). That needs 142.1 GB ÷ 206 s = 690 MB/s through the heads, which is 7 times the disk's best speed. It is not possible on one hard disk.

## Other places for the files

| Where the files are | Shortest time | Best speed-up |
|---|---|---|
| Download and GGUF on the same hard disk | 23.7 to 33.8 min | 10 to 14.5 times |
| Download on the hard disk, GGUF on an SSD | 71.01 GB ÷ 70–100 MB/s = 11.8 to 16.9 min | 20 to 29 times |
| Both on an SSD | Limited by the processor (see below) | About 80 times |

With an SSD for the output, the hard disk only reads. The limit is then the read time of 71.01 GB.

With both on an SSD, the disks are no longer the limit. On the test computer (4 cores), the converter processed 243 to 294 MB/s. At 290 MB/s, 71.1 GB takes 4.1 min: 84 times faster than 5 h 43 min. So a speed-up of about 100 times is possible only when the model is on an SSD.

## Why llama.cpp's converter is slow here

1. **It maps the files into memory.** The converter gets each weight with `np.memmap` (`gguf-py/gguf/utility.py`, `LocalTensor.mmap_bytes`). The system then reads the weight in small pieces as the converter touches it.
2. **The reads and the writes mix.** Windows writes the output in the background while the converter reads the next weight. The heads go back and forth between the two places, and each move takes about 10 ms.
3. **The converter reads fused experts twice.** Each layer keeps its experts in one 1 GB tensor, `mlp.experts.gate_up_proj`. The converter splits it into the gate half and the up half. Each half reads every other 2 MB piece of the tensor.

With pieces of about 64 KB and a head move for each piece, a disk gives about 3 to 6 MB/s. The measured speed was 3.46 MB/s.

## What the app's converter changes

The app keeps llama.cpp's converter for everything that knows the model: names, splits and the tokenizer. It changes only how the bytes move:

1. **Large reads.** The converter reads each large weight with one call. It reads small weights in 64 MiB windows.
2. **A memory for a second use.** The converter keeps the last weights it read in memory. It uses an eighth of the RAM, from 1 to 4 GiB. The up half of a fused tensor then comes from memory, not from the disk.
3. **Reads and writes in turns.** Before each read, the converter pushes what it wrote to the disk (flush, then fsync). The disk does one long write, then one long read, and never both at once. The converter does this only on a hard disk: it asks Windows whether the disk has a seek penalty. On an SSD the pushes only cost time.

## The read plan on the real model

`converter/read_plan.py` makes this plan. It downloads only the 26 file headers, then runs the converter's own `Reader` with reads that it only counts.

- Read: 71.40 GB in 188 reads, 362 MiB on average. That is 0.5% more than the 71.01 GB needed: parts of some windows hold vision weights.
- 651 weights come from memory, not from the disk.
- The heads change place 73 times for reads. A push before each read gives at most about 190 more changes.

About 260 head moves at about 15 ms each add about 4 s. So the expected time on the same hard disk is:

- At 100 MB/s: (71.40 + 71.1) GB ÷ 100 MB/s + 4 s = 1,429 s = 23.8 min, which is 0.6% over the limit.
- At 70 MB/s: 2,040 s = 34.0 min, which is 0.5% over the limit.

These times are from a model of the disk, not from a measurement on a hard disk. The first real run on the hard disk will confirm them.

## How the result is checked

- `tests/test_fast_convert.py` converts one model three times: with llama.cpp's converter, and with the app's converter with and without pushes. The three files are the same, byte for byte.
- The same check passed on a small model with the real layout: fused experts, linear attention, a vision tower and 3 files. All 149 tensors matched (sha256 a815d4e3…).
- A 2.67 GB model of the same layout gave the processor speed. llama.cpp's converter took 14.1 s, and the app's converter took 15 s without pushes.
