"""Protocols: named setups of several steps ("Initiate House Party Protocol"). Common steps (open/close apps, window
layouts, snapping, volume, brightness, notifications, minimise all, say, wait) run instantly without the LLM; anything
else is handed to a worker brain. Risky steps still ask, like any other request."""
import json
import re
import time

import config
from core.events import progress
from core.tools import tool

FILE = config.ROOT / "data" / "protocols.json"
DEFAULTS = {
    "work": ["Open Visual Studio Code", "Open Google Chrome", "Arrange: Chrome left, VS Code right",
             "Set the volume to 30 percent", "Tell me today's calendar and any unread emails"],
    "house party": ["Notifications off", "Set the volume to 80 percent", "Play a party hits playlist on YouTube",
                    "Say: House party protocol engaged, sir. Try not to break anything."],
    "focus": ["Close WhatsApp", "Notifications off", "Set the volume to 20 percent", "Play lofi focus music on YouTube",
              "Set a 50 minute timer for a focus session"],
    "clean slate": ["Minimise all windows", "Notifications off", "Set the volume to 25 percent",
                    "Say: Clean slate, sir. Desktop cleared and notifications muted."],
    "back to normal": ["Notifications on", "Set the volume to 50 percent", "Say: Back to normal, sir."],
    "goodnight": ["Close Google Chrome", "Notifications on", "Set the brightness to 30 percent",
                  "Tell me my reminders for tomorrow"],
}
NEW_DEFAULTS_V2 = ("clean slate", "back to normal")      # added to existing protocol files once
OLD_DEFAULTS = {
    "work": ["Open Visual Studio Code", "Open Google Chrome", "Set the volume to 30 percent",
             "Tell me today's calendar and any unread emails"],
    "house party": ["Set the volume to 80 percent", "Play a party hits playlist on YouTube"],
    "focus": ["Close WhatsApp", "Set the volume to 20 percent", "Play lofi focus music on YouTube",
              "Set a 50 minute timer for a focus session"],
    "goodnight": ["Close Google Chrome", "Set the brightness to 30 percent", "Tell me my reminders for tomorrow"],
}

_persona = {"name": config.DEFAULT_PERSONA}      # updated by main.py so steps speak in the active persona


def _load() -> dict:
    try:
        p = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        FILE.parent.mkdir(exist_ok=True)
        _save(dict(DEFAULTS, _v=3))
        return dict(DEFAULTS)
    if p.get("_v", 1) < 3:                       # one-time upgrade: new default protocols, keep the user's own
        for k in NEW_DEFAULTS_V2:
            p.setdefault(k, DEFAULTS[k])
        for k, old in OLD_DEFAULTS.items():      # upgrade built-ins only if the user never edited them
            if p.get(k) == old:
                p[k] = DEFAULTS[k]
        p["_v"] = 3
        _save(p)
    return {k: v for k, v in p.items() if not k.startswith("_")}


def _save(p: dict):
    FILE.write_text(json.dumps(p, indent=2, ensure_ascii=False), encoding="utf-8")


def _save_user(p: dict):
    _save(dict(p, _v=3))


def _find(name: str):
    p = _load()
    key = name.lower().replace("protocol", "").strip()
    return (key, p[key]) if key in p else next(((k, v) for k, v in p.items() if key in k or k in key), (None, None))


def _confirm_text(name: str):
    key, steps = _find(name)
    if not steps:
        return f"run the {name} protocol"
    return (f"Initiating {key} protocol: {'; '.join(steps)}.", "\n".join(f"  {i + 1}. {s}" for i, s in enumerate(steps)))


# ---------------------------------------------------------------- fast steps
NUM = r"(\d{1,3})\s*(?:%|percent)?"


def _arrangement(spec: str) -> list[dict]:
    """'Chrome left, VS Code right' / 'Code on the right and Chrome on the left' -> [{app, position}]."""
    from skills.workspace import POSITIONS
    names = sorted(list(POSITIONS) + ["maximize", "maximise", "minimize", "minimise", "full screen", "fullscreen"],
                   key=len, reverse=True)
    pos_rx = "|".join(re.escape(n).replace(r"\-", "[- ]") for n in names)
    out = []
    for part in re.split(r",|;|\band\b", spec):
        m = re.match(rf"\s*(.+?)\s+(?:on\s+the\s+|to\s+the\s+|in\s+the\s+|at\s+the\s+|on\s+|to\s+)?({pos_rx})"
                     rf"(?:\s+half|\s+side)?\s*$", part.strip(), re.I)
        if m:
            out.append({"app": m.group(1).strip(), "position": m.group(2).strip()})
    return out


def fast_step(step: str):
    """Run a common step directly. Returns a result string, or None if the step needs the brain."""
    from core import tools
    from core.events import current_confirm
    s = step.strip().rstrip(".")
    low = s.lower()
    run = lambda name, args: tools.run(name, args, current_confirm())   # noqa: E731
    m = re.match(r"^say:\s*(.+)$", s, re.I)
    if m:
        progress(m.group(1))
        return "said"
    m = re.match(r"^wait\s+(\d+)\s*(?:s|sec|secs|seconds?)$", low)
    if m:
        time.sleep(min(int(m.group(1)), 30))
        return "waited"
    m = re.match(r"^(?:layout|restore(?: the)? layout|restore)\s*:?\s*(?:the\s+|my\s+)?(.+?)(?: layout)?$", low)
    if m and (low.startswith("layout") or "layout" in low):
        return run("restore_window_layout", {"name": m.group(1)})
    m = re.match(r"^(?:arrange|snap|put)\s*:?\s*(.+)$", s, re.I)
    if m:
        items = _arrangement(m.group(1))
        if items:
            return run("arrange_windows", {"arrangement": items})
    if re.match(r"^(minimi[sz]e (all|every)( the)? windows|show( the)? desktop|clear( the)? (screen|desktop))$", low):
        return run("minimize_all_windows", {})
    m = re.match(r"^(?:do not disturb|dnd|notifications?)\s*(on|off|muted?|unmuted?)$", low) or \
        re.match(r"^(mute|unmute|silence) notifications$", low)
    if m:
        word = m.group(1)
        mute = word in ("mute", "silence", "muted") or (word == "on" and not low.startswith("notification")) or \
            (word == "off" and low.startswith("notification"))
        return run("do_not_disturb", {"on": mute})
    m = re.match(rf"^(?:set )?(?:the )?volume(?: to)? {NUM}$", low)
    if m:
        return run("set_volume", {"level": int(m.group(1))})
    m = re.match(rf"^(?:set )?(?:the )?brightness(?: to)? {NUM}$", low)
    if m:
        return run("set_brightness", {"level": int(m.group(1))})
    m = re.match(r"^(?:open|launch|start)\s+(.+)$", s, re.I)
    if m and not re.search(r"\b(playlist|video|song|music|search|website|\.com|on youtube)\b", low):
        return run("open_app", {"name": m.group(1)})
    m = re.match(r"^(?:close|quit|exit)\s+(.+)$", s, re.I)
    if m:
        return run("close_app", {"name": m.group(1)})
    return None


@tool("run_protocol", "Run a named protocol/routine, e.g. 'work', 'house party', 'focus', 'clean slate', 'goodnight'.",
      {"name": {"type": "string"}}, ["name"], confirm=_confirm_text)
def run_protocol(name: str):
    from core.brain import Brain
    key, steps = _find(name)
    if not steps:
        return f"No protocol called {name}. Available: {', '.join(_load())}."
    progress(f"{key.title()} protocol initiated.")
    worker = None
    results = []
    for step in steps:
        try:
            reply = fast_step(step)
            if reply is None:
                # everyday steps just run; risky ones (shutdown, sending...) still ask, like any other request
                from core.events import current_confirm
                worker = worker or Brain()                     # separate brain so steps don't tangle the conversation
                reply = worker.think(step, _persona["name"], current_confirm())
                worker.reset()
        except Exception as e:
            reply = f"failed: {e}"
        results.append(f"{step} -> {str(reply)[:200]}")
    return ("Protocol complete. Step results:\n" + "\n".join(results) +
            "\n\nConfirm in one short sentence; mention only steps that failed.")


@tool("create_protocol",
      "Create or replace a protocol: a name plus a list of plain-English steps. Fast step forms: 'Open X', 'Close X', "
      "'Layout: <saved layout>', 'Arrange: Chrome left, VS Code right', 'Minimise all windows', 'Notifications off/on', "
      "'Set the volume to N', 'Set the brightness to N', 'Say: <text>', 'Wait N seconds'; anything else is fine too "
      "(e.g. 'Play lofi on YouTube', 'Tell me my calendar').",
      {"name": {"type": "string"}, "steps": {"type": "array", "items": {"type": "string"}}}, ["name", "steps"],
      confirm=lambda name, steps: (f"I'll save the {name} protocol with {len(steps)} steps.",
                                   "\n".join(f"  {i + 1}. {s}" for i, s in enumerate(steps))))
def create_protocol(name: str, steps: list):
    p = _load()
    p[name.lower().replace("protocol", "").strip()] = [str(s) for s in steps]
    _save_user(p)
    return "Protocol saved."


@tool("save_setup_as_protocol",
      "Capture the current window arrangement (which apps are open and where) as a protocol, plus optional extra steps "
      "(e.g. 'Notifications off', 'Play lofi on YouTube'). For 'save my current setup as the coding protocol'.",
      {"name": {"type": "string"}, "extra_steps": {"type": "array", "items": {"type": "string"}}}, ["name"])
def save_setup_as_protocol(name: str, extra_steps: list | None = None):
    from skills.workspace import save_layout
    key = name.lower().replace("protocol", "").strip()
    saved = save_layout(key)
    if saved.startswith("There are no"):
        return saved
    p = _load()
    p[key] = [f"Layout: {key}"] + [str(s) for s in (extra_steps or [])]
    _save_user(p)
    return f"{saved} Protocol '{key}' now restores it" + (f", then: {'; '.join(extra_steps)}." if extra_steps else ".")


@tool("list_protocols", "List saved protocols and their steps.")
def list_protocols():
    return "\n".join(f"{k}: {'; '.join(v)}" for k, v in _load().items())


@tool("delete_protocol", "Delete a protocol.", {"name": {"type": "string"}}, ["name"],
      confirm=lambda name: f"I'll delete the {name} protocol.")
def delete_protocol(name: str):
    p = _load()
    key, _ = _find(name)
    if not key:
        return "No such protocol."
    del p[key]
    _save_user(p)
    return "Deleted."
