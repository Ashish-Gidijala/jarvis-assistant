"""Vision: camera questions, screen questions, face recognition, guard mode (intruder alert)."""
import datetime as dt
import io
import threading
import time
from pathlib import Path

import numpy as np

import config
from core import camera
from core.events import announce
from core.tools import tool

FACES_DIR = config.ROOT / "data" / "faces"
INTRUDERS = Path.home() / "Pictures" / "JARVIS" / "Intruders"
MATCH_THRESHOLD = 0.40        # SFace cosine similarity; ~0.36 is OpenCV's recommended cut-off


# ---------------------------------------------------------------- Gemini vision
def ask_image(jpeg: bytes, question: str) -> str:
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=config.GEMINI_API_KEY, http_options=types.HttpOptions(timeout=45_000))
    prompt = (f"{question}\n\nAnswer as a helpful assistant speaking out loud: be specific and accurate, "
              "1-3 short sentences, no markdown. If you can't tell, say what you can see instead.")
    last = None
    for model in config.GEMINI_VISION_MODELS:
        try:
            r = client.models.generate_content(
                model=model, contents=[types.Part.from_bytes(data=jpeg, mime_type="image/jpeg"), prompt])
            return (r.text or "").strip()
        except Exception as e:
            last = e
    raise RuntimeError(f"Vision service unavailable: {last}")


# ---------------------------------------------------------------- faces
_det = _rec = None


def _models():
    global _det, _rec
    if _det is None:
        import cv2
        _det = cv2.FaceDetectorYN.create(str(config.ROOT / "models" / "face_detection_yunet.onnx"), "", (320, 320),
                                         score_threshold=0.8)
        _rec = cv2.FaceRecognizerSF.create(str(config.ROOT / "models" / "face_recognition_sface.onnx"), "")
    return _det, _rec


def _faces(frame):
    det, _ = _models()
    h, w = frame.shape[:2]
    det.setInputSize((w, h))
    _, faces = det.detect(frame)
    return [] if faces is None else list(faces)


def _embedding(frame, face) -> np.ndarray:
    _, rec = _models()
    feat = rec.feature(rec.alignCrop(frame, face)).flatten()
    return feat / np.linalg.norm(feat)


def _known() -> dict[str, np.ndarray]:
    FACES_DIR.mkdir(parents=True, exist_ok=True)
    return {p.stem: np.load(p) for p in FACES_DIR.glob("*.npy")}


def recognise(frame) -> list[tuple[str | None, float]]:
    """For each face in the frame: (name or None if unknown, similarity)."""
    known = _known()
    out = []
    for f in _faces(frame):
        e = _embedding(frame, f)
        best, score = None, 0.0
        for name, ref in known.items():
            s = float(np.max(ref @ e))          # ref holds several samples per person
            if s > score:
                best, score = name, s
        out.append((best if score >= MATCH_THRESHOLD else None, score))
    return out


def _who(frame) -> str:
    if not _known():
        return ""
    people = recognise(frame)
    if not people:
        return ""
    names = [n for n, _ in people if n]
    unknown = sum(1 for n, _ in people if not n)
    parts = [f"recognised: {', '.join(names)}"] if names else []
    if unknown:
        parts.append(f"{unknown} unrecognised face(s)")
    return " (Face check - " + "; ".join(parts) + ")"


# ---------------------------------------------------------------- tools
@tool("look_through_camera",
      "Take a photo with the webcam and answer a question about it - e.g. 'what am I holding', "
      "'what does this say', 'how do I look', 'what colour is this'. Use whenever the user asks you to look/see.",
      {"question": {"type": "string", "description": "What the user wants to know about what the camera sees"}},
      ["question"], confirm="I'll take a quick photo with the camera.")
def look_through_camera(question: str):
    frame = camera.snapshot()
    answer = ask_image(camera.to_jpeg(frame), question)
    return answer + _who(frame)


@tool("look_at_screen",
      "Capture the screen and answer a question about it - e.g. 'what's on my screen', 'explain this error', "
      "'summarise this page', 'what do you think of this design'.",
      {"question": {"type": "string"}}, ["question"], confirm="I'll take a look at your screen.")
def look_at_screen(question: str):
    from PIL import ImageGrab
    img = ImageGrab.grab()                      # primary screen
    img.thumbnail((1600, 1600))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=85)
    return ask_image(buf.getvalue(), question)


@tool("register_face",
      "Learn a person's face so they can be recognised later (for greetings and guard mode). "
      "The person should look at the camera for about 3 seconds.",
      {"name": {"type": "string", "description": "Person's name, e.g. 'Pepper'"}}, ["name"],
      confirm=lambda name: f"I'll use the camera for about three seconds to learn {name}'s face. Please look at the screen.")
def register_face(name: str):
    samples = []
    camera.hold(True)
    try:
        end = time.time() + 4
        while time.time() < end and len(samples) < 10:
            frame = camera.snapshot()
            faces = _faces(frame)
            if len(faces) == 1:
                samples.append(_embedding(frame, faces[0]))
            time.sleep(0.25)
    finally:
        camera.hold(False)
    if len(samples) < 3:
        return "Couldn't get a clear view of exactly one face. Make sure the face is well lit and alone in frame, then try again."
    key = name.strip().title()
    FACES_DIR.mkdir(parents=True, exist_ok=True)
    np.save(FACES_DIR / f"{key}.npy", np.stack(samples))
    return f"Learned {key}'s face from {len(samples)} samples."


@tool("forget_face", "Delete a person's saved face.", {"name": {"type": "string"}}, ["name"],
      confirm=lambda name: f"I'll delete the saved face for {name}.")
def forget_face(name: str):
    p = FACES_DIR / f"{name.strip().title()}.npy"
    if not p.exists():
        return f"No saved face for {name}."
    p.unlink()
    return f"Forgot {name}'s face."


@tool("list_known_faces", "List the people whose faces have been learned.")
def list_known_faces():
    k = _known()
    return ("Known faces: " + ", ".join(k)) if k else "No faces learned yet."


# ---------------------------------------------------------------- guard mode
_guard = threading.Event()


def _guard_loop():
    camera.hold(True)
    unknown_streak, last_alert = 0, 0.0
    try:
        while _guard.is_set():
            try:
                frame = camera.snapshot()
                people = recognise(frame)
            except Exception as e:
                announce(f"Sir, guard mode stopped: {e}")
                _guard.clear()
                break
            strangers = [p for p in people if p[0] is None]
            unknown_streak = unknown_streak + 1 if strangers else 0
            if unknown_streak >= 2 and time.time() - last_alert > 60:    # seen twice in a row
                import cv2
                INTRUDERS.mkdir(parents=True, exist_ok=True)
                path = INTRUDERS / f"intruder_{dt.datetime.now():%Y%m%d_%H%M%S}.jpg"
                cv2.imwrite(str(path), frame)
                announce("Alert, sir. Someone I don't recognise is at your laptop. I've taken a photo.")
                last_alert = time.time()
            time.sleep(2)
    finally:
        camera.hold(False)


@tool("guard_mode",
      "Turn intruder-alert guard mode on or off. While on, the webcam watches for faces every few seconds; "
      "if an unrecognised person appears, it takes a photo (saved to Pictures\\JARVIS\\Intruders) and raises an alert.",
      {"on": {"type": "boolean"}}, ["on"],
      confirm=lambda on: "I'll switch on guard mode. The camera will stay on and watch for strangers."
                         if on else "I'll switch off guard mode.")
def guard_mode(on: bool):
    if on:
        if not _known():
            return "I need to learn your face first so I know who isn't a stranger. Ask me to register your face."
        if _guard.is_set():
            return "Guard mode is already on."
        _guard.set()
        threading.Thread(target=_guard_loop, daemon=True).start()
        return "Guard mode on. Watching for unrecognised faces."
    if not _guard.is_set():
        return "Guard mode is already off."
    _guard.clear()
    return "Guard mode off. Camera released."


def greet_by_face() -> str | None:
    """Startup greeting: returns the recognised owner's name, if any (used when config.FACE_GREETING is on)."""
    if not _known():
        return None
    try:
        names = [n for n, _ in recognise(camera.snapshot()) if n]
    except Exception:
        return None
    return names[0] if names else None
