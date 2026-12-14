from __future__ import annotations

import numpy as np
from scipy.signal import butter, sosfilt


def apply_jarvis_voice(pcm: np.ndarray, sample_rate: int) -> np.ndarray:
    """A subtle cinematic treatment for the local Piper voice.

    It removes rumble, adds a short room reflection and gentle saturation so
    the Spanish voice sits closer to a film-assistant timbre without changing
    intelligibility. It is intentionally light (numpy/scipy only).
    """
    pcm = np.asarray(pcm, dtype=np.float32).reshape(-1)
    if len(pcm) == 0 or sample_rate <= 0:
        return pcm
    pcm = pcm - float(np.mean(pcm))
    peak = float(np.max(np.abs(pcm)))
    if peak < 1e-6:
        return pcm
    pcm = pcm / peak * 0.92
    try:
        sos = butter(2, 70.0 / (sample_rate / 2.0), btype="highpass", output="sos")
        pcm = sosfilt(sos, pcm).astype(np.float32)
    except Exception:
        pass
    # Short early reflections: a small room, not a cathedral.
    for delay_ms, gain in ((37.0, 0.11), (83.0, 0.055), (137.0, 0.025)):
        delay = max(1, int(sample_rate * delay_ms / 1000.0))
        if delay < len(pcm):
            reflected = np.pad(pcm[:-delay], (delay, 0)) * gain
            pcm = pcm + reflected
    # Gentle soft-knee saturation, then normalize for headroom.
    pcm = np.tanh(pcm * 1.18).astype(np.float32)
    peak = float(np.max(np.abs(pcm)))
    if peak > 0.96:
        pcm = pcm / peak * 0.96
    return np.clip(pcm, -1.0, 1.0).astype(np.float32)
