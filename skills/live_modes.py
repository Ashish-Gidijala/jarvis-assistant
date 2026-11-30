"""Tools for live mode (real-time video conversation) and natural voice mode (native speech-to-speech)."""
import json

import config
from core import live
from core.tools import tool

STATE = config.ROOT / "data" / "live_state.json"


def natural_default() -> bool:
    try:
        return bool(json.loads(STATE.read_text(encoding="utf-8")).get("always"))
    except (OSError, json.JSONDecodeError):
        return False


def _set_default(on: bool):
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps({"always": on}), encoding="utf-8")


def _persona() -> str:
    from skills.protocols import _persona
    return _persona.get("name", config.DEFAULT_PERSONA)


@tool("live_mode",
      "Start LIVE MODE: a real-time spoken conversation where JARVIS continuously sees the user's webcam or screen "
      "and talks naturally - 'watch me cook', 'look at my screen while I code', 'help me fix this, I'll show you', "
      "'go live'. The user can interrupt any time; it ends when he says goodbye or 'stop live mode'.",
      {"view": {"type": "string", "enum": ["camera", "screen"], "description": "What JARVIS should watch"}}, ["view"],
      confirm=lambda view="camera": (f"I'll go live and watch your {'camera' if view == 'camera' else 'screen'} "
                                     "continuously until you end it"))
def live_mode(view: str = "camera"):
    if live.active.is_set():
        s = live.current["s"]
        if s:
            s.view = view
        return f"Already live - switched to watching the {view}."
    live.request(view, _persona())
    return (f"Live mode will start right after you speak. Tell the user in ONE short sentence that you're going live "
            f"on the {view} and he can just talk; say goodbye to end.")


@tool("natural_voice_mode",
      "Natural voice mode: switch to real-time native speech conversation (more human: natural intonation, laughs, "
      "instant back-and-forth, interruptions). 'always'=true makes every wake-up use it from now on; on=false turns "
      "it off / back to the normal voice.",
      {"on": {"type": "boolean"}, "always": {"type": "boolean", "description": "Use it for every conversation from now on"}},
      ["on"])
def natural_voice_mode(on: bool, always: bool = False):
    if not on:
        _set_default(False)
        if live.active.is_set() and live.current["s"]:
            live.current["s"].stop()
        return "Natural voice mode off - back to the normal voice pipeline."
    if always:
        _set_default(True)
    if not live.active.is_set():
        live.request("none", _persona())
    return ("Natural voice mode starting" + (" (and it's now the default for every conversation)" if always else "")
            + ". Tell the user in one short sentence; the session ends after a minute of silence or when he says goodbye.")
