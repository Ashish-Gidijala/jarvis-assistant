"""Hand-gesture control through the webcam (MediaPipe gesture recognizer, runs locally).

  Open palm (hold)       -> play / pause media
  Swipe left / right     -> previous / next track
  Thumbs up / down       -> approve / cancel a pending permission prompt
  Pointing up (hold)     -> start listening (like push-to-talk)
  Closed fist (hold)     -> stop JARVIS talking
Only runs while gesture mode is on (the camera stays on during that time).
"""
import threading
import time
from collections import deque

import config
from core.tools import tool

_on = threading.Event()
HOLD = {"Open_Palm": 0.8, "Pointing_Up": 0.9, "Closed_Fist": 1.2, "Thumb_Up": 0.5, "Thumb_Down": 0.5}


def _act(gesture: str, voice):
    import pyautogui
    from core import ui
    from core.hotkey import pressed as ptt
    print(f"  [gesture] {gesture}")
    ui.tool("gesture", gesture.replace("_", " ").lower())
    if gesture == "Open_Palm":
        pyautogui.press("playpause")
    elif gesture == "swipe_right":
        pyautogui.press("nexttrack")
    elif gesture == "swipe_left":
        pyautogui.press("prevtrack")
    elif gesture in ("Thumb_Up", "Thumb_Down") and ui.pending.is_set():
        ui.answer["value"] = gesture == "Thumb_Up"
    elif gesture == "Pointing_Up":
        ptt.set()
    elif gesture == "Closed_Fist" and voice is not None and voice.speaking.is_set():
        voice.stop()


def _loop(voice):
    import cv2
    import mediapipe as mp
    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision
    from core import camera
    rec = vision.GestureRecognizer.create_from_options(vision.GestureRecognizerOptions(
        base_options=mp_python.BaseOptions(model_asset_path=str(config.ROOT / "models" / "gesture_recognizer.task")),
        running_mode=vision.RunningMode.VIDEO, num_hands=1, min_hand_detection_confidence=0.6))
    camera.hold(True)
    held, held_since, cooldown_until = None, 0.0, 0.0
    wrist = deque(maxlen=8)                         # (time, x) for swipe detection
    t0 = time.time()
    try:
        while _on.is_set():
            try:
                frame = camera.snapshot()
            except Exception:
                time.sleep(0.5)
                continue
            rgb = cv2.cvtColor(cv2.resize(frame, (640, 360)), cv2.COLOR_BGR2RGB)
            res = rec.recognize_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), int((time.time() - t0) * 1000))
            now = time.time()
            if not res.hand_landmarks:
                held, wrist = None, deque(maxlen=8)
                time.sleep(0.03)
                continue
            x = 1 - res.hand_landmarks[0][0].x       # mirror so "right" means your right
            wrist.append((now, x))
            name = res.gestures[0][0].category_name if res.gestures and res.gestures[0] else "None"
            score = res.gestures[0][0].score if res.gestures and res.gestures[0] else 0
            if now < cooldown_until:
                continue
            old = [p for p in wrist if now - p[0] <= 0.6]
            if len(old) >= 3 and abs(old[-1][1] - old[0][1]) > 0.35:
                _act("swipe_right" if old[-1][1] > old[0][1] else "swipe_left", voice)
                cooldown_until, held, wrist = now + 1.2, None, deque(maxlen=8)
                continue
            if name in HOLD and score > 0.6:
                if name != held:
                    held, held_since = name, now
                elif now - held_since >= HOLD[name]:
                    _act(name, voice)
                    cooldown_until, held = now + 1.5, None
            else:
                held = None
    finally:
        camera.hold(False)
        rec.close()


@tool("gesture_mode", "Turn hand-gesture control on/off. While on the webcam watches for gestures: open palm = "
                      "play/pause, swipe = next/previous track, thumbs up/down = approve/cancel a permission prompt, "
                      "point up = start listening, fist = stop talking.",
      {"on": {"type": "boolean"}}, ["on"],
      confirm=lambda on: "I'll turn on gesture control. The camera will stay on until you turn it off."
                         if on else "I'll turn off gesture control.")
def gesture_mode(on: bool):
    if not on:
        _on.clear()
        return "Gesture control off. Camera released."
    if _on.is_set():
        return "Gesture control is already on."
    from skills import languages
    _on.set()
    threading.Thread(target=_loop, args=(languages._voice,), daemon=True).start()
    return ("Gesture control on. Open palm to play or pause, swipe to change track, thumbs up or down to answer my "
            "questions, point up to talk to me, fist to make me stop talking.")
