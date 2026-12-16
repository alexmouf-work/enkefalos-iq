# Quantizer

A local app that makes a large language model smaller. Give it a model: a folder, a GGUF file or a Hugging Face name. Choose a precision or a target size, and choose the output folder. The app shows each step, the time so far and the time left.

The app runs on your computer. It uses [llama.cpp](https://github.com/ggml-org/llama.cpp) to do the work. It works with each model that llama.cpp can convert.

## What you need

- Python 3.10 or later.
- The llama.cpp programs `llama-quantize` and `llama-imatrix`.
- The llama.cpp source, for the converter `convert_hf_to_gguf.py`. You need it only for models that are not GGUF files.
- Free disk space: about two times the model size, for the working files.

## Set up on Windows 11

1. Install Python 3.12 from python.org. Select "Add python.exe to PATH".
2. Download the newest llama.cpp release from its GitHub releases page. With an NVIDIA card, get the file `llama-<build>-bin-win-cuda-<version>-x64.zip` and the matching `cudart-llama-bin-win-cuda-<version>-x64.zip`. Without one, get the `cpu-x64` file.
3. Put the contents of both zip files in one folder, for example `C:\llama.cpp\bin`.
4. Get the llama.cpp source of the same build:

```bash
git clone https://github.com/ggml-org/llama.cpp C:\llama.cpp\src
```

5. Install the packages:

```bash
pip install -r requirements.txt
```

```bash
pip install -r C:\llama.cpp\src\requirements.txt
```

6. Start the app:

```bash
python app.py
```

7. The app opens in your browser. Open Settings (the three dots). Set the programs folder and the source folder.

On macOS and Linux, the steps are the same. Use the llama.cpp release for your system, or build it from the source.

## Use it

1. **Model:** paste a path, or click Folder… or File…. For a Hugging Face model, type its name, for example `Qwen/Qwen3-8B`.
2. **Size:** choose a precision from the list, or give a target size in GB.
3. **Quality:** keep the importance matrix on. It improves the result at 4 bits and less. The built-in sample text is a mix of code and English.
4. **Output:** choose the folder for the result.
5. Click **Quantize**.

The app does these steps:

| Step | What it does |
|---|---|
| Download | Gets the model from Hugging Face. Only for Hugging Face names. |
| Convert to GGUF | Converts the model to a 16-bit GGUF file. Only for models that are not GGUF files. |
| Smaller copy to measure | Makes an 8-bit copy. Only when the model is too large for the memory. |
| Measure importance | Runs the sample text through the model to find the important weights. |
| Quantize | Writes the small model. |
| Clean up | Deletes the working files. |

The time left is a guess at the start. It improves when each program reports its speed.

## Files the app makes

- Settings and the log file: `~/.quantizer` (on Windows, `C:\Users\<you>\.quantizer`). Set `QUANTIZER_HOME` to use another folder.
- Working files: a folder `.quantizer-work-<id>` in the output folder. The app deletes it at the end, unless you turn on "Keep working files".

## Security

The app listens only on `127.0.0.1`. It refuses requests that name another host. It refuses changes that do not come from its own page. The page loads nothing from other sites.

## For developers

Run the tests:

```bash
python -m unittest discover -s tests -t .
```

The end-to-end tests run the real llama.cpp tools. To run them, set three variables:

- `QUANTIZER_LLAMA_BIN`: the programs folder.
- `QUANTIZER_LLAMA_SRC`: the source folder.
- `QUANTIZER_TEST_MODEL`: a small Hugging Face model folder.

To work on the interface without llama.cpp, start the app with `--demo`. It simulates each job.

The calibration text comes from an MIT-licensed dataset. See `calibration/SOURCE.md`.
