"""Speech-to-text with faster-whisper on the GPU (falls back to CPU)."""
import os
import sys
import glob

import numpy as np


def _add_cuda_dlls():
    """Let ctranslate2 find the pip-installed cuBLAS / cuDNN DLLs on Windows."""
    for pattern in ("nvidia/*/bin",):
        for site in sys.path:
            for d in glob.glob(os.path.join(site, pattern)):
                try:
                    os.add_dll_directory(d)
                    os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]
                except (OSError, AttributeError):
                    pass


_add_cuda_dlls()
from faster_whisper import WhisperModel  # noqa: E402

import config  # noqa: E402

HINT = f"Jarvis, Friday, {config.USER_TITLE}."


class Ears:
    def __init__(self):
        try:
            self.model = WhisperModel(config.WHISPER_MODEL, device="cuda", compute_type="float16")
            self.model.transcribe(np.zeros(16000, dtype=np.float32), language="en")  # warm-up / CUDA check
            self.device = "GPU"
        except Exception:
            self.model = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8")
            self.device = "CPU"

    def transcribe_any(self, audio: np.ndarray) -> tuple[str, str]:
        """Transcribe in whatever language is spoken. Returns (text, language code)."""
        segments, info = self.model.transcribe(audio, language=None, beam_size=1, vad_filter=True,
                                               condition_on_previous_text=False)
        return " ".join(s.text for s in segments).strip(), info.language

    def transcribe(self, audio: np.ndarray) -> str:
        segments, _ = self.model.transcribe(
            audio,
            language=config.STT_LANGUAGE,
            beam_size=1,
            vad_filter=True,
            initial_prompt=HINT,
            condition_on_previous_text=False,
        )
        text = " ".join(s.text for s in segments).strip()
        # Whisper sometimes "hears" these in silence
        if text.lower().strip(" .!") in {"", "thank you", "thanks for watching", "you", "bye"}:
            return ""
        return text
