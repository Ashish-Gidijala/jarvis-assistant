"""Focus mode (block distracting sites/apps for a while) and the posture guardian (optional webcam checks)."""
import datetime as dt
import json
import threading
import time

import config
from core.events import announce
from core.tools import tool

STATE = config.ROOT / "data" / "focus.json"
DEFAULT_BLOCK = ["youtube", "instagram", "facebook", "twitter", "x.com", "reddit", "netflix", "hotstar",
                 "primevideo", "prime video", "snapchat", "9gag"]


def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save(s):
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(s, indent=2), encoding="utf-8")


def _log_session(started: str):
    """Record finished focus sessions for the weekly report."""
    log_file = config.ROOT / "data" / "focus_log.json"
    try:
        log = json.loads(log_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        log = []
    mins = int((dt.datetime.now() - dt.datetime.fromisoformat(started)).total_seconds() // 60)
    log.append({"start": started, "end": dt.datetime.now().isoformat(timespec="minutes"), "minutes": mins})
    log_file.write_text(json.dumps(log[-500:], indent=1), encoding="utf-8")


def active() -> dict | None:
    s = _state()
    if s.get("until") and dt.datetime.fromisoformat(s["until"]) > dt.datetime.now():
        return s
    return None


def blocked_reason(tool_name: str, args: dict) -> str | None:
    """Called by the tool gate: refuse to open distracting things during focus mode."""
    s = active()
    if not s or tool_name not in ("browser_open", "open_website", "open_app", "play_music", "browser_search"):
        return None
    text = " ".join(str(v) for v in args.values()).lower()
    hit = next((b for b in s["block"] if b in text), None)
    if tool_name == "play_music" and s.get("allow_music", True):
        return None
    if hit:
        until = dt.datetime.fromisoformat(s["until"]).strftime("%I:%M %p").lstrip("0")
        return (f"Focus mode is on until {until}, and {hit} is on the block list. Tell the user politely (a little "
                "firm, JARVIS-style) and suggest getting back to work. They can say 'end focus mode' to stop it.")
    return None


@tool("focus_mode", "Start focus mode for a while: JARVIS refuses to open distracting sites/apps (YouTube, Instagram, "
                    "Netflix, etc.), closes them in its Chrome window, nudges you if you open them elsewhere, and "
                    "tells you when time's up.",
      {"minutes": {"type": "integer"}, "block": {"type": "array", "items": {"type": "string"},
                                                  "description": "Extra sites/apps to block"}},
      ["minutes"],
      confirm=lambda minutes, block=None: f"I'll start a {minutes}-minute focus session and block distractions"
                                          + (f", including {', '.join(block)}." if block else "."))
def focus_mode(minutes: int, block: list | None = None):
    until = dt.datetime.now() + dt.timedelta(minutes=minutes)
    blocklist = DEFAULT_BLOCK + [b.lower() for b in (block or [])]
    _save({"until": until.isoformat(timespec="seconds"), "block": blocklist, "started": dt.datetime.now().isoformat()})
    closed = 0
    try:
        from skills.browser import B
        if B.thread is not None and B.thread.is_alive():
            def close_tabs(b):
                n = 0
                for p in list(b.ctx.pages):
                    if any(x in p.url.lower() for x in blocklist) and len(b.ctx.pages) > 1:
                        p.close()
                        n += 1
                b.page = b.ctx.pages[-1]
                return n
            closed = B.call(close_tabs, timeout=20)
    except Exception:
        pass
    return (f"Focus mode on until {until:%I:%M %p}." + (f" Closed {closed} distracting tab(s)." if closed else "")
            + " Suggest putting the phone away.")


@tool("end_focus_mode", "End focus mode early.", confirm="I'll end focus mode.")
def end_focus_mode():
    s = _state()
    if not active():
        return "Focus mode isn't on."
    start = dt.datetime.fromisoformat(s["started"])
    _log_session(s["started"])
    _save({})
    return f"Focus mode ended after {int((dt.datetime.now() - start).total_seconds() // 60)} minutes."


def check_focus(say):
    """Proactive loop: nudge if a blocked site is in the active window; announce the end of the session."""
    s = _state()
    if not s.get("until"):
        return
    if dt.datetime.fromisoformat(s["until"]) <= dt.datetime.now():
        start = dt.datetime.fromisoformat(s["started"])
        _log_session(s["started"])
        _save({})
        say(f"Sir, your focus session is complete: {int((dt.datetime.now() - start).total_seconds() // 60)} minutes. "
            "Well done. Time for a break.")
        return
    try:
        import pygetwindow as gw
        title = (gw.getActiveWindowTitle() or "").lower()
    except Exception:
        return
    hit = next((b for b in s["block"] if b in title), None)
    if hit and time.time() - s.get("last_nudge", 0) > 300:
        s["last_nudge"] = time.time()
        _save(s)
        say(f"Sir, {hit.title()} during focus time? I'd close that and get back to it.")


# ================================================================ posture guardian
_posture = threading.Event()


def _posture_loop(baseline: tuple[float, float]):
    from core import camera
    from skills.vision import _faces
    base_y, base_h = baseline
    strikes = 0
    while _posture.is_set():
        time.sleep(config.POSTURE_CHECK_SECONDS)
        if not _posture.is_set():
            break
        try:
            frame = camera.snapshot()
            faces = _faces(frame)
        except Exception:
            continue
        if not faces:
            strikes = 0                                  # away from the desk
            continue
        f = max(faces, key=lambda f: f[2] * f[3])
        H = frame.shape[0]
        cy, fh = (f[1] + f[3] / 2) / H, f[3] / H
        slouch = cy > base_y + 0.09                      # head dropped
        leaning = fh > base_h * 1.28                     # head much closer to the screen
        strikes = strikes + 1 if (slouch or leaning) else 0
        if strikes == 2:
            announce("Sir, you're " + ("leaning in towards the screen" if leaning else "slouching")
                     + ". Shoulders back, head up.")
            strikes = 0


@tool("posture_mode", "Turn the posture guardian on/off. While on, the webcam takes a quick look every couple of "
                      "minutes and warns if the user slouches or leans too close. Turning it on calibrates to the "
                      "user's current (good) posture.",
      {"on": {"type": "boolean"}}, ["on"],
      confirm=lambda on: "I'll turn on the posture guardian. Sit up straight now so I can calibrate - the camera "
                         "will check every couple of minutes." if on else "I'll turn off the posture guardian.")
def posture_mode(on: bool):
    if not on:
        _posture.clear()
        return "Posture guardian off."
    from core import camera
    from skills.vision import _faces
    time.sleep(2)
    frame = camera.snapshot()
    faces = _faces(frame)
    if not faces:
        return "I can't see your face to calibrate. Face the camera and try again."
    f = max(faces, key=lambda f: f[2] * f[3])
    H = frame.shape[0]
    _posture.set()
    threading.Thread(target=_posture_loop, args=(((f[1] + f[3] / 2) / H, f[3] / H),), daemon=True).start()
    return f"Posture guardian on. Calibrated. I'll check every {config.POSTURE_CHECK_SECONDS // 60} minutes."
