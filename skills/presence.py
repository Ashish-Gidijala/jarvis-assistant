"""Presence mode (opt-in, camera on only while it runs): JARVIS knows when you're at the laptop.

  walk away       -> media paused after PRESENCE_AWAY_SECONDS, laptop locked after PRESENCE_LOCK_SECONDS,
                     alerts are held instead of spoken to an empty room
  come back       -> "Welcome back, sir" + anything that came in while you were away; media resumes
  look away       -> a playing video pauses; look back and it resumes (PRESENCE_LOOK_AWAY_PAUSE)
Face detection runs locally (YuNet, ~1 frame/second). Nothing is recorded or saved.
"""
import asyncio
import ctypes
import threading
import time

import numpy as np

import config
from core import events
from core.tools import tool

_on = threading.Event()
STATE = {"present": True, "since": time.time(), "paused_by_us": False, "locked": False, "looking": True}


# ---------------------------------------------------------------- media (Windows media session)
async def _session():
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M
    mgr = await M.request_async()
    return mgr.get_current_session()


def media_playing() -> tuple[bool, str]:
    async def run():
        s = await _session()
        if not s:
            return False, ""
        info = s.get_playback_info()
        return int(info.playback_status) == 4, s.source_app_user_model_id or ""   # 4 = Playing
    try:
        return asyncio.run(run())
    except Exception:
        return False, ""


def media(action: str) -> bool:
    async def run():
        s = await _session()
        if not s:
            return False
        return await (s.try_pause_async() if action == "pause" else s.try_play_async())
    try:
        return bool(asyncio.run(run()))
    except Exception:
        return False


# ---------------------------------------------------------------- face / gaze
def _looking(face) -> bool:
    """YuNet landmarks: right eye, left eye, nose, mouth corners. Nose far off the eye midline = head turned."""
    rx, ry, lx, ly, nx, ny = face[4], face[5], face[6], face[7], face[8], face[9]
    eye_dist = max(1.0, float(np.hypot(lx - rx, ly - ry)))
    yaw = (nx - (rx + lx) / 2) / eye_dist
    pitch = (ny - (ry + ly) / 2) / eye_dist
    return abs(yaw) < 0.32 and 0.25 < pitch < 1.25


def _lock_pc():
    ctypes.windll.user32.LockWorkStation()


def _away_actions(away_for: float):
    if away_for >= config.PRESENCE_AWAY_SECONDS and not STATE["paused_by_us"]:
        playing, _ = media_playing()
        if playing and media("pause"):
            STATE["paused_by_us"] = True
            print("  [presence: paused media - you're away]")
        events.hold(True)
    if away_for >= config.PRESENCE_LOCK_SECONDS and not STATE["locked"]:
        STATE["locked"] = True
        print("  [presence: locking - you're away]")
        _lock_pc()


def _came_back(away_for: float):
    held = events.hold(False)
    if STATE["paused_by_us"]:
        media("play")
        STATE["paused_by_us"] = False
    STATE["locked"] = False
    if away_for >= 120:
        mins = int(away_for // 60)
        msg = f"Welcome back, sir. You were away {mins} minute{'s' if mins != 1 else ''}."
        if held:
            msg += f" While you were gone: " + " ".join(held[:5])
        events.announce(msg)
    else:
        for h in held:
            events.announce(h)


def _loop():
    from core import camera
    from skills.vision import _faces
    camera.hold(True)
    last_seen = time.time()
    look_away_since = None
    try:
        while _on.is_set():
            try:
                frame = camera.snapshot()
            except Exception:
                time.sleep(2)
                continue
            faces = _faces(frame)
            now = time.time()
            present = bool(faces)          # (strangers at the laptop are guard mode's job)
            if present:
                if not STATE["present"]:
                    _came_back(now - STATE["since"])
                    STATE.update(present=True, since=now)
                last_seen = now
                if config.PRESENCE_LOOK_AWAY_PAUSE:
                    looking = any(_looking(f) for f in faces)
                    if not looking:
                        look_away_since = look_away_since or now
                        if now - look_away_since > 4 and not STATE["paused_by_us"]:
                            playing, app = media_playing()
                            if playing and any(k in app.lower() for k in ("chrome", "edge", "firefox", "vlc", "brave",
                                                                         "netflix", "prime", "media", "video")):
                                if media("pause"):
                                    STATE["paused_by_us"] = True
                                    print("  [presence: paused video - you looked away]")
                    else:
                        look_away_since = None
                        if STATE["paused_by_us"]:
                            media("play")
                            STATE["paused_by_us"] = False
            else:
                look_away_since = None
                if STATE["present"] and now - last_seen > 3:
                    STATE.update(present=False, since=last_seen)
                if not STATE["present"]:
                    _away_actions(now - STATE["since"])
            time.sleep(1.0)
    finally:
        camera.hold(False)
        held = events.hold(False)
        for h in held:
            events.announce(h)


@tool("presence_mode",
      "Turn presence mode on/off. While on, the webcam checks (locally, ~once a second) whether the user is at the "
      "laptop: it pauses media and locks the laptop when he walks away, holds alerts until he's back, greets him "
      "when he returns, and pauses videos while he looks away.",
      {"on": {"type": "boolean"}}, ["on"],
      confirm=lambda on: ("I'll turn on presence mode. The camera will stay on, checking locally whether you're "
                          "here, until you turn it off" if on else None))
def presence_mode(on: bool):
    if not on:
        _on.clear()
        return "Presence mode off. Camera released."
    if _on.is_set():
        return "Presence mode is already on."
    _on.set()
    STATE.update(present=True, since=time.time(), paused_by_us=False, locked=False)
    threading.Thread(target=_loop, daemon=True, name="presence").start()
    return (f"Presence mode on. I'll pause media after {config.PRESENCE_AWAY_SECONDS} seconds away, lock the laptop "
            f"after {config.PRESENCE_LOCK_SECONDS}, and pause videos when you look away.")
