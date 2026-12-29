# Enkefalos IQ

Enkefalos IQ (Inference Quantizer) runs AI models on your own computer. It does three things:

- **Infer:** chat and code with a model. The model can work in a workspace by itself: it reads files, edits them and runs commands. It has memory, projects, web access and compaction.
- **Quantize:** make a model smaller. The app shows each step, the time so far and the time left.
- **Create:** make images, and make videos from images.

The app uses [llama.cpp](https://github.com/ggml-org/llama.cpp) for language models and [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) for images and videos. Nothing leaves your computer, except the web pages and searches that the model asks for and the models that you download.

## Install on Windows

1. Download `Enkefalos-IQ-Setup.exe`. It is about the size of llama.cpp with its CUDA libraries.
2. Open it. The installer is not signed yet, so Windows may show "Windows protected your PC". Click **More info**, then **Run anyway**.
3. Follow the installer. It installs for you only and needs no administrator rights.
4. Open **Enkefalos IQ** from the Start menu. It opens in its own window.

The installer includes llama.cpp and stable-diffusion.cpp, in their builds for NVIDIA cards. Without an NVIDIA card, llama.cpp uses the processor. Create needs an NVIDIA card and its driver; on another computer, set a CPU build of stable-diffusion.cpp in Create Settings (very slow). Infer works at once: open Settings and set your models folder. Create works when you download a model set on its page.

Quantize works at once on GGUF files. To convert Hugging Face models, open Settings on the Quantize page and click **Set up converter**. This needs Python 3.10 or later from python.org, and downloads about 1 GB.

To remove the app, use **Settings → Apps → Installed apps** in Windows. Your chats and settings stay in `C:\Users\<you>\.enkefalos-iq`.

## Run from the source

### What you need

- Python 3.10 or later.
- The llama.cpp programs `llama-server`, `llama-quantize` and `llama-imatrix`.
- For Quantize only: the llama.cpp source, for the converter `convert_hf_to_gguf.py`.
- Git, to get the app and to clone workspaces. On Windows, install Git for Windows.

### Set up on Windows 11

1. Install Python 3.12 from python.org. Select "Add python.exe to PATH".
2. Install Git for Windows. Then get Enkefalos IQ. The repository is private, so Git asks you to sign in to GitHub:

```bash
git clone -b development https://github.com/alexmouf-work/enkefalos-iq C:\enkefalos-iq
```

3. Download the newest llama.cpp release from its GitHub releases page. With an NVIDIA card, get the file `llama-<build>-bin-win-cuda-<version>-x64.zip` and the matching `cudart-llama-bin-win-cuda-<version>-x64.zip`. Without one, get the `cpu-x64` file.
4. Put the contents of both zip files in one folder, for example `C:\llama.cpp\bin`.
5. Get the llama.cpp source of the same build:

```bash
git clone https://github.com/ggml-org/llama.cpp C:\llama.cpp\src
```

6. Install the packages:

```bash
pip install -r C:\enkefalos-iq\requirements.txt
```

```bash
pip install -r C:\llama.cpp\src\requirements.txt
```

7. Start the app. Keep the terminal window open while you use it. To stop the app, press Ctrl+C in that window:

```bash
python C:\enkefalos-iq\app.py
```

8. The app opens in your browser at `http://127.0.0.1:8765`. Choose **INFER** or **QUANTIZE**.
9. Open Settings (the three dots). Set the llama.cpp programs folder. For Infer, also set your models folder.

On macOS and Linux, the steps are the same. Use the llama.cpp release for your system, or build it from the source.

## Infer

### Chat

- Choose a model from the list at the bottom of the sidebar, or from the composer. The list shows the GGUF files in your models folder and in the Quantize output folder.
- The reply streams into the chat, word by word. Code comes in blocks with colours and a copy button.
- **Thinking:** models that can think show their thinking in a block that you can open. The **Thinking** chip in the composer turns thinking on or off.
- **Copy and select the thinking:** **Copy** in the thought's header copies the whole thought, also when the thought is closed. Click in the thought and press Ctrl+A to select only the thought.
- **Pause and edit the thinking:** while the model thinks, click **Pause** under the thought. The thought opens in an editor. Change it, then click **Continue thinking**: the model goes on from the end of your text, and writes its answer after it. **Edit thought** under the latest reply does the same for a finished reply. llama-server writes your text into the model's own thinking format (`continue_final_message`).
- **Stop:** the square button stops the reply. The text so far stays.
- **Edit and retry:** edit one of your messages, or retry the last reply.
- **Attach files:** use the plus button, paste, or drag text files into the chat.
- **Search:** the sidebar searches the text of all your chats.

### Workspaces: the model codes by itself

A workspace is a folder that the model can work in. Open **Workspaces** in the sidebar:

- **Clone a repository:** paste a Git address. A bar shows the progress. Private repositories use the sign-in of Git on your computer.
- **Add a folder:** use a folder that is already on your computer.

Add a workspace to a chat with the plus button in the composer, or add it to a project. Then give the model a task. It finds and reads the files, changes them, runs the tests, and fixes what fails. You do not copy and paste files.

The model has these tools:

| Tool | What it does |
|---|---|
| `list_files` | Lists files and folders. It skips the files that Git ignores. |
| `read_file` | Reads a file with line numbers, in pieces for long files. |
| `search_files` | Searches the text of files with a pattern. |
| `write_file` | Makes a new file, or replaces a file. |
| `edit_file` | Replaces exact text in a file. |
| `run_command` | Runs a command: tests, builds, Git. The output streams into the chat. |
| `update_plan` | Shows a checklist of the steps, and updates it. |
| `web_search`, `web_fetch` | Searches the web, and reads a page as text. |
| `remember`, `update_memory`, `forget` | Keeps facts in memory. |
| `search_chats`, `read_chat` | Finds and reads earlier chats. |
| MCP tools | Tools from MCP servers that you add. |

Each change shows as a diff in the chat. The **changed** button in the top bar shows all changes in the workspace since the last commit.

### Permissions

| Where | Default | Change it |
|---|---|---|
| Inside a workspace | Edits and commands run without asking. | Chat options (the three dots): "Ask before edits and commands". |
| Outside a workspace | Each read, edit and command asks first. | Approve once, approve for the chat, or deny. |
| MCP tool servers | Each server asks once per chat. | Settings, Tools: "Ask before MCP tools". |

When you deny a call, you can say why. The model reads your reason.

### Memory, earlier chats and projects

- **Memory:** the model saves lasting facts about you and your work, and reads them in each chat. Open **Memory** to read, edit or delete them. Facts from a project chat stay in that project.
- **Earlier chats:** the model can search and read your earlier chats when they matter.
- **Projects:** a project keeps chats, instructions, workspaces and memory together.
- **Your preferences:** Settings, You. The model reads them in each chat.

### Compaction

The context meter in the top bar shows how full the model's context is. When the next reply would not fit, the app summarizes the earlier messages. Your newest message stays word for word. A line in the chat marks the place, and you can read the summary. To compact at any time, use **Compact now** in the chat options.

### Web access

Settings, Tools, Web access. DuckDuckGo needs no key. You can use Brave Search with your key, or your own SearXNG server. The model cannot read addresses on your own computer or your local network.

### MCP servers

Settings, Tools, MCP servers. Use the same JSON as Claude Desktop's `mcpServers`:

```json
{"filesystem": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "C:\\Users\\you\\Documents"]}}
```

### Model settings

Settings, Model:

- **Context length:** "Automatic" lets llama.cpp choose a length that fits your memory.
- **More llama-server options:** for example `--n-cpu-moe 20` keeps some expert weights in system memory.

**Download a model.** Open the model menu and click **Download from Hugging Face…**. Search, for example "abliterated GGUF", or paste a name like `owner/name`. The window lists each GGUF file with its size and where it runs on this computer:

| Label | Meaning |
|---|---|
| Fits on the graphics card | The whole model and its context fit in the card's memory. This is the fastest. |
| Graphics card and memory | Part of the model runs from the computer's memory. It works, but it is slower. |
| Memory only | No graphics card was found. |
| Too large for this computer | It does not fit in the card and the memory together. |

Some models, such as Qwen 4, keep a large lookup table in the file (`per_layer_token_embd`, 11–22 GB). The model reads only a few rows of it for each word, and llama.cpp maps the file, so the table needs almost no memory. The window reads the table's size from the file's header and leaves it out of the estimate. The row says how much of the file it is.

The file goes to the models folder, in a folder with the repository's name. The model list shows it, and **Load it** loads it. A stopped download carries on where it stopped. Without a models folder, the app makes one next to its settings (`~/.enkefalos-iq/models`).

### System prompt

Settings, Prompt:

- **System prompt:** the start of the model's instructions in every chat. **Use the default** puts back the app's own text.
- **Send tools to the model:** off, the model gets no tool definitions and no tool instructions. Use it to test a model by itself, for example how often it refuses.
- **What the model receives:** **Show** gives the full system prompt and the names of the tools. The prompt includes the parts the app adds: the date, your preferences, the project, memory, earlier chats and workspaces.

## Quantize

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

**Gated models.** Some Hugging Face models need two steps before you can download them. The model card shows them:

1. Click **Open model page** and accept the model's terms on Hugging Face.
2. Click **Make a token**, make a token that can read, paste it, and click **Save**.

Then click **Check again**. The token is kept with your settings and goes only to Hugging Face. You can change it, or remove it, in Settings.

The time left is a guess at the start. It improves when each program reports its speed. The result shows in Infer's model list.

**Already on this computer.** The Quantize page lists the models that are already in the output folder, and in its subfolders to 3 levels:

- **Saved job:** a job that stopped, for example after its download. Click **Continue**. The app does not download the model again, and it does not ask Hugging Face.
- **Folder:** a model folder with `config.json` and `.safetensors` files, for example one that you downloaded yourself. The list tells you when files are missing.
- **GGUF:** a `.gguf` file.

Click **Look in…** to search another folder too. The app remembers that folder.

**Pause.** Click **Pause** while a job runs. The app stops at once and keeps all that it finished. You can then close the app. **Resume** stays on the Quantize page, also after a restart, until you start the job again or discard it. If you close the app while a job runs, the app pauses the job.

What a pause keeps:

| Step | After Resume |
|---|---|
| Download | Carries on with the file it was downloading. The app does not download finished files again. |
| Measure importance | Carries on from the last saved piece. The app saves the measurement every 4 pieces. |
| Convert, smaller copy, quantize | Starts that step again. The steps before it are kept. |

**Conversion on a hard disk.** The app runs llama.cpp's converter through `converter/fast_convert.py`. It reads each weight in one large read, and on a hard disk it reads and writes in turns. The output is the same, byte for byte. On one hard disk, a conversion takes at least the time to read and write the whole model once. See [docs/converter-speed.md](docs/converter-speed.md).

## Create

The Create page makes images, changes images that you give it, and makes videos that start from an image. Choose **Image** or **Video** at the top.

1. **Model:** choose a model set. A set is all the files that one model needs: the diffusion model, the text encoder, the VAE, and sometimes a LoRA. If files are missing, click **Download**. The app gets them from Hugging Face and puts them in the image and video models folder.
2. **Prompt:** describe the image, or what happens in the video. For a video, add a start image: drop an image on the box, or click **Choose…**. To change an image, put it in the **Image to change** box on the Image tab, and describe the change.
   **Improve prompt** rewrites a short prompt as a more detailed one, in the form that the model reads best. It uses the chat model that you chose in Infer. For an image, it writes descriptive sentences. For an edit, it writes one clear instruction. For a video, it describes only the motion and the camera, because the start image gives the rest. Check the result before you use it; **Undo** brings back your own prompt. The chat model and the image engine share the graphics card, so the image engine loads again for the next image.
3. **Settings:** the size, the steps, the CFG and the seed.
   Click an item in the gallery to open a large preview. The left and right arrow keys, or the chevrons, show the previous and next items. Esc closes it. Each set fills in its own values. Leave the seed empty for a new picture each time.
4. Click **Make image**, **Edit image** or **Make video**. Ctrl+Enter in the prompt does the same. If the button is not available, the text next to it gives the reason.

While it works, the app shows the engine's current stage and only numbers that it measured:

- **Loading the model:** how much of the model files the engine has read, and how fast. The engine reads up to the whole set (12.6 GB for the Fast set) the first time, or after you change sets. On a hard disk this takes several minutes.
- **Sampling:** the step, the time per step, and about how long is left. A rough preview shows from the first step.
- Each stage shows its own time and the total time. If the engine stops answering, the app says so.

**Stop** ends the generation. The engine stops a job at its next checkpoint, usually the end of a step. If it has not stopped within 5 seconds, for example while it loads a model, the app ends the engine. The model then loads again next time.

Each result goes to the gallery and to its folder (`Pictures\Enkefalos IQ` on Windows), with a `.json` file beside it that keeps the prompt and the settings. Under a result:

- **Edit:** put this image in the **Image to change** box.
- **Animate:** use this image as the start image of a video.
- **Use settings:** put this result's prompt, size, steps, CFG and seed back in the form.
- **Copy prompt**, and **Delete** (click twice).

**Built-in model sets.**

| Set | Makes | Download | Notes |
|---|---|---|---|
| Qwen-Image 2.1 Uncensored · Fast | Images | 12.6 GB | 12 steps with ChatR Labs' Turbo LoRA (made for 8) |
| Qwen-Image 2.1 Uncensored · Best quality | Images | the same files | 35 steps at CFG 5, about 6 times slower |
| Wan 2.2 Rapid NSFW · Image to video | Videos | 18.4 GB | 4 steps, from a start image |
| LTX-2.3 · Video with sound | Videos with sound | 24.4 GB | 12 steps, from a prompt or a start image |

- The image sets use [ChatR Labs' uncensored Qwen-Image 2.1](https://huggingface.co/chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized) (Q6_K) and [AtomicChat's abliterated text encoder](https://huggingface.co/AtomicChat/Qwen-Image-2.1-Turbo-Uncensored-GGUF) (AD-Q4_K).
- The video set uses [Phr00t's WAN 2.2 Rapid all-in-one](https://huggingface.co/Phr00t/WAN2.2-14B-Rapid-AllInOne), NSFW merge v10, as a [GGUF copy](https://huggingface.co/desirel/WAN2.2-14B-Rapid-AllInOne-GGUF-NSFW-v10) (Q4_K_M). It adds the UMT5 text encoder, CLIP vision and the Wan 2.1 VAE.
- The sound set uses [Lightricks' LTX-2.3](https://huggingface.co/Lightricks/LTX-2.3), distilled 1.1, as [Unsloth's GGUF](https://huggingface.co/unsloth/LTX-2.3-GGUF) (Q4_K_S), with Google's Gemma 3 12B text encoder (Q4_K_M). The model makes the sound with the picture: describe the sounds and any speech in the prompt. Turn **Sound** off for a silent video. On a 12 GB card, the weights that do not fit stay in RAM.
- The engine writes a video with sound through [FFmpeg](https://www.gyan.dev/ffmpeg/builds/). The sound set downloads `ffmpeg.exe` (39 MB) from Gyan's FFmpeg 9.1 essentials build and checks its size and CRC-32. An FFmpeg on the PATH also works.
- The app saves videos as MP4 (H.264 video, AAC sound), which more players and sites accept. The engine writes WebM, and FFmpeg converts it as soon as the engine finishes. The first conversion downloads FFmpeg (39 MB) if it is not here yet. If a conversion fails, the WebM stays, and the video's information says why. Turn this off in Settings: **Save videos as MP4**.

**Editing images.** The Qwen-Image sets edit images too. Editing needs one more file, the text encoder's vision projector (1.2 GB, from the same AtomicChat repository). The app asks you to download it the first time that you edit. The result keeps the size of the image you give, unless you choose another size.

You can make an image with one set while another set downloads.

These models are uncensored. Do not make sexual images of minors, or intimate images of real people without their consent. In the UK, both are crimes.

**Custom model sets.** Click **Custom set…** to use other model files that stable-diffusion.cpp supports. First put each file in its folder in the image and video models folder. **Models folder** opens it.

| Folder | Files |
|---|---|
| `diffusion_models` | Diffusion models (the "UNet" or "DiT") |
| `text_encoders` | Text encoders: T5, UMT5, CLIP-L, CLIP-G, Qwen and others |
| `vae` | VAEs and tiny VAEs |
| `clip_vision` | CLIP vision models (for Wan 2.1 image to video) |
| `loras` | LoRAs |
| `checkpoints` | All-in-one checkpoints (SD 1.x, SDXL) |

Then give the set a name, and choose the model family (the recipe) and the file for each part. See [stable-diffusion.cpp's model guides](https://github.com/leejet/stable-diffusion.cpp/tree/master/docs/models) for the files each family needs.

**One model on the graphics card.** A graphics card with 12 GB holds one large model. When you make an image or a video, the app unloads Infer's chat model. When you chat again, the app stops the image engine. Each one loads again when you use it.

**Settings** (the ⋯ button on the Create page): the image and video models folder, the folder for results, and more options for sd-server, for example `--offload-to-cpu`.

## Files the app makes

- Settings, chats, memory and the log file: `~/.enkefalos-iq` (on Windows, `C:\Users\<you>\.enkefalos-iq`). Set `QUANTIZER_HOME` to use another folder.
- Cloned repositories: `~/.enkefalos-iq/repos`.
- Quantize working files: a folder `.enkefalos-work-<model>-<id>` in the output folder. The app deletes it at the end, unless you turn on "Keep working files". A stopped or paused job keeps it, so the job can carry on.
- The paused job: `paused.json` in the settings folder.
- Create: model sets that you make, in `create/sets.json` in the settings folder. Image and video models go in the folder `image-video-models`, beside the models folder. Results go in `Pictures\Enkefalos IQ`.

## Security

- The app listens only on `127.0.0.1`. It refuses requests that name another host, and changes that do not come from its own page. The page loads nothing from other sites.
- llama-server and sd-server listen on `127.0.0.1` with a new key each time. Only the app can use them.
- File tools stay inside a workspace unless you approve a path outside it.
- Web tools cannot reach your own computer or your local network.
- Text from web pages, files and tool output goes to the model as data, not as your instructions. But text that a model reads can still mislead it. Keep commands set to ask in workspaces that you do not trust.

## The website

The folder `site/` is the website, `iq.enkefalos.co.uk`: the logo, the name and a download button. Vercel serves this folder only: in the Vercel project, set **Root Directory** to `site`. There is no build step. The button opens `/download`, and `site/vercel.json` sends that to the installer.

## Build the installer

GitHub Actions builds the installer on Windows when you start it: **Actions → Windows app → Run workflow** (`.github/workflows/windows-app.yml`). Pushes do not start it.

1. PyInstaller makes the app folder (`packaging/enkefalos-iq.spec`): `Enkefalos IQ.exe` and the helper `eiq-python.exe`.
2. `packaging/fetch_llama.py` puts the newest llama.cpp Windows CUDA 12 build and its converter in the folder. `packaging/fetch_sd.py` puts in the tested stable-diffusion.cpp Windows CUDA 12 build and its Visual C++ runtime. The `sd_tag` input changes the release. The build machine has no NVIDIA card, so its checks run the CPU build of the same release.
3. `packaging/smoke.py` checks the app, loads a tiny model in llama-server, and starts sd-server.
4. Inno Setup makes `Enkefalos-IQ-Setup.exe` (`packaging/installer.iss`). Its pictures come from `packaging/make_installer_art.py`.
5. The installer is installed, checked and removed again.

The installer is on the run's page, under **Artifacts**.

To publish a release, tick **Publish this installer** when you run it, or push a version tag that matches `__version__`, for example `v0.1.0`. The installer goes to the public repository `enkefalos-iq-releases`, and the website's button gives the newest one. This needs the secret `RELEASES_TOKEN`: a fine-grained token that can write the contents of `enkefalos-iq-releases` only. Raise `__version__` in `quantizer/__init__.py` before each new release.

## For developers

Run the tests:

```bash
python -m unittest discover -s tests -t .
```

The Infer tests use a fake llama-server (`tests/fake_llama_server.py`) that gives scripted replies and tool calls.

The end-to-end tests run the real llama.cpp tools. To run them, set these variables:

- `QUANTIZER_LLAMA_BIN`: the programs folder.
- `QUANTIZER_LLAMA_SRC`: the source folder.
- `QUANTIZER_TEST_MODEL`: a small Hugging Face model folder.
- `QUANTIZER_TEST_GGUF`: a small GGUF file, for the llama-server test.

To work on the Quantize page without llama.cpp, start the app with `--demo`. It simulates each job.

The calibration text comes from an MIT-licensed dataset. See `calibration/SOURCE.md`.
