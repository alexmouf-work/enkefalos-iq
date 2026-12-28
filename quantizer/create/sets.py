"""Model sets: the files one image or video model needs (denoiser, text encoder, VAE, LoRAs) and its settings.

Files live in the image and video models folder, sorted into the folders sd-server reads:
diffusion_models/, text_encoders/, vae/, clip_vision/, loras/ and checkpoints/. A file's id is its path in that
folder, with forward slashes, which is also the id sd-server gives it.

Built-in sets download their files from Hugging Face. A custom set uses files already in the folder.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from .. import system
from . import ffmpeg

_lock = threading.Lock()


def sets_file() -> Path:
    return system.SETTINGS_DIR / "create" / "sets.json"

# where each recipe slot's files go (sd-server finds them there)
CATEGORY = {
    "model": "checkpoints",
    "diffusion_model": "diffusion_models", "high_noise_diffusion_model": "diffusion_models",
    "llm": "text_encoders", "llm_vision": "text_encoders", "t5xxl": "text_encoders", "clip_l": "text_encoders",
    "clip_g": "text_encoders", "umt5": "text_encoders",
    "vae": "vae", "tae": "vae", "audio_vae": "vae", "embeddings_connectors": "text_encoders",
    "clip_vision": "clip_vision", "llm_vision": "text_encoders",
    "lora": "loras",
}
FOLDERS = ("checkpoints", "diffusion_models", "text_encoders", "vae", "clip_vision", "loras")
KINDS = ("image", "video")

# Image: Qwen-Image 2.1, uncensored by ChatR Labs' Omni fine-tune (merged), with AtomicChat's abliterated text
# encoder in its AD-Q4_K layout (made and checked with stable-diffusion.cpp).
_QWEN = [
    {"slot": "diffusion_model", "repo": "chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized",
     "file": "omni_v0.2/qwen-image-2.1-omni-v0.2-Q6_K.gguf", "size": 5996878624},
    {"slot": "llm", "repo": "AtomicChat/Qwen-Image-2.1-Turbo-Uncensored-GGUF",
     "file": "Qwen-Image-2.1-Turbo-Uncensored-AD-Q4_K.gguf", "size": 5287517120},
    {"slot": "vae", "repo": "Comfy-Org/Qwen-Image-2.1", "file": "vae/qwen_image_2.1_vae_bf16.safetensors",
     "size": 675509688},
]
# Editing: the text encoder reads the image to change through its vision projector (the same repository's mmproj).
_QWEN_VISION = {"slot": "llm_vision", "repo": "AtomicChat/Qwen-Image-2.1-Turbo-Uncensored-GGUF",
                "file": "mmproj-Qwen-Image-2.1-Turbo-Uncensored-F16.gguf", "size": 1159029984}
_QWEN_TURBO_LORA = {"slot": "lora", "repo": "chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized",
                    "file": "omni_v0.2/chatrlabs-omni-turbo-v0.2-8step-fp32.safetensors", "size": 671150696,
                    "multiplier": 1.0}

# Video: Phr00t's WAN 2.2 Rapid all-in-one, NSFW merge v10, image to video, as GGUF (a re-upload by desirel).
# Its weights are the Wan 2.1 I2V layout (with the CLIP image projection), so it uses the wan21-i2v recipe.
_WAN = [
    {"slot": "diffusion_model", "repo": "desirel/WAN2.2-14B-Rapid-AllInOne-GGUF-NSFW-v10",
     "file": "wan2.2-i2v-rapid-aio-v10-nsfw-Q4_K_M.gguf", "size": 10849052416},
    {"slot": "t5xxl", "repo": "city96/umt5-xxl-encoder-gguf", "file": "umt5-xxl-encoder-Q8_0.gguf",
     "size": 6043068256},
    {"slot": "clip_vision", "repo": "Comfy-Org/Wan-2.1", "file": "split_files/clip_vision/clip_vision_h.safetensors",
     "size": 1264219396},
    {"slot": "vae", "repo": "Comfy-Org/Wan-2.1", "file": "split_files/vae/wan_2.1_vae.safetensors",
     "size": 253815318},
]

# Video with sound: Lightricks' LTX-2.3 (22B) makes the picture and its sound together. The distilled 1.1 model
# (made for 8 steps at CFG 1; the app uses 12 by default) as Unsloth's Q4_K_S GGUF, Google's Gemma 3 12B text encoder and the two connectors; the audio VAE
# decodes the sound (without it the video is silent). Weights that do not fit the card stay in RAM (auto-fit).
_LTX_REPO = "unsloth/LTX-2.3-GGUF"
_LTX = [
    {"slot": "diffusion_model", "repo": _LTX_REPO, "file": "distilled-1.1/ltx-2.3-22b-distilled-1.1-Q4_K_S.gguf",
     "size": 12961578016},
    {"slot": "llm", "repo": "unsloth/gemma-3-12b-it-GGUF", "file": "gemma-3-12b-it-Q4_K_M.gguf", "size": 7300778336},
    {"slot": "embeddings_connectors", "repo": _LTX_REPO,
     "file": "text_encoders/ltx-2.3-22b-distilled_embeddings_connectors.safetensors", "size": 2312144712},
    {"slot": "vae", "repo": _LTX_REPO, "file": "vae/ltx-2.3-22b-distilled_video_vae.safetensors", "size": 1452256522},
    {"slot": "audio_vae", "repo": _LTX_REPO, "file": "vae/ltx-2.3-22b-distilled_audio_vae.safetensors",
     "size": 364853140},
]
SOUND_SLOT = "audio_vae"

PRESETS = [
    {"id": "qwen-image-fast", "name": "Qwen-Image 2.1 Uncensored · Fast", "kind": "image", "recipe": "qwen-image-21",
     "note": "12 steps with the Turbo LoRA. Makes and edits images.",
     "links": ["https://huggingface.co/chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized",
               "https://huggingface.co/AtomicChat/Qwen-Image-2.1-Turbo-Uncensored-GGUF"],
     "files": _QWEN + [_QWEN_TURBO_LORA], "edit_files": [_QWEN_VISION],
     "defaults": {"steps": 12, "cfg": 1.0, "sampler": "euler", "width": 1024, "height": 1024}},
    {"id": "qwen-image-best", "name": "Qwen-Image 2.1 Uncensored · Best quality", "kind": "image",
     "recipe": "qwen-image-21",
     "note": "35 steps at CFG 5, about 6 times slower than Fast. Same files, without the LoRA.",
     "links": ["https://huggingface.co/chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized"],
     "files": list(_QWEN), "edit_files": [_QWEN_VISION],
     "defaults": {"steps": 35, "cfg": 5.0, "sampler": "euler", "width": 1024, "height": 1024}},
    {"id": "wan-rapid-i2v", "name": "Wan 2.2 Rapid NSFW · Image to video", "kind": "video", "recipe": "wan21-i2v",
     "note": "4 steps. Starts from an image: make one, then choose Animate.",
     "links": ["https://huggingface.co/Phr00t/WAN2.2-14B-Rapid-AllInOne",
               "https://huggingface.co/desirel/WAN2.2-14B-Rapid-AllInOne-GGUF-NSFW-v10"],
     "files": list(_WAN), "needs_image": True,
     "defaults": {"steps": 4, "cfg": 1.0, "sampler": "euler", "width": 832, "height": 480, "frames": 49, "fps": 16}},
    {"id": "ltx23-sound", "name": "LTX-2.3 · Video with sound", "kind": "video", "recipe": "ltx23-distilled",
     "note": "12 steps. Makes the video and its sound, from a prompt alone or from a start image. Also downloads"
             " FFmpeg (39 MB), which writes the sound into the video file.",
     "links": ["https://huggingface.co/Lightricks/LTX-2.3", "https://huggingface.co/unsloth/LTX-2.3-GGUF"],
     "files": list(_LTX), "needs_ffmpeg": True,
     "defaults": {"steps": 12, "cfg": 1.0, "sampler": "euler", "width": 768, "height": 512, "frames": 121, "fps": 24,
                  "multiple": 32, "frame_step": 8}},
]

DEFAULT_KEYS = ("steps", "cfg", "sampler", "width", "height", "frames", "fps", "negative", "flow_shift")


def file_id(item: dict) -> str:
    return f"{CATEGORY[item['slot']]}/{item['file']}"


def present(root: Path, fid: str, size: int | None = None) -> bool:
    p = root / fid
    return p.is_file() and (not size or p.stat().st_size == size)


# ---- custom sets ------------------------------------------------------------------------------------------

def _clean_id(text: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-")[:40] or "set"


def _safe_file(fid) -> str | None:
    """A relative path inside the models folder, or None."""
    if not isinstance(fid, str) or not fid.strip():
        return None
    fid = fid.strip().replace("\\", "/")
    parts = fid.split("/")
    if fid.startswith("/") or ":" in parts[0] or any(p in ("", ".", "..") for p in parts) or parts[0] not in FOLDERS:
        return None
    return fid


def clean_custom(s: dict) -> dict:
    """Keep known fields with plain values, so a damaged file or request cannot break the page."""
    if not isinstance(s, dict):
        raise ValueError("A model set must be an object.")
    name = str(s.get("name") or "").strip()[:80]
    kind = s.get("kind")
    recipe = str(s.get("recipe") or "").strip()[:60]
    if not name or kind not in KINDS or not re.fullmatch(r"[A-Za-z0-9._-]+", recipe or "-"):
        raise ValueError("A model set needs a name, a kind (image or video) and a recipe.")
    slots = {}
    for k, v in (s.get("slots") or {}).items():
        if k in CATEGORY and k != "lora":
            f = _safe_file(v)
            if f:
                slots[k] = f
    if not slots:
        raise ValueError("Choose at least one file.")
    loras = []
    for l in (s.get("loras") or [])[:8]:
        f = _safe_file((l or {}).get("path"))
        if f:
            try:
                m = float(l.get("multiplier", 1.0))
            except (TypeError, ValueError):
                m = 1.0
            loras.append({"path": f, "multiplier": max(-4.0, min(4.0, m))})
    defaults = {}
    for k in DEFAULT_KEYS:
        v = (s.get("defaults") or {}).get(k)
        if v in (None, ""):
            continue
        if k in ("sampler", "negative"):
            defaults[k] = str(v)[:2000]
        else:
            try:
                defaults[k] = float(v) if k in ("cfg", "flow_shift") else int(float(v))
            except (TypeError, ValueError):
                pass
    sid = str(s.get("id") or "").strip()
    if not sid.startswith("custom-"):
        sid = "custom-" + _clean_id(name)
    return {"id": sid[:60], "name": name, "kind": kind, "recipe": recipe, "slots": slots, "loras": loras,
            "defaults": defaults, "needs_image": bool(s.get("needs_image")), "custom": True}


def load_custom() -> list[dict]:
    try:
        raw = json.loads(sets_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for s in raw if isinstance(raw, list) else []:
        try:
            out.append(clean_custom(s))
        except ValueError:
            continue
    return out


def save_custom(s: dict) -> dict:
    s = clean_custom(s)
    if any(p["id"] == s["id"] for p in PRESETS):
        raise ValueError("That name is taken by a built-in set.")
    with _lock:
        sets = [x for x in load_custom() if x["id"] != s["id"]] + [s]
        sets_file().parent.mkdir(parents=True, exist_ok=True)
        sets_file().write_text(json.dumps(sets, indent=2), encoding="utf-8")
    return s


def delete_custom(sid: str) -> None:
    with _lock:
        sets = [x for x in load_custom() if x["id"] != sid]
        sets_file().parent.mkdir(parents=True, exist_ok=True)
        sets_file().write_text(json.dumps(sets, indent=2), encoding="utf-8")


# ---- all sets, as the page sees them ----------------------------------------------------------------------

def can_edit(s: dict) -> bool:
    """Whether the set can change an image given to it (a reference image); custom image sets may try."""
    return s.get("kind") == "image" and (bool(s.get("edit_files")) or bool(s.get("custom")))


def has_sound(s: dict) -> bool:
    """Whether the set can make sound with its video (it has an audio VAE)."""
    if s.get("custom"):
        return SOUND_SLOT in s.get("slots", {})
    return any(f["slot"] == SOUND_SLOT for f in s.get("files", []))


def resolve(s: dict, edit: bool = False, sound: bool = True) -> dict:
    """A set as the generator uses it: {recipe, slots: {slot: id}, loras: [{path, multiplier}]}.

    edit adds the files that editing needs (the vision projector); sound=False leaves out the audio VAE, so the
    video is silent."""
    if s.get("custom"):
        slots = {k: v for k, v in s["slots"].items() if sound or k != SOUND_SLOT}
        return {"recipe": s["recipe"], "slots": slots, "loras": list(s["loras"])}
    slots, loras = {}, []
    for f in s["files"] + (list(s.get("edit_files") or []) if edit else []):
        if f["slot"] == "lora":
            loras.append({"path": file_id(f), "multiplier": f.get("multiplier", 1.0)})
        elif sound or f["slot"] != SOUND_SLOT:
            slots[f["slot"]] = file_id(f)
    return {"recipe": s["recipe"], "slots": slots, "loras": loras}


def status(s: dict, root: Path) -> dict:
    """The set for the page, with which files are here and how much is left to download."""
    out = {k: s.get(k) for k in ("id", "name", "kind", "recipe", "note", "links", "defaults", "needs_image")}
    out["custom"] = bool(s.get("custom"))
    out["can_edit"] = can_edit(s)
    out["has_sound"] = has_sound(s)
    out["ffmpeg"] = bool(ffmpeg.find()) if out["has_sound"] else None
    if s.get("custom"):
        ids = list(s["slots"].values()) + [l["path"] for l in s["loras"]]
        missing = [i for i in ids if not present(root, i)]
        out.update(files=[{"id": i, "here": i not in missing} for i in ids], missing=len(missing), left=0,
                   ready=not missing, files_ready=not missing, slots=s["slots"], loras=s["loras"], edit_left=0,
                   edit_ready=not missing)
        return out
    files, left = [], 0
    for f in s["files"]:
        here = present(root, file_id(f), f.get("size"))
        files.append({"id": file_id(f), "repo": f["repo"], "file": f["file"], "size": f.get("size"), "here": here})
        if not here:
            left += f.get("size") or 0
    files_ready = all(f["here"] for f in files)    # the model files: enough for a silent video
    if s.get("needs_ffmpeg"):     # downloads with the set's files
        here = bool(out["ffmpeg"])
        files.append({"id": "ffmpeg", "repo": "", "file": "FFmpeg (ffmpeg.exe, for the sound)",
                      "size": ffmpeg.SOURCE["packed"], "here": here, "link": ffmpeg.SOURCE["page"]})
        if not here:
            left += ffmpeg.SOURCE["packed"]
    ready = all(f["here"] for f in files)
    edit_left = sum(f.get("size") or 0 for f in s.get("edit_files") or []
                    if not present(root, file_id(f), f.get("size")))
    out.update(files=files, missing=sum(not f["here"] for f in files), left=left, ready=ready, files_ready=files_ready,
               edit_left=edit_left, edit_ready=out["can_edit"] and ready and not edit_left)
    return out


def all_sets() -> list[dict]:
    return [dict(p) for p in PRESETS] + load_custom()


def get(sid: str) -> dict | None:
    return next((s for s in all_sets() if s["id"] == sid), None)
