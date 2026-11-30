"""Routines: JARVIS notices what the user does around the same time on most days and offers to do it.

Activity is logged locally (apps/sites first opened each day + everyday commands like open, play, focus mode).
Patterns: the same action on >= 4 of the last 14 days within about +/-40 minutes -> a routine. Close-together
actions merge ("open VS Code + play lo-fi at ~10:05 on weekdays"). JARVIS offers it near that time; the user can
accept once, make it automatic, or turn it off. Ignored three times = never offered again.
"""
import datetime as dt
import json
import math
import re
import threading
from collections import defaultdict

import config
from core.tools import tool

LOG = config.ROOT / "data" / "activity_log.jsonl"
PATH = config.ROOT / "data" / "routines.json"
LOGGED_TOOLS = {"open_app", "open_website", "browser_open", "play_music", "focus_mode", "run_protocol", "daily_briefing",
                "check_email", "plan_day", "next_lesson", "set_volume", "gesture_mode", "posture_mode", "start_check_in"}
SKIP_APPS = re.compile(r"^(google chrome|microsoft edge|mozilla firefox|brave|file explorer|explorer|desktop|"
                       r"task manager|settings|search|windows|start|j\.a\.r\.v\.i\.s|f\.r\.i\.d\.a\.y|python|"
                       r"lock|new tab|untitled|system|shell|program manager|\?)", re.I)
_lock = threading.Lock()
_seen_today: dict[str, set] = {}


def _append(entry: dict):
    if not config.ROUTINES:
        return
    entry["t"] = dt.datetime.now().isoformat(timespec="minutes")
    with _lock:
        LOG.parent.mkdir(exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def log_tool(name: str, args: dict):
    """Called by the tool runner after an everyday action succeeds."""
    if name in LOGGED_TOOLS:
        _append({"tool": name, "args": {k: v for k, v in args.items() if isinstance(v, (str, int, float, bool))}})


def log_app(label: str):
    """Called by the screen-time tracker: the first time each app/site is used today."""
    today = dt.date.today().isoformat()
    seen = _seen_today.setdefault(today, set())
    if label in seen or SKIP_APPS.match(label or ""):
        return
    seen.add(label)
    if len(_seen_today) > 2:
        for d in sorted(_seen_today)[:-2]:
            _seen_today.pop(d)
    _append({"app": label})


def _entries(days: int = 21) -> list[dict]:
    since = (dt.datetime.now() - dt.timedelta(days=days)).isoformat()
    out = []
    try:
        for line in LOG.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e["t"] >= since:
                out.append(e)
    except OSError:
        pass
    return out


def _action_key(e: dict) -> tuple[str, str, dict]:
    """(key, description, tool-call) for an activity entry."""
    if "app" in e:
        return f"app:{e['app'].lower()}", f"open {e['app']}", {"tool": "open_app", "args": {"name": e["app"]}}
    a = e.get("args", {})
    main = str(a.get("name") or a.get("query") or a.get("url") or a.get("site") or a.get("protocol") or
               a.get("level") or a.get("topic") or "").strip().lower()
    desc = e["tool"].replace("_", " ") + (f" {main}" if main else "")
    return f"tool:{e['tool']}:{main}", desc, {"tool": e["tool"], "args": a}


def _circ_stats(minutes: list[int]) -> tuple[float, float]:
    """Mean and spread of times of day (circular, so 23:50 and 00:10 are close)."""
    ang = [m / 1440 * 2 * math.pi for m in minutes]
    s, c = sum(map(math.sin, ang)) / len(ang), sum(map(math.cos, ang)) / len(ang)
    mean = (math.atan2(s, c) % (2 * math.pi)) / (2 * math.pi) * 1440
    r = max(1e-9, min(1.0, math.hypot(s, c)))
    return mean, math.sqrt(-2 * math.log(r)) / (2 * math.pi) * 1440


def _load() -> dict:
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save(d: dict):
    PATH.parent.mkdir(exist_ok=True)
    PATH.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")


def analyse() -> dict:
    """Find routines in the activity log and merge them into routines.json (keeps the user's choices)."""
    by_key: dict[str, dict] = defaultdict(lambda: {"days": {}, "desc": "", "call": None})
    for e in _entries(21):
        t = dt.datetime.fromisoformat(e["t"])
        if t.date() < dt.date.today() - dt.timedelta(days=14):
            continue
        k, desc, call = _action_key(e)
        slot = by_key[k]
        slot["desc"], slot["call"] = desc, call
        slot["days"].setdefault(t.date().isoformat(), t.hour * 60 + t.minute)    # first time that day
    found = []
    for k, v in by_key.items():
        days = v["days"]
        if len(days) < 4:
            continue
        wk = [d for d in days if dt.date.fromisoformat(d).weekday() < 5]
        for label, subset in (("weekdays", wk), ("every day", list(days))):
            if len(subset) < 4:
                continue
            mean, spread = _circ_stats([days[d] for d in subset])
            if spread <= 40:
                found.append({"key": k, "desc": v["desc"], "call": v["call"], "minute": int(mean), "days": label,
                              "count": len(subset)})
                break
    found.sort(key=lambda r: r["minute"])
    groups: list[list[dict]] = []
    for r in found:                                     # merge actions within 20 minutes of each other
        if groups and r["minute"] - groups[-1][-1]["minute"] <= 20 and r["days"] == groups[-1][0]["days"]:
            groups[-1].append(r)
        else:
            groups.append([r])
    d = _load()
    for g in groups:
        rid = "r_" + "+".join(sorted(x["key"] for x in g))[:80]
        minute = int(sum(x["minute"] for x in g) / len(g))
        cur = d.get(rid, {"mode": "suggest", "ignored": 0, "offered": "", "accepted": 0})
        cur.update(time=f"{minute // 60:02d}:{minute % 60:02d}", days=g[0]["days"],
                   actions=[x["call"] for x in g], desc=" and ".join(x["desc"] for x in g),
                   keys=[x["key"] for x in g], seen=max(x["count"] for x in g))
        d[rid] = cur
    _save(d)
    return d


def _done_today(keys: list[str]) -> bool:
    today = dt.date.today().isoformat()
    done = {_action_key(e)[0] for e in _entries(1) if e["t"].startswith(today)}
    return all(k in done for k in keys)


def _short_ids(d: dict) -> dict[str, str]:
    return {f"{i + 1}": rid for i, rid in enumerate(sorted(d, key=lambda r: d[r]["time"]))}


def check(announce) -> None:
    """Proactive check (every couple of minutes): offer or run routines that are due now."""
    if not config.ROUTINES:
        return
    from skills.proactive import idle_seconds
    d = _load()
    if not d:
        return
    now = dt.datetime.now()
    today = now.date().isoformat()
    changed = False
    ids = {v: k for k, v in _short_ids(d).items()}
    for rid, r in d.items():
        if r["mode"] == "off" or (r["days"] == "weekdays" and now.weekday() >= 5):
            continue
        h, m = map(int, r["time"].split(":"))
        start = now.replace(hour=h, minute=m, second=0) - dt.timedelta(minutes=5)
        if r.get("offered") == today:
            if now > start + dt.timedelta(minutes=40) and not r.get("taken") == today and not r.get("counted") == today:
                r["ignored"] = r.get("ignored", 0) + 1                     # offered but not taken up
                r["counted"] = today
                if r["ignored"] >= 3 and not r.get("accepted"):
                    r["mode"] = "off"
                changed = True
            continue
        if not (start <= now <= start + dt.timedelta(minutes=25)) or idle_seconds() > 180:
            continue
        if _done_today(r["keys"]):
            continue
        r["offered"] = today
        changed = True
        if r["mode"] == "auto":
            announce(f"Setting up your usual, sir: {r['desc']}.")
            _execute(r)
            r["taken"] = today
        else:
            announce(f"Sir, around this time you usually {r['desc']}. Shall I do that for you? "
                     f"(routine {ids.get(rid)})")
    if changed:
        _save(d)


def _execute(r: dict) -> list[str]:
    from core import tools
    out = []
    for call in r["actions"]:
        if call["tool"] not in config.NO_CONFIRM and tools.TOOLS.get(call["tool"]) and tools.TOOLS[call["tool"]].confirm:
            out.append(f"{call['tool']}: skipped (needs permission)")
            continue
        out.append(f"{call['tool']}: " + tools.run(call["tool"], call["args"], lambda *a: True)[:120])
    return out


def _pick(routine: str, d: dict) -> str | None:
    ids = _short_ids(d)
    if routine in d:
        return routine
    if routine.strip().lstrip("#").isdigit():
        return ids.get(routine.strip().lstrip("#"))
    return next((rid for rid, r in d.items() if routine.lower() in r["desc"].lower()), None)


@tool("run_routine", "Run one of the user's routines now (use when he says yes to a routine JARVIS offered).",
      {"routine": {"type": "string", "description": "Routine number (from the offer or list_routines) or a word from it"}},
      ["routine"])
def run_routine(routine: str):
    d = _load()
    rid = _pick(routine, d)
    if not rid:
        return "No such routine."
    out = _execute(d[rid])
    d[rid]["taken"] = dt.date.today().isoformat()
    d[rid]["accepted"] = d[rid].get("accepted", 0) + 1
    d[rid]["ignored"] = 0
    _save(d)
    tip = (" Since he's accepted this a few times, offer to make it automatic (set_routine_mode auto)."
           if d[rid]["accepted"] >= 2 and d[rid]["mode"] != "auto" else "")
    return "Done: " + "; ".join(out) + tip


@tool("set_routine_mode", "Choose how a routine works: 'auto' (JARVIS just does it each day), 'suggest' (asks "
                          "first), or 'off' (never).",
      {"routine": {"type": "string"}, "mode": {"type": "string", "enum": ["auto", "suggest", "off"]}},
      ["routine", "mode"])
def set_routine_mode(routine: str, mode: str):
    d = _load()
    rid = _pick(routine, d)
    if not rid:
        return "No such routine."
    d[rid]["mode"] = mode
    _save(d)
    return f"Routine '{d[rid]['desc']}' at {d[rid]['time']} is now {mode}."


@tool("list_routines", "Show the routines JARVIS has noticed in the user's day and how each is set.")
def list_routines():
    d = analyse()
    if not d:
        n = len({e["t"][:10] for e in _entries(21)})
        return f"No routines spotted yet ({n} days of activity logged - patterns need about a week)."
    ids = _short_ids(d)
    return "\n".join(f"{i}. ~{d[rid]['time']} {d[rid]['days']}: {d[rid]['desc']} [{d[rid]['mode']}]"
                     for i, rid in ids.items())
