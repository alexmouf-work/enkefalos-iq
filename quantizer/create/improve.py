"""Improve prompt: the chat model from Infer rewrites a short prompt as a more detailed one, in the form each model reads best.

The instructions follow the model makers' guidance: Qwen-Image reads long descriptive sentences and renders quoted
text (QwenLM/Qwen-Image README); its editing works best with one clear instruction; for Wan image to video the
start image gives the subject, scene and style, so the prompt describes motion and camera movement (Alibaba Cloud
Model Studio, video generation prompt guide).

The chat model and the image engine share the graphics card: loading the chat model stops the image engine, which
loads again for the next generation.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path

log = logging.getLogger("quantizer.create")

COMMON = (" Keep every detail, name and wish the user gave, and their meaning; do not tone the request down or add"
          " warnings. Write in English. Reply with the prompt only: no title, no quotes around it, no notes.")

SYSTEM = {
    "image": ("You write prompts for Qwen-Image, a text-to-image model. Rewrite the user's idea as one paragraph of"
              " plain descriptive sentences, 50 to 120 words: the main subject first, then the setting, the"
              " composition, the light, the colours and the style or medium. Add only visual detail that fits the"
              " idea. Put any words that must appear in the image in double quotes, exactly as the user gave them."
              " Describe what is there, never what is not: no sentences with 'no' or 'without'. Do not use lists of"
              " keywords or quality tags such as 'masterpiece' or '8k'." + COMMON),
    "edit": ("You write instructions for Qwen-Image's image editing. The user has an image and wants it changed."
             " Rewrite the request as one clear instruction of one to three sentences: say exactly what to change"
             " and how the changed part should look, then say that everything else in the image stays the same."
             " Do not describe the rest of the image. Keep any quoted text exactly." + COMMON),
    "video": ("You write prompts for Wan, an image-to-video model. The start image already shows the subject,"
              " the scene and the style, so describe only what moves and how the camera moves. Write one to three"
              " sentences, under 60 words: one simple, continuous action with speed words such as 'slowly',"
              " 'gently' or 'quickly', then one camera movement, such as 'the camera pushes in slowly', 'the camera"
              " pulls out', 'the camera moves left', 'the camera tilts up', 'the camera orbits' or 'fixed camera'."
              " No scene changes, no long action sequences, no readable text." + COMMON),
    "video_text": ("You write prompts for a text-to-video model. Rewrite the user's idea as one paragraph of 3 to 5"
                   " plain sentences, under 100 words: the subject and the setting first, then one simple, continuous"
                   " action with speed words such as 'slowly' or 'quickly', then the light and the style, then one"
                   " camera movement, such as 'the camera pushes in slowly' or 'fixed camera'. No scene changes, no"
                   " long action sequences, no readable text." + COMMON),
}
# Added for a model that makes sound with the picture (LTX-2.3): its prompts describe the sound in the same paragraph.
SOUND = (" This model also makes the sound. End with one or two sentences that describe what is heard: the sounds of"
         " the action and the place, music if the user wants it, and any speech, with the exact words in double"
         " quotes and who says them.")
MODES = tuple(SYSTEM)
MAX_PROMPT = 4000


class ImproveError(Exception):
    """Improve prompt cannot run, with a reason to show the user."""


def clean(text: str) -> str:
    """The prompt alone: no thinking block, no 'Prompt:' label, no quotes around the whole of it."""
    text = re.sub(r"(?s)<think>.*?</think>", "", text).strip()
    text = re.sub(r"^\**\s*(?:improved |rewritten |final )?(?:prompt|instruction)\s*\**\s*:\s*\**\s*", "", text,
                  flags=re.I).strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'“”":
        text = text[1:-1].strip()
    if text.startswith("“") and text.endswith("”"):
        text = text[1:-1].strip()
    return text


class Improver:
    def __init__(self, infer, can_use_card) -> None:
        """infer: Infer's app (its runtime and settings). can_use_card(): '' or why the card is busy now."""
        self.infer = infer
        self.can_use_card = can_use_card
        self.lock = threading.Lock()
        self.state = "idle"     # idle, loading, writing, done, failed, cancelled
        self.error = ""
        self.result = ""
        self.original = ""
        self.mode = ""
        self.model = ""
        self.phase = ""
        self.started = 0.0
        self.stage_started = 0.0
        self.cancelled = threading.Event()

    def busy(self) -> bool:
        return self.state in ("loading", "writing")

    def snapshot(self) -> dict:
        with self.lock:
            now = time.monotonic()
            return {"state": self.state, "error": self.error, "result": self.result, "original": self.original,
                    "mode": self.mode, "model": Path(self.model).name if self.model else "", "phase": self.phase,
                    "elapsed": (now - self.started) if self.started else 0,
                    "stage_elapsed": (now - self.stage_started) if self.stage_started else 0}

    def start(self, mode: str, prompt: str, sound: bool = False) -> dict:
        prompt = str(prompt or "").strip()
        if mode not in MODES:
            raise ImproveError("Unknown kind of prompt.")
        if not prompt:
            raise ImproveError("Write a short prompt first.")
        if len(prompt) > MAX_PROMPT:
            raise ImproveError("The prompt is too long to improve.")
        settings = self.infer.settings()
        model = str(settings.get("model") or "")
        if not model:
            raise ImproveError("Choose a chat model in Infer first. Improve prompt uses it.")
        if not Path(model).is_file():
            raise ImproveError(f"The chat model was not found: {model}. Choose one in Infer.")
        if self.infer.turns:
            raise ImproveError("The chat model is answering in Infer. Wait for it to finish.")
        why = self.can_use_card()
        if why:
            raise ImproveError(why)
        with self.lock:
            if self.busy():
                raise ImproveError("Improve prompt is already running.")
            self.state, self.error, self.result, self.original = "loading", "", "", prompt
            self.mode, self.model, self.phase = mode, model, ""
            self.started = self.stage_started = time.monotonic()
            self.cancelled.clear()
        threading.Thread(target=self._run, args=(mode, prompt, model, settings, sound), daemon=True,
                         name="create-improve").start()
        return self.snapshot()

    def cancel(self) -> None:
        self.cancelled.set()

    def _phase(self, text: str) -> None:
        with self.lock:
            self.phase = text

    def _run(self, mode: str, prompt: str, model: str, settings: dict, sound: bool = False) -> None:
        rt = self.infer.runtime
        try:
            rt.ensure(model, settings, on_status=self._phase, cancelled=self.cancelled)
            if self.cancelled.is_set():
                raise _Stopped()
            with self.lock:
                self.state, self.phase, self.stage_started = "writing", "", time.monotonic()
            system_text = SYSTEM[mode] + (SOUND if sound and mode.startswith("video") else "")
            body = {"messages": [{"role": "system", "content": system_text}, {"role": "user", "content": prompt}],
                    "max_tokens": 600, "temperature": 0.7, "chat_template_kwargs": {"enable_thinking": False}}
            parts: list[str] = []
            for chunk in rt.stream(body, self.cancelled):
                for ch in chunk.get("choices") or []:
                    piece = (ch.get("delta") or {}).get("content")
                    if piece:
                        parts.append(piece)
                        with self.lock:
                            self.result = clean("".join(parts))
            if self.cancelled.is_set():
                raise _Stopped()
            text = clean("".join(parts))
            if not text:
                raise ImproveError("The chat model gave an empty answer. Try again, or try another chat model.")
            with self.lock:
                self.state, self.result = "done", text
        except _Stopped:
            with self.lock:
                self.state, self.result = "cancelled", ""
        except Exception as e:  # the runtime's errors, the model's errors, a lost connection
            with self.lock:
                if self.cancelled.is_set():
                    self.state, self.result = "cancelled", ""
                else:
                    log.info("improve prompt failed: %s", e)
                    self.state, self.error, self.result = "failed", str(e) or "Improve prompt failed.", ""


class _Stopped(Exception):
    pass
