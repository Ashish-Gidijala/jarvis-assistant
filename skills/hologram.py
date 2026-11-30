"""Holographic interface: a full-screen 3D display controlled with your hands in the air (webcam + MediaPipe, local).

Pinch to grab a panel and move it, swipe a panel away, two-hand pinch to zoom/rotate, open palm to reset,
fist to close. The camera is on only while the hologram is open. Mouse works too.
"""
import threading
import time

import psutil

import config
from core.tools import tool

_on = threading.Event()
_win = {"w": None}


class HoloApi:
    def close(self):
        close_hologram()


def _send(js: str):
    w = _win["w"]
    if w is not None:
        try:
            w.evaluate_js(js)
        except Exception:
            pass


def _tracker():
    import json
    import cv2
    import mediapipe as mp
    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision
    from core import camera
    rec = vision.GestureRecognizer.create_from_options(vision.GestureRecognizerOptions(
        base_options=mp_python.BaseOptions(model_asset_path=str(config.ROOT / "models" / "gesture_recognizer.task")),
        running_mode=vision.RunningMode.VIDEO, num_hands=2, min_hand_detection_confidence=0.55,
        min_tracking_confidence=0.5))
    camera.hold(True)
    t0 = time.time()
    smooth: dict[int, tuple[float, float]] = {}
    try:
        while _on.is_set():
            try:
                frame = camera.snapshot()
            except Exception:
                time.sleep(0.3)
                continue
            rgb = cv2.cvtColor(cv2.resize(frame, (640, 360)), cv2.COLOR_BGR2RGB)
            res = rec.recognize_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb),
                                          int((time.time() - t0) * 1000))
            out = []
            for i, lm in enumerate(res.hand_landmarks or []):
                thumb, index, wrist, mid = lm[4], lm[8], lm[0], lm[9]
                size = max(1e-3, ((wrist.x - mid.x) ** 2 + (wrist.y - mid.y) ** 2) ** 0.5)
                pinch = (((thumb.x - index.x) ** 2 + (thumb.y - index.y) ** 2) ** 0.5) / size < 0.32
                # point between thumb and index, mirrored; stretch the middle of the camera view to the whole screen
                x = 1 - (thumb.x + index.x) / 2
                y = (thumb.y + index.y) / 2
                x, y = min(1, max(0, (x - 0.15) / 0.7)), min(1, max(0, (y - 0.12) / 0.65))
                px, py = smooth.get(i, (x, y))
                x, y = px + (x - px) * 0.55, py + (y - py) * 0.55          # light smoothing against jitter
                smooth[i] = (x, y)
                g = res.gestures[i][0].category_name if res.gestures and len(res.gestures) > i and res.gestures[i] else ""
                out.append({"x": round(x, 4), "y": round(y, 4), "pinch": pinch, "gesture": g})
            if not out:
                smooth.clear()
            _send(f"window.holo && holo.hands({json.dumps(out)})")
    finally:
        camera.hold(False)
        rec.close()


def _feeder():
    import json
    from skills import web
    slow = {"t": 0}
    while _on.is_set():
        d = {"system": {"cpu": psutil.cpu_percent(None), "ram": psutil.virtual_memory().percent}}
        b = psutil.sensors_battery()
        if b:
            d["system"]["battery"] = b.percent
        try:
            from skills.tasks import TASKS
            d["tasks"] = [{"goal": t["goal"], "status": t["status"],
                           "elapsed": int((t.get("finished") or time.time()) - t["started"])}
                          for t in sorted(TASKS.values(), key=lambda t: t["started"], reverse=True)[:4]]
        except Exception:
            pass
        if time.time() - slow["t"] > 600:
            slow["t"] = time.time()
            for key, fn in (("weather", lambda: web.get_weather()),
                            ("news", lambda: [h.lstrip("- ").rsplit(" (", 1)[0] for h in web.get_news(None, 4).splitlines()[:4]]),
                            ("events", _events)):
                try:
                    d[key] = fn()
                except Exception as e:
                    d[key] = f"(unavailable: {type(e).__name__})" if key != "news" else []
        _send(f"window.holo && holo.data({json.dumps(d, default=str)})")
        time.sleep(3)


def _events() -> str:
    from skills import google_services as gs
    if not gs.connected():
        return "Google Calendar not connected."
    return gs.list_events()[:400]


def open_page(page: str, title: str, feeder=None, hands: bool = True):
    """Open a full-screen holographic page (hologram, knowledge graph...) with optional data feed + hand tracking."""
    import webview
    if _on.is_set():
        close_hologram()
        time.sleep(0.5)
    _on.set()
    w = webview.create_window(title, str(config.ROOT / "ui" / page), js_api=HoloApi(), fullscreen=True,
                              background_color="#02060a")
    _win["w"] = w
    w.events.closed += lambda: _on.clear()
    time.sleep(1.5)                                     # let the page load before streaming into it
    if feeder:
        threading.Thread(target=feeder, daemon=True, name="holo-data").start()
    if hands:
        threading.Thread(target=_tracker, daemon=True, name="holo-hands").start()


def close_hologram():
    _on.clear()
    w, _win["w"] = _win["w"], None
    if w is not None:
        try:
            w.destroy()
        except Exception:
            pass


@tool("hologram_mode",
      "Open or close the holographic 3D interface - a full-screen display of floating panels (time, weather, system, "
      "schedule, background tasks, news) controlled by hand gestures in the air via the webcam: pinch to grab, swipe "
      "to dismiss, two hands to zoom/rotate, open palm to reset, fist to close.",
      {"on": {"type": "boolean"}}, ["on"],
      confirm=lambda on: ("I'll open the hologram. The camera will track your hands until you close it" if on else None))
def hologram_mode(on: bool):
    if not on:
        close_hologram()
        return "Hologram closed. Camera released."
    if _on.is_set():
        return "The hologram is already open."
    try:
        import webview
        from core import ui
        if ui.window is None:
            return "The hologram needs the dashboard (start JARVIS normally, not in text/no-UI mode)."
    except ImportError:
        return "pywebview isn't available."
    open_page("hologram.html", "J.A.R.V.I.S. Hologram", _feeder)
    return ("Hologram online. Pinch to grab a panel, swipe to send it away, two hands to zoom and rotate, open palm "
            "to reset, and a fist to close it.")
