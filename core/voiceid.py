"""Voice ID: JARVIS only obeys the enrolled user's voice.

A small speaker-embedding model (NVIDIA TitaNet-small, ~40 MB, runs on CPU in ~0.1 s) turns a phrase into a "voiceprint". During
enrolment the user says a few sentences; afterwards each command's voiceprint is compared with theirs.
Push-to-talk, typing and dashboard clicks always work, so a cold or a noisy room can never lock the user out.
"""
import json

import numpy as np

import config

MODEL = config.ROOT / "models" / "speaker_titanet_small.onnx"
PRINT = config.ROOT / "data" / "voiceprint.json"
_ext = None


def _extractor():
    global _ext
    if _ext is None:
        import sherpa_onnx
        _ext = sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(MODEL), num_threads=1, provider="cpu"))
    return _ext


def embed(audio: np.ndarray, sr: int = None) -> np.ndarray:
    ext = _extractor()
    s = ext.create_stream()
    s.accept_waveform(sr or config.SAMPLE_RATE, np.ascontiguousarray(audio, dtype=np.float32))
    s.input_finished()
    v = np.array(ext.compute(s), dtype=np.float32)
    return v / (np.linalg.norm(v) + 1e-9)


def load() -> dict:
    try:
        return json.loads(PRINT.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def enrolled() -> bool:
    return bool(load().get("samples"))


def enabled() -> bool:
    d = load()
    return bool(d.get("samples")) and d.get("lock", True)


def set_lock(on: bool):
    d = load()
    d["lock"] = on
    PRINT.write_text(json.dumps(d), encoding="utf-8")


def save_samples(vectors: list[np.ndarray]):
    d = load()
    d["samples"] = [v.round(5).tolist() for v in vectors]
    d["lock"] = True
    PRINT.parent.mkdir(exist_ok=True)
    PRINT.write_text(json.dumps(d), encoding="utf-8")


def add_sample(v: np.ndarray, keep: int = 12):
    """Adapt slowly: confident matches are added so the voiceprint follows the user's voice over time."""
    d = load()
    s = d.get("samples", [])
    s.append(v.round(5).tolist())
    d["samples"] = s[:4] + s[4:][-(keep - 4):]          # the first 4 (enrolment) are always kept
    PRINT.write_text(json.dumps(d), encoding="utf-8")


def score(audio: np.ndarray) -> float:
    samples = np.array(load().get("samples", []), dtype=np.float32)
    if not len(samples) or len(audio) < config.SAMPLE_RATE * 0.6:
        return 1.0                                     # nothing to compare / too short to judge: don't block
    v = embed(audio)
    sims = np.sort(samples @ v)[::-1]
    return float(np.mean(sims[:3]))


def is_owner(audio: np.ndarray) -> tuple[bool, float]:
    if not enabled():
        return True, 1.0
    try:
        s = score(audio)
    except Exception as e:
        print(f"  [voice id failed: {e}]")
        return True, 1.0
    ok = s >= config.VOICE_ID_THRESHOLD
    if s >= config.VOICE_ID_THRESHOLD + 0.15 and len(audio) > config.SAMPLE_RATE * 1.5:
        try:
            add_sample(embed(audio))
        except Exception:
            pass
    return ok, s
