# Quantizer

A local app that makes a large language model smaller. Point it at a model (a folder, a GGUF file or a
Hugging Face name), choose a size or a precision, and choose where the result goes. It shows the progress
of every step, the time so far and the time left.

It runs on your own computer and uses [llama.cpp](https://github.com/ggml-org/llama.cpp) to do the work.
It works with any model that llama.cpp can convert.
