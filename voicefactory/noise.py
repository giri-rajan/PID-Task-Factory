"""Plant noise at five levels. Real noise beds (our own recordings or licensed WAVs) go in
voicefactory/noise/<kind>.wav; without them a synthetic bed is generated and every item
mixed with it is labelled noise_source='synthetic'."""
from __future__ import annotations

import os
import wave

import numpy as np

RATE = 16000
LEVELS = {"quiet": None, "low": 20.0, "medium": 10.0, "high": 5.0, "extreme": 0.0}   # SNR in dB
KINDS = ["pump", "compressor", "steam"]
NOISE_DIR = os.path.join(os.path.dirname(__file__), "noise")


def read_wav(path: str) -> np.ndarray:
    with wave.open(path, "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError(f"{path}: 16-bit PCM expected")
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        if w.getnchannels() > 1:
            x = x.reshape(-1, w.getnchannels()).mean(axis=1)
        if w.getframerate() != RATE:
            n = int(len(x) * RATE / w.getframerate())
            x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
    return x


def write_wav(path: str, x: np.ndarray) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())


def _pink(n: int, rng: np.random.Generator) -> np.ndarray:
    f = np.fft.rfftfreq(n, 1 / RATE)
    spec = (rng.normal(size=len(f)) + 1j * rng.normal(size=len(f))) / np.sqrt(np.maximum(f, 20))
    x = np.fft.irfft(spec, n)
    return (x / (np.abs(x).max() + 1e-9)).astype(np.float32)


def synthetic_bed(kind: str, seconds: float, seed: int = 0) -> np.ndarray:
    """Stand-in plant noise: pump = motor harmonics + pink noise; compressor = pulsed
    broadband; steam = high-frequency hiss. Clearly not a recording."""
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    if kind == "pump":
        x = sum(np.sin(2 * np.pi * 50 * k * t + rng.uniform(0, 6)) / k for k in range(1, 8)) * 0.3 + _pink(n, rng) * 0.7
    elif kind == "compressor":
        x = _pink(n, rng) * (0.6 + 0.4 * np.sign(np.sin(2 * np.pi * 12 * t)))
    else:
        w = rng.normal(size=n)
        x = np.diff(w, prepend=0)                     # first difference ~ high-passed hiss
    return (x / (np.abs(x).max() + 1e-9)).astype(np.float32)


def bed(kind: str, seconds: float, seed: int = 0) -> tuple[np.ndarray, str]:
    path = os.path.join(NOISE_DIR, f"{kind}.wav")
    if os.path.exists(path):
        x = read_wav(path)
        reps = int(np.ceil(seconds * RATE / len(x)))
        start = np.random.default_rng(seed).integers(0, len(x))
        return np.tile(x, reps + 1)[start:start + int(seconds * RATE)], "recorded"
    return synthetic_bed(kind, seconds, seed), "synthetic"


def mix(speech: np.ndarray, level: str, kind: str = "pump", seed: int = 0) -> tuple[np.ndarray, dict]:
    snr = LEVELS[level]
    if snr is None:
        return speech, {"noise": level, "snr_db": None, "noise_kind": None, "noise_source": None}
    pad = int(0.4 * RATE)                              # noise before and after speech, as on the floor
    s = np.concatenate([np.zeros(pad, np.float32), speech, np.zeros(pad, np.float32)])
    nz, src = bed(kind, len(s) / RATE, seed)
    p_s = np.mean(speech ** 2) + 1e-12
    p_n = np.mean(nz ** 2) + 1e-12
    nz = nz * np.sqrt(p_s / (p_n * 10 ** (snr / 10)))
    out = s + nz
    peak = np.abs(out).max()
    if peak > 0.99:
        out = out * (0.99 / peak)
    return out.astype(np.float32), {"noise": level, "snr_db": snr, "noise_kind": kind, "noise_source": src}
