"""Text-to-speech with Kokoro (runs locally).

Natural-sounding speech: text is normalised for speaking (units, money, symbols), voices can be blended
("bm_george:0.6,bm_fable:0.4"), and replies are spoken in phrase-sized chunks for natural intonation -
the first sentence alone so speech still starts quickly.
"""
import json
import queue
import re
import threading
import time

import numpy as np
import sounddevice as sd
from kokoro_onnx import Kokoro

import config
from core.speech_text import chunks, normalise

VOICE_FILE = config.ROOT / "data" / "voices.json"


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?```", " I've put the code on screen, sir. ", text, flags=re.S)
    text = re.sub(r"(?m)^\s*(?:[-•]|\d+[.)])\s+", "", text)   # list bullets / numbering
    text = re.sub(r"[*_#`>|]", "", text)
    text = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", text)      # markdown links -> label
    text = re.sub(r"https?://\S+", "the link", text)
    return normalise(re.sub(r"\s+", " ", text).strip())


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?;:])\s+", text)
    return [p for p in (s.strip() for s in parts) if p]


HEADPHONES = re.compile(r"headphone|headset|earphone|earbud|\bbuds\b|airpods|hands-?free|rockerz|airdopes|"
                        r"\bwh-|\bwf-|jabra|bose qc|sennheiser|beats", re.I)


def output_is_speakers() -> bool:
    """True unless the output is clearly headphones. (Monitor / TV / HDMI speakers like "ED270 Z" don't say
    "speaker" in their name - treating them as headphones made JARVIS interrupt himself with his own voice.)"""
    mode = getattr(config, "AUDIO_OUTPUT", "auto")
    if mode in ("speakers", "headphones"):
        return mode == "speakers"
    try:
        return not HEADPHONES.search(sd.query_devices(kind="output")["name"])
    except Exception:
        return True


def saved_voices() -> dict:
    try:
        return json.loads(VOICE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_voice(persona: str, spec: str, speed: float):
    v = saved_voices()
    v[persona] = {"voice": spec, "speed": speed}
    VOICE_FILE.parent.mkdir(exist_ok=True)
    VOICE_FILE.write_text(json.dumps(v, indent=2), encoding="utf-8")


SELF_NAME = re.compile(r"j\.?\s?a\.?\s?r\.?\s?v\.?\s?i\.?\s?s|jarvis|friday|f\.r\.i\.d\.a\.y", re.I)


class Voice:
    def __init__(self):
        self.kokoro = Kokoro(str(config.KOKORO_MODEL), str(config.KOKORO_VOICES))
        self.speaking = threading.Event()
        self._stop = threading.Event()
        self.muted = False
        self.interrupt_check = None     # set by main.py: returns True when the user talks over us
        self.wake_interrupt_check = None  # set by main.py: True when "Jarvis" is heard (works over speakers)
        self.interrupted = False
        self._lock = threading.Lock()   # one utterance at a time (streamed replies, permission questions...)
        self.level_cb = None            # set by main.py: receives the voice loudness (dashboard animation)
        self._styles: dict[str, np.ndarray] = {}
        self.last_end = 0.0             # when the last utterance finished (the mic ignores the echo tail after it)

    def style(self, spec: str):
        """'bm_george' or a blend like 'bm_george:0.6,bm_fable:0.4' -> voice name or blended style vector."""
        if ":" not in spec and "," not in spec:
            return spec
        if spec not in self._styles:
            parts = []
            for item in spec.split(","):
                name, _, w = item.partition(":")
                parts.append((name.strip(), float(w) if w else 1.0))
            total = sum(w for _, w in parts)
            self._styles[spec] = sum((w / total) * self.kokoro.get_voice_style(n) for n, w in parts)
        return self._styles[spec]

    def persona_voice(self, persona: str) -> tuple[str, float]:
        p = config.PERSONAS[persona]
        s = saved_voices().get(persona, {})
        return s.get("voice", p["voice"]), s.get("speed", p["speed"])

    def stop(self):
        """Interrupt current speech."""
        self._stop.set()
        sd.stop()

    def say(self, text: str, persona: str):
        spec, speed = self.persona_voice(persona)
        text = clean_for_speech(text)
        self._speak(chunks(text), self.style(spec), speed, "en-gb")

    def say_raw(self, text: str, voice: str, lang: str, speed: float = 1.0):
        """Speak in any Kokoro voice/language (used for translations and voice previews)."""
        self._speak(split_sentences(text.strip()), self.style(voice), speed, lang)

    def say_stream(self, sentences, persona: str):
        """Speak text while it is still being written: `sentences` yields pieces as the AI produces them."""
        spec, speed = self.persona_voice(persona)

        def pieces():
            for s in sentences:
                for c in chunks(clean_for_speech(s)):
                    if c.strip():
                        yield c
        self._speak(pieces(), self.style(spec), speed, "en-gb")

    def _speak(self, parts, voice, speed: float, lang: str):
        with self._lock:
            self._speak_locked(parts, voice, speed, lang)

    def _speak_locked(self, parts, voice, speed: float, lang: str):
        """Generate phrases in a background thread and play them through ONE continuous audio stream,
        so there are no gaps or clicks between phrases (the old one-clip-per-phrase approach stalled
        mid-sentence whenever the next phrase wasn't generated in time). `parts` may be a list or a
        generator that is still producing text (streamed replies)."""
        if isinstance(parts, list):
            parts = [p for p in parts if p.strip()]
            if not parts:
                return
        if self.muted:
            for _ in parts:                                   # drain a stream so the producer isn't stuck
                pass
            return
        self._stop.clear()
        self.interrupted = False
        self.speaking.set()
        if not config.BARGE_IN:
            check = None
        elif not output_is_speakers():
            check = self.interrupt_check          # headphones: any speech interrupts
        else:
            check = self.wake_interrupt_check     # speakers: our own voice echoes, so only "Jarvis" interrupts
        SR = 24000                                        # Kokoro's output sample rate
        pending: "queue.Queue[np.ndarray | None]" = queue.Queue()
        state = {"buf": np.zeros(0, np.float32), "pos": 0, "produced_all": False, "level": 0.0, "started": False,
                 "says_name": False}

        def produce():
            for part in parts:
                if self._stop.is_set():
                    break
                if SELF_NAME.search(part):                    # he says his own name: the wake-word detector
                    state["says_name"] = True                 # would hear it, so "Jarvis" can't interrupt now
                samples, _ = self.kokoro.create(part, voice=voice, speed=speed, lang=lang,
                                                sentence_pause=0.32, clause_pause=0.12)
                pending.put(np.concatenate([samples.astype(np.float32), np.zeros(int(SR * 0.15), np.float32)]))
            pending.put(None)

        def callback(outdata, frames, t, status):
            out = outdata[:, 0]
            filled = 0
            while filled < frames:
                if state["pos"] >= len(state["buf"]):        # current phrase used up: take the next one
                    try:
                        nxt = pending.get_nowait()
                    except queue.Empty:
                        break                                 # next phrase not ready yet: play silence
                    if nxt is None:
                        state["produced_all"] = True
                        break
                    state["buf"], state["pos"] = nxt, 0
                n = min(frames - filled, len(state["buf"]) - state["pos"])
                out[filled:filled + n] = state["buf"][state["pos"]:state["pos"] + n]
                state["pos"] += n
                filled += n
            out[filled:] = 0
            if filled:
                state["level"] = float(np.sqrt(np.mean(out[:filled] ** 2)))
            if state["produced_all"] and state["pos"] >= len(state["buf"]):
                raise sd.CallbackStop

        threading.Thread(target=produce, daemon=True).start()
        try:
            first = pending.get()                             # wait for the first phrase, then start streaming
            if first is None or self._stop.is_set():
                return
            state["buf"] = first
            stream = sd.OutputStream(samplerate=SR, channels=1, dtype="float32", blocksize=1024,
                                     latency="high", callback=callback)
            with stream:
                while stream.active and not self._stop.is_set():
                    if check is self.wake_interrupt_check and state["says_name"]:
                        check = None                          # never let his own "Jarvis" stop him
                    if check and check():                     # the user started talking - stop and listen
                        self.interrupted = True
                        self._stop.set()
                        break
                    if self.level_cb:                         # drives the arc reactor pulse (non-blocking)
                        self.level_cb(state["level"] * 5)
                    time.sleep(0.05)
                if self._stop.is_set():
                    stream.abort()
        finally:
            self.last_end = time.time()
            self.speaking.clear()
