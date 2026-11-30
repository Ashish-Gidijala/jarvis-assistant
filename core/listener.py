"""Microphone listener: waits for speech, returns one spoken phrase as audio."""
import collections
import queue
import time

import numpy as np
import sounddevice as sd

import config
from core import ui

FRAME_MS = 30
FRAME = int(config.SAMPLE_RATE * FRAME_MS / 1000)
ECHO_TAIL = 0.5      # seconds after JARVIS stops talking during which the mic still hears his voice (room / HDMI lag)


class Listener:
    def __init__(self, voice=None):
        self.voice = voice              # used to ignore the mic while the assistant is talking
        self.q: "queue.Queue[np.ndarray]" = queue.Queue()
        self.noise = 0.004              # adaptive background-noise level
        self.recent = collections.deque(maxlen=20)   # last ~0.6 s of mic audio (for barge-in)
        self.barge_run = 0
        self.carry: list | None = None  # audio of an interruption, handed to the next listen()
        self.prev_rms, self.clap_cand, self.claps = 0.0, None, []   # clap-to-wake state
        self.stream = sd.InputStream(
            samplerate=config.SAMPLE_RATE, channels=1, dtype="float32",
            blocksize=FRAME, callback=self._cb,
        )
        self.stream.start()

    def _cb(self, indata, frames, t, status):
        self.q.put(indata[:, 0].copy())

    def _drain(self):
        while not self.q.empty():
            self.q.get_nowait()

    def _clap(self, rms: float) -> bool:
        """Detect a double clap: two sharp, very short sounds 0.15-0.9 s apart. Returns True on the second clap."""
        now = time.time()
        loud = max(self.noise * 12, config.CLAP_LEVEL)
        if self.clap_cand is None:
            if rms > loud and self.prev_rms < loud * 0.25:           # sudden onset from quiet
                self.clap_cand = (now, rms, 0)
        else:
            t, peak, n = self.clap_cand
            n += 1
            if rms < peak * 0.3:                                     # died away fast -> it was a clap
                self.clap_cand = None
                self.claps = [c for c in self.claps if now - c < 1.2] + [t]
                if len(self.claps) >= 2 and 0.15 <= self.claps[-1] - self.claps[-2] <= 0.9:
                    self.claps = []
                    self.prev_rms = rms
                    return True
            elif n >= 5:                                             # still loud after 150 ms -> not a clap
                self.clap_cand = None
            else:
                self.clap_cand = (t, max(peak, rms), n)
        self.prev_rms = rms
        return False

    def reset_barge(self):
        self._drain()
        self.recent.clear()
        self.barge_run = 0
        self.carry = None
        self._wbuf = np.zeros(0, np.int16)
        try:
            from core.wake import live_detector
            live_detector().reset()
        except Exception:
            pass

    def check_wake_barge(self) -> bool:
        """While speaking through speakers: True when the user says "Jarvis" over us (our own voice won't match)."""
        try:
            from core.wake import live_detector
            det = live_detector()
        except Exception:
            return False
        buf = getattr(self, "_wbuf", np.zeros(0, np.int16))
        while not self.q.empty():
            f = self.q.get_nowait()
            self.recent.append(f)
            buf = np.concatenate([buf, (np.clip(f, -1, 1) * 32767).astype(np.int16)])
        hit = False
        while len(buf) >= 1280 and not hit:
            if float(det.predict(buf[:1280])["hey_jarvis"]) >= config.WAKE_BARGE_THRESHOLD:
                hit = True
            buf = buf[1280:]
        self._wbuf = buf
        if hit:
            self.carry = None            # the command comes after the name - listen fresh
            det.reset()
        return hit

    def check_barge_in(self) -> bool:
        """Called while the assistant is speaking: True once the user has been talking loudly for ~0.25 s."""
        level = max(self.noise * 6, config.BARGE_IN_LEVEL)
        while not self.q.empty():
            f = self.q.get_nowait()
            self.recent.append(f)
            loud = float(np.sqrt(np.mean(f ** 2))) > level
            self.barge_run = self.barge_run + 1 if loud else max(0, self.barge_run - 1)
            if self.barge_run >= 8:
                self.carry = list(self.recent)     # keep what the user said so far
                return True
        return False

    def listen(self, timeout: float | None = None, max_seconds: float = 15.0,
               should_abort=None, end_silence_ms: int = 800) -> np.ndarray | None:
        """Block until a phrase is spoken. Returns None if `timeout` passes with no speech,
        or if `should_abort()` becomes true while nobody is talking (e.g. a reminder is due)."""
        pre_roll = collections.deque(maxlen=int(400 / FRAME_MS))
        voiced, silent, started = [], 0, False
        speech_run = 0
        t0 = time.time()
        if self.carry:                  # the user interrupted us: continue from what they already said
            voiced, started, self.carry = self.carry, True, None
        else:
            self._drain()

        from core import live
        while True:
            frame = self.q.get()
            if live.active.is_set() or live._pending:      # a live session owns the microphone
                return None
            if (self.voice is not None and (self.voice.speaking.is_set() or
                                            time.time() - getattr(self.voice, "last_end", 0) < ECHO_TAIL)) \
                    or ui.mic_paused.is_set():
                pre_roll.clear()
                if not started and should_abort is not None and should_abort():
                    return None
                continue
            rms = float(np.sqrt(np.mean(frame ** 2)))
            threshold = max(self.noise * 3.0, 0.012)
            is_speech = rms > threshold

            if not started:
                # slowly track background noise when nobody is talking
                if not is_speech:
                    self.noise = 0.95 * self.noise + 0.05 * rms
                pre_roll.append(frame)
                if config.CLAP_WAKE and self._clap(rms):     # double clap = listen now (like push-to-talk)
                    from core.hotkey import pressed
                    pressed.set()
                    return None
                if self.clap_cand is not None:               # possible clap in progress: don't start recording yet
                    continue
                speech_run = speech_run + 1 if is_speech else 0
                if speech_run >= 3:                       # ~90 ms of sound -> start recording
                    started = True
                    voiced = list(pre_roll)
                elif timeout is not None and time.time() - t0 > timeout:
                    return None
                elif should_abort is not None and should_abort():
                    return None
            else:
                voiced.append(frame)
                silent = 0 if is_speech else silent + 1
                if silent * FRAME_MS >= end_silence_ms or len(voiced) * FRAME_MS >= max_seconds * 1000:
                    audio = np.concatenate(voiced)
                    if len(audio) < config.SAMPLE_RATE * 0.4:  # too short to be words
                        started, voiced, silent, speech_run = False, [], 0, 0
                        continue
                    return audio
