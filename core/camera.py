"""Webcam access. The camera is only switched on when a tool asks for a frame
(or while guard mode is running), and switched off again straight after."""
import os
import threading
import time

os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
import cv2  # noqa: E402

import config  # noqa: E402

_lock = threading.Lock()
_cap = None
_hold = 0          # >0 while something (guard mode) wants the camera kept open


BACKENDS = [cv2.CAP_DSHOW, cv2.CAP_MSMF]


def _read(cap, tries: int = 40):
    """Read until the camera delivers a real frame (some webcams return empty frames at first)."""
    for _ in range(tries):
        ok, frame = cap.read()
        if ok and frame is not None and frame.size:
            return frame
        time.sleep(0.05)
    return None


def _open_and_read():
    """Open the camera (trying each Windows backend) and return (cap, first good frame)."""
    global _cap
    if _cap is not None and _cap.isOpened():
        frame = _read(_cap, 10)
        if frame is not None:
            return frame
        _cap.release()
        _cap = None
    for backend in BACKENDS:
        cap = cv2.VideoCapture(config.CAMERA_INDEX, backend)
        if not cap.isOpened():
            cap.release()
            continue
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        if _read(cap) is None:                 # opened but no frames - try the next backend
            cap.release()
            continue
        for _ in range(10):                    # let auto-exposure settle, otherwise the image is dark
            cap.read()
            time.sleep(0.03)
        frame = _read(cap, 10)
        if frame is not None:
            _cap = cap
            return frame
        cap.release()
    raise RuntimeError("The camera didn't return an image. If the Windows Camera app or a video call "
                       "is using it, close that and try again.")


def _close():
    global _cap
    if _cap is not None and _hold == 0:
        _cap.release()
        _cap = None


def snapshot():
    """Return one BGR frame from the webcam."""
    with _lock:
        try:
            return _open_and_read()
        finally:
            _close()


def hold(on: bool):
    """Keep the camera open between snapshots (guard mode) or let it close."""
    global _hold
    with _lock:
        _hold = max(0, _hold + (1 if on else -1))
        if _hold == 0:
            _close()


def to_jpeg(frame, max_width: int = 1280) -> bytes:
    h, w = frame.shape[:2]
    if w > max_width:
        frame = cv2.resize(frame, (max_width, int(h * max_width / w)))
    return cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()
