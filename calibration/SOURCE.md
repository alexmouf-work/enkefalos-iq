# Calibration text: source

`default.txt` is the sample text that Quantizer uses to measure the importance matrix when you choose no file of your own.

- **Source:** the [eaddario/imatrix-calibration](https://huggingface.co/datasets/eaddario/imatrix-calibration) dataset on Hugging Face.
- **Licence:** MIT, as the dataset card states.
- **Files used:** `code_micro` and `combined_en_micro`.
- **Method:** keep lines longer than 120 characters, shuffle them with seed 7, and alternate code and English lines.
- **Size:** 952 lines, 600,985 bytes. This gives more than 1,024 pieces of 512 tokens, which is the largest amount the app asks for.
