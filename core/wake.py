"""Efficient wake-word check.

Stage 1: openWakeWord's 'hey jarvis' model scores the whole phrase (tiny, runs on CPU, ~1 ms per 80 ms of audio).
Stage 2: if that's not conclusive, a tiny Whisper model reads only the FIRST 2.5 SECONDS to catch 'Friday' or a
         'Jarvis' the detector missed.
Only phrases that pass get fully transcribed - background conversation is never transcribed in full.
"""
import numpy as np

import config

_oww = None
_tiny = None


def _detector():
    global _oww
    if _oww is None:
        from openwakeword.model import Model
        from openwakeword.utils import download_models
        try:
            _oww = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        except Exception:
            download_models(model_names=["hey_jarvis"])
            _oww = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
    return _oww


def jarvis_score(audio: np.ndarray) -> float:
    """Highest 'jarvis' score anywhere in a 16 kHz float phrase (0..1)."""
    m = _detector()
    m.reset()
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    pcm = np.concatenate([np.zeros(4000, np.int16), pcm, np.zeros(4000, np.int16)])
    peak = 0.0
    for i in range(0, len(pcm) - 1280, 1280):
        peak = max(peak, float(m.predict(pcm[i:i + 1280])["hey_jarvis"]))
    return peak


def _tiny_model():
    global _tiny
    if _tiny is None:
        from core import stt  # noqa: F401  (registers the GPU libraries' folders on Windows)
        from faster_whisper import WhisperModel
        try:
            _tiny = WhisperModel("tiny.en", device="cuda", compute_type="float16")
            list(_tiny.transcribe(np.zeros(16000, np.float32), language="en")[0])   # make sure the GPU really works
        except Exception:
            _tiny = WhisperModel("tiny.en", device="cpu", compute_type="int8")
    return _tiny


def quick_words(audio: np.ndarray, seconds: float = 2.5) -> str:
    """Transcribe only the start of a phrase with the tiny model (cheap wake-word check)."""
    head = audio[: int(seconds * config.SAMPLE_RATE)]
    segs, _ = _tiny_model().transcribe(head, language="en", beam_size=1, vad_filter=False,
                                       initial_prompt="Jarvis, Friday.", condition_on_previous_text=False)
    return " ".join(s.text for s in segs).lower()


def is_addressed(audio: np.ndarray) -> tuple[bool, str]:
    """Is this phrase spoken to JARVIS/FRIDAY? Returns (yes, how it was decided)."""
    score = jarvis_score(audio)
    if score >= config.WAKE_THRESHOLD:
        return True, f"wake-word model {score:.2f}"
    words = quick_words(audio)
    names = [w for p in config.PERSONAS.values() for w in p["wake_words"]]
    if any(n in words for n in names):
        return True, f"quick check heard '{words.strip()[:40]}'"
    return False, f"not addressed (score {score:.2f})"


_live = None


def live_detector():
    """A second detector instance for listening WHILE JARVIS speaks (so "Jarvis" can interrupt him)."""
    global _live
    if _live is None:
        _detector()                                      # makes sure the model files exist
        from openwakeword.model import Model
        _live = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
    return _live


def warm_up():
    """Load both models at startup so the first wake-up isn't slow."""
    jarvis_score(np.zeros(16000, np.float32))
    quick_words(np.zeros(16000, np.float32))
