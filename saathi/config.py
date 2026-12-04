"""Pinned models, regions and switches. Every value can be overridden by an env var."""
from __future__ import annotations

import os

try:  # local runs read .env; Cloud Run sets real env vars, which win
    from dotenv import load_dotenv
    load_dotenv(override=False)
except ImportError:
    pass


def env(name: str, default: str) -> str:
    return os.environ.get(name, default)


PROJECT = env("GOOGLE_CLOUD_PROJECT", "")
LOCATION = env("GOOGLE_CLOUD_LOCATION", "us-central1")        # Live API, Cloud Run, Agent Engine
MODEL_LOCATION = env("SAATHI_MODEL_LOCATION", "global")       # text and vision models (served from global)

LIVE_MODEL = env("SAATHI_LIVE_MODEL", "gemini-3.8-live")
LIVE_FALLBACK_MODEL = env("SAATHI_LIVE_FALLBACK_MODEL", "gemini-live-2.5-flash-native-audio")
PRO_MODEL = env("SAATHI_PRO_MODEL", "gemini-3.1-pro-preview")
FLASH_MODEL = env("SAATHI_FLASH_MODEL", "gemini-3.8-flash")
TTS_MODEL = env("SAATHI_TTS_MODEL", "gemini-2.5-flash-tts")
TTS_CHECK_MODEL = env("SAATHI_TTS_CHECK_MODEL", "gemini-2.5-pro-tts")

STORE = env("SAATHI_STORE", "local")            # "local" or "google"
LOCAL_DIR = env("SAATHI_LOCAL_DIR", ".saathi")
BUCKET = env("SAATHI_BUCKET", "")
BENCH_JOB = env("SAATHI_BENCH_JOB", "")         # Cloud Run Job that runs benchmarks (else: in process)
BQ_DATASET = env("SAATHI_BQ_DATASET", "saathi")
SEARCH_DATASTORE = env("SAATHI_SEARCH_DATASTORE", "")
CHAT_SPACE = env("SAATHI_CHAT_SPACE", "")

DRAWINGS_DATA = env("SAATHI_DRAWINGS_DATA", "data/levels")   # generated sheets usable as drawings
TRUST_TABLE = env("SAATHI_TRUST_TABLE", "results/levels/trust_table.json")
TRUST_THRESHOLD = float(env("SAATHI_TRUST_THRESHOLD", "0.9"))  # lower 95% bound required to act
TRUST_MIN_N = int(env("SAATHI_TRUST_MIN_N", "20"))

UNDO_WINDOW_S = int(env("SAATHI_UNDO_WINDOW_S", "600"))       # 10 minutes
APPROVAL_REMINDER_S = int(env("SAATHI_APPROVAL_REMINDER_S", "900"))  # 15 minutes

TAG_ACCEPT = 0.9     # parse_tag score needed to use a tag without spelling it back
TAG_MARGIN = 0.25    # and the margin over the runner-up
LANGUAGES = {"en": "English", "ta": "Tamil", "hi": "Hindi"}
