"""Shared Google model clients: Gemini (Vertex AI) for text and vision, Gemini-TTS via
Cloud Text-to-Speech for spoken output that is not part of a Live session."""
from __future__ import annotations

import json
import os
import threading

from . import config

_client = None
_lock = threading.Lock()
TTS_LANG = {"en": "en-IN", "ta": "ta-IN", "hi": "hi-IN"}


def available() -> bool:
    """True when a Google Cloud project and credentials are configured."""
    if not config.PROJECT:
        return False
    try:
        import google.auth
        google.auth.default()
        return True
    except Exception:
        return False


def client():
    global _client
    if _client is None:
        with _lock:   # one shared client; a racing second one would close the pool when collected
            if _client is None:
                from google import genai
                _client = genai.Client(vertexai=True, project=config.PROJECT, location=config.MODEL_LOCATION)
    return _client


def generate_json(prompt: str, schema: dict | None = None, model: str | None = None, parts=None,
                  temperature: float = 0.2) -> dict:
    from google.genai import types
    cfg = types.GenerateContentConfig(temperature=temperature, response_mime_type="application/json",
                                      response_json_schema=schema) if schema else \
        types.GenerateContentConfig(temperature=temperature, response_mime_type="application/json")
    contents = [types.Content(role="user", parts=[types.Part.from_text(text=prompt), *(parts or [])])]
    r = client().models.generate_content(model=model or config.FLASH_MODEL, contents=contents, config=cfg)
    return json.loads(r.text)


def tts(text: str, language: str = "en", style: str = "", voice: str = "Kore", out_path: str | None = None,
        model: str | None = None, encoding: str = "MP3", sample_rate: int | None = None) -> bytes:
    """Gemini-TTS through Cloud Text-to-Speech. `style` is a natural-language prompt
    ("calm, slow, for a new joiner"; "hurried, shouting over a pump")."""
    from google.cloud import texttospeech as tts_api
    c = tts_api.TextToSpeechClient()
    r = c.synthesize_speech(
        input=tts_api.SynthesisInput(text=text, prompt=style or None),
        voice=tts_api.VoiceSelectionParams(language_code=TTS_LANG.get(language, language), name=voice,
                                           model_name=model or config.TTS_MODEL),
        audio_config=tts_api.AudioConfig(audio_encoding=getattr(tts_api.AudioEncoding, encoding),
                                         **({"sample_rate_hertz": sample_rate} if sample_rate else {})))
    if out_path:
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(r.audio_content)
    return r.audio_content
