"""How the user sounds: pitch, loudness, pace and pitch movement, compared with HIS OWN usual voice.

Light signal processing only (no extra model). The baseline is learned from everyday commands, so after a few
dozen phrases JARVIS can tell "faster/louder/higher than usual" (stressed, excited) from "slow/quiet/flat" (tired).
The result is a hint for the brain's tone of reply - it is never stated as fact to the user.
"""
import json
import time

import numpy as np

import config

BASE = config.ROOT / "data" / "voice_baseline.json"
_last = {"label": None, "t": 0.0}


def _pitch_track(audio: np.ndarray, sr: int) -> np.ndarray:
    """Rough fundamental frequency per 40 ms frame (autocorrelation), voiced frames only."""
    n, hop = int(0.04 * sr), int(0.02 * sr)
    lo, hi = int(sr / 350), int(sr / 70)                  # 70-350 Hz covers speaking voices
    out = []
    rms_all = np.sqrt(np.mean(audio ** 2)) + 1e-9
    for i in range(0, len(audio) - n, hop):
        f = audio[i:i + n]
        if np.sqrt(np.mean(f ** 2)) < rms_all * 0.6:
            continue
        f = f - f.mean()
        ac = np.correlate(f, f, "full")[n - 1:]
        if ac[0] <= 0:
            continue
        seg = ac[lo:hi]
        k = int(np.argmax(seg)) + lo
        if ac[k] / ac[0] > 0.45:                          # clearly periodic = voiced
            out.append(sr / k)
    return np.array(out)


def features(audio: np.ndarray, words: int, sr: int = None) -> dict | None:
    sr = sr or config.SAMPLE_RATE
    secs = len(audio) / sr
    if secs < 0.8 or words < 2:
        return None
    a = audio[::2] if sr > 8000 else audio                # 8 kHz is plenty for pitch, and 4x cheaper
    p = _pitch_track(a, sr // 2 if sr > 8000 else sr)
    if len(p) < 5:
        return None
    frame = int(0.03 * sr)
    rms = np.array([np.sqrt(np.mean(audio[i:i + frame] ** 2)) for i in range(0, len(audio) - frame, frame)])
    speech = rms[rms > np.percentile(rms, 30)]
    return {"pitch": float(np.median(p)), "pitch_var": float(np.std(p) / np.median(p)),
            "loud": float(20 * np.log10(np.mean(speech) + 1e-9)), "rate": words / secs}


def _load() -> dict:
    try:
        return json.loads(BASE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"n": 0}


def _update(b: dict, f: dict):
    """Running mean / variance per feature (Welford), capped so the baseline keeps adapting."""
    n = min(b.get("n", 0), 200) + 1
    for k, v in f.items():
        m, s = b.get(k, [v, 0.0])
        d = v - m
        m += d / n
        s += (d * (v - m) - s) / n
        b[k] = [m, s]
    b["n"] = n
    BASE.parent.mkdir(exist_ok=True)
    BASE.write_text(json.dumps(b), encoding="utf-8")


def analyse(audio: np.ndarray, text: str) -> str | None:
    """Returns a short hint like 'sounds tired (slow, quiet, flat)' or None if he sounds like usual."""
    try:
        f = features(audio, len(text.split()))
    except Exception:
        return None
    if not f:
        return None
    b = _load()
    label = None
    if b.get("n", 0) >= 15:
        z = {k: (f[k] - b[k][0]) / (np.sqrt(b[k][1]) + 1e-6) for k in f}
        energy = (z["loud"] + z["rate"] + z["pitch"] + z["pitch_var"]) / 4
        notes = [w for k, w, hi in (("rate", "fast", 1), ("rate", "slow", -1), ("loud", "loud", 1),
                                    ("loud", "quiet", -1), ("pitch", "high-pitched", 1),
                                    ("pitch_var", "flat", -1)) if z[k] * hi > 1.2]
        if energy > 1.0 and z["pitch_var"] > 0.8:
            label = "sounds excited/upbeat"
        elif energy > 0.9:
            label = "sounds tense or rushed"
        elif energy < -0.9:
            label = "sounds tired or low"
        if label:
            label += f" ({', '.join(notes)} compared with his usual voice)" if notes else ""
    _update(b, f)
    _last.update(label=label, t=time.time())
    return label


def hint_for_prompt() -> str:
    if _last["label"] and time.time() - _last["t"] < 30:
        return (f"\n(Voice tone hint: {config.USER_TITLE} {_last['label']}. Adapt quietly: if tense/rushed be extra brief and "
                "calm; if tired be gentle and concise; if upbeat you can be a little more playful. Never mention "
                "that you analysed his voice unless asked.)")
    return ""
