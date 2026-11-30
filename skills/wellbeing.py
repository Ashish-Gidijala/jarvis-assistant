"""Battery care (charge-limit reminders, monthly health log) and screen-time tracking."""
import ctypes
import datetime as dt
import json
import threading
import time
from collections import defaultdict

import psutil

import config
from core.tools import tool

BATTERY_LOG = config.ROOT / "data" / "battery_history.json"
SCREEN_DIR = config.ROOT / "data" / "screentime"
BROWSERS = {"chrome.exe": "Google Chrome", "msedge.exe": "Microsoft Edge", "firefox.exe": "Mozilla Firefox",
            "brave.exe": "Brave"}
FRIENDLY = {"code.exe": "VS Code", "explorer.exe": "File Explorer", "whatsapp.exe": "WhatsApp", "spotify.exe": "Spotify",
            "winword.exe": "Word", "excel.exe": "Excel", "powerpnt.exe": "PowerPoint", "windowsterminal.exe": "Terminal",
            "pythonw.exe": "JARVIS", "python.exe": "Python", "discord.exe": "Discord", "teams.exe": "Teams",
            "ms-teams.exe": "Teams", "zoom.exe": "Zoom", "notepad.exe": "Notepad", "vlc.exe": "VLC"}


# ================================================================ battery care
def battery_check() -> str | None:
    """Called by the proactive loop: suggest unplugging at the charge limit (slows further wear)."""
    b = psutil.sensors_battery()
    if not b:
        return None
    state = _battery_state()
    if not b.power_plugged:
        state["told"] = False
    elif b.percent >= config.CHARGE_LIMIT and not state.get("told"):
        state["told"] = True
        _battery_state(state)
        return (f"Sir, the battery is at {b.percent:.0f} percent. Unplugging now, around {config.CHARGE_LIMIT}, helps "
                "slow further battery wear.")
    _battery_state(state)
    return None


_bstate = {"told": False}


def _battery_state(new=None):
    if new is not None:
        _bstate.update(new)
    return _bstate


def record_battery_health() -> str | None:
    """Monthly: log battery health; returns a message if it dropped noticeably."""
    from skills.extras import _battery_health
    try:
        hist = json.loads(BATTERY_LOG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        hist = []
    month = dt.date.today().strftime("%Y-%m")
    if hist and hist[-1]["month"] == month:
        return None
    text = _battery_health()
    import re
    m = re.search(r"(\d+)%", text)
    pct = int(m.group(1)) if m else None
    hist.append({"month": month, "health": pct, "detail": text})
    BATTERY_LOG.parent.mkdir(exist_ok=True)
    BATTERY_LOG.write_text(json.dumps(hist, indent=2), encoding="utf-8")
    if pct and len(hist) > 1 and hist[-2].get("health") and hist[-2]["health"] - pct >= 2:
        return f"Sir, monthly battery check: health is {pct} percent, down from {hist[-2]['health']} last month."
    return None


@tool("battery_health_report", "Battery health now (capacity vs. original, charge cycles) and its month-by-month trend, "
                               "with care advice.")
def battery_health_report():
    from skills.extras import _battery_health
    now = _battery_health()
    try:
        hist = json.loads(BATTERY_LOG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        hist = []
    trend = ", ".join(f"{h['month']}: {h['health']}%" for h in hist[-6:] if h.get("health"))
    return (f"Now: {now}." + (f" History: {trend}." if trend else "")
            + f" Care tips: keep it between 20 and {config.CHARGE_LIMIT} percent day to day, avoid heat, and don't leave "
              "it at 100 percent plugged in for long. Below 50 percent health a replacement is worth considering.")


# ================================================================ screen time
def _foreground() -> tuple[str, str] | None:
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    pid = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        exe = psutil.Process(pid.value).name().lower()
    except psutil.Error:
        return None
    return exe, buf.value


def _label(exe: str, title: str) -> str:
    if exe in BROWSERS:
        t = title.replace(f" - {BROWSERS[exe]}", "").strip()
        parts = [p.strip() for p in t.split(" - ") if p.strip()]
        site = parts[-1] if len(parts) > 1 else (parts[0] if parts else "Browser")
        return f"{site[:40]} (web)"
    return FRIENDLY.get(exe, exe.removesuffix(".exe").title())


def _day_totals(day: dt.date) -> dict[str, float]:
    try:
        return json.loads((SCREEN_DIR / f"{day.isoformat()}.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _tracker():
    """Every 5 s, credit the foreground app/site (skipped while the user is idle). Saves once a minute as
    'what was already saved for today when JARVIS started' + 'this session', so restarts never double count."""
    from skills.proactive import idle_seconds
    day = dt.date.today()
    base, session = _day_totals(day), defaultdict(float)
    last_save = time.time()
    while True:
        time.sleep(5)
        try:
            if idle_seconds() < 120:
                fg = _foreground()
                if fg:
                    label = _label(*fg)
                    session[label] += 5
                    from skills.routines import log_app
                    log_app(label)
        except Exception:
            pass
        if time.time() - last_save >= 60 or dt.date.today() != day:
            merged = dict(base)
            for k, v in session.items():
                merged[k] = merged.get(k, 0) + v
            SCREEN_DIR.mkdir(parents=True, exist_ok=True)
            (SCREEN_DIR / f"{day.isoformat()}.json").write_text(json.dumps(merged, indent=1), encoding="utf-8")
            if dt.date.today() != day:                       # midnight: start a fresh day
                day, base, session = dt.date.today(), {}, defaultdict(float)
            last_save = time.time()


def start_screen_time():
    if config.SCREEN_TIME:
        threading.Thread(target=_tracker, daemon=True).start()


def _fmt(sec: float) -> str:
    h, m = int(sec // 3600), int(sec % 3600 // 60)
    return f"{h}h {m}m" if h else f"{m}m"


@tool("screen_time", "How long the user spent on apps and websites - today, yesterday or this week, or for one app/site.",
      {"period": {"type": "string", "enum": ["today", "yesterday", "week"]},
       "app": {"type": "string", "description": "Optional app/site, e.g. 'YouTube', 'VS Code'"}})
def screen_time(period: str = "today", app: str | None = None):
    today = dt.date.today()
    days = {"today": [today], "yesterday": [today - dt.timedelta(days=1)],
            "week": [today - dt.timedelta(days=i) for i in range(7)]}[period]
    totals: dict[str, float] = defaultdict(float)
    for d in days:
        for k, v in _day_totals(d).items():
            totals[k] += v
    if not totals:
        return "No screen-time data for that period yet (tracking starts when JARVIS is running)."
    if app:
        hits = {k: v for k, v in totals.items() if app.lower() in k.lower()}
        return (f"{app}: {_fmt(sum(hits.values()))} {period}." if hits else f"No time on {app} {period}.")
    total = sum(totals.values())
    top = sorted(totals.items(), key=lambda x: -x[1])[:8]
    return f"Active screen time {period}: {_fmt(total)}. Top: " + "; ".join(f"{k} {_fmt(v)}" for k, v in top)


def week_totals() -> dict[str, float]:
    totals: dict[str, float] = defaultdict(float)
    for i in range(7):
        for k, v in _day_totals(dt.date.today() - dt.timedelta(days=i)).items():
            totals[k] += v
    return dict(totals)
