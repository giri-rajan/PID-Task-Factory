"""Gemini-TTS (Cloud Text-to-Speech) for the spoken items: several voices, paces and
styles, 16 kHz LINEAR16, cached by content hash. Then noise is mixed in per level."""
from __future__ import annotations

import hashlib
import io
import os
import random
import wave

import numpy as np

from saathi import config

from . import noise as nz
from .templates import TTS_LANG

VOICES = ["Kore", "Puck", "Charon", "Aoede", "Fenrir", "Leda", "Orus", "Zephyr"]
STYLES = [
    "Say it like a plant operator speaking into a tablet, normal pace.",
    "Say it quickly and a little out of breath, like someone who just climbed a ladder.",
    "Say it loudly, as if over machinery, clipping some words.",
    "Say it slowly and carefully, pausing before the equipment tag.",
]


def _pcm(audio: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(audio), "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        rate = w.getframerate()
    if rate != nz.RATE:
        n = int(len(x) * nz.RATE / rate)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
    return x


def synth_item(item: dict, out_dir: str, rng: random.Random, model: str | None = None) -> dict:
    from saathi.gemini import tts
    voice, style = rng.choice(VOICES), rng.choice(STYLES)
    model = model or rng.choice([config.TTS_MODEL, config.TTS_CHECK_MODEL])
    key = hashlib.sha1(f"{item['text']}|{voice}|{style}|{model}".encode()).hexdigest()[:16]
    clean = os.path.join(out_dir, "clean", f"{key}.wav")
    if not os.path.exists(clean):
        audio = tts(item["text"], TTS_LANG[item["variant"]], style=style, voice=voice, model=model,
                    encoding="LINEAR16", sample_rate=nz.RATE)
        nz.write_wav(clean, _pcm(audio))
    return dict(item, clean_audio=clean, voice=voice, style=style, tts_model=model, audio_source="tts")


def with_noise(item: dict, out_dir: str, levels=tuple(nz.LEVELS), seed: int = 0) -> list[dict]:
    speech = nz.read_wav(item["clean_audio"])
    out = []
    for i, lv in enumerate(levels):
        kind = nz.KINDS[(seed + i) % len(nz.KINDS)]
        x, meta = nz.mix(speech, lv, kind, seed + i)
        path = item["clean_audio"] if lv == "quiet" else os.path.join(
            out_dir, lv, os.path.basename(item["clean_audio"]).replace(".wav", f"-{kind}.wav"))
        if lv != "quiet":
            nz.write_wav(path, x)
        out.append(dict(item, audio=path, **meta))
    return out
