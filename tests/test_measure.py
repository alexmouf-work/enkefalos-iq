"""The importance step must load on a small graphics card."""

import collections
import unittest
from unittest import mock

from quantizer import jobs, system

GB = 10**9


class MeasureType(unittest.TestCase):
    def test_36b_on_12gb_card_and_32gb_ram(self):
        memory = int(32 * 2**30 * 0.75 + 12 * 2**30 * 0.85)     # what model_memory gives on the principal's PC
        self.assertEqual(jobs.measure_type(35_951_822_704, memory), "Q6_K")

    def test_small_model_keeps_q8(self):
        self.assertEqual(jobs.measure_type(8 * GB, 30 * GB), "Q8_0")

    def test_huge_model_gets_the_smallest(self):
        self.assertEqual(jobs.measure_type(200 * GB, 30 * GB), "Q4_K_M")

    def test_unknown_memory_keeps_q8(self):
        self.assertEqual(jobs.measure_type(36 * GB, None), "Q8_0")


class ModelMemory(unittest.TestCase):
    def test_ram_and_card(self):
        with mock.patch.object(system, "total_ram", return_value=32 * GB), \
             mock.patch.object(system, "total_vram", return_value=12 * GB):
            self.assertEqual(system.model_memory(), int(32 * GB * 0.75 + 12 * GB * 0.85))

    def test_no_card(self):
        with mock.patch.object(system, "total_ram", return_value=32 * GB), \
             mock.patch.object(system, "total_vram", return_value=None):
            self.assertEqual(system.model_memory(), 24 * GB)


class Why(unittest.TestCase):
    def test_finds_the_cause(self):
        tail = collections.deque(["load_tensors: loading", "ggml_backend_cuda_buffer_type_alloc_buffer: allocating 37000 MiB on device 0: cudaMalloc failed: out of memory",
                                  "llama_model_load: error loading model", "E llama_model_load_from_file_impl: failed to load model",
                                  "E common_init_: failed to load model 'x.gguf'", "E main : failed to init"])
        self.assertIn("cudaMalloc failed", jobs.why(tail)[0])

    def test_falls_back_to_last_lines(self):
        self.assertEqual(jobs.why(["a", "b", "c", "d"]), ["b", "c", "d"])


class NoForcedGpuLayers(unittest.TestCase):
    def test_imatrix_command_leaves_layers_to_llama_cpp(self):
        src = open(jobs.__file__, encoding="utf-8").read()
        self.assertNotIn('"-ngl"', src)


if __name__ == "__main__":
    unittest.main()
