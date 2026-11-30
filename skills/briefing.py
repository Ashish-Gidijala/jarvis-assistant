"""Daily briefing: weather, calendar, email, reminders, to-dos, headlines - gathered in parallel."""
import datetime as dt
import json
from concurrent.futures import ThreadPoolExecutor

import config
from core.tools import tool

STATE = config.ROOT / "data" / "state.json"


def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def due_today() -> bool:
    """True the first time JARVIS starts each day (for the automatic morning briefing)."""
    return _state().get("last_briefing") != dt.date.today().isoformat()


def mark_done():
    s = _state()
    s["last_briefing"] = dt.date.today().isoformat()
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(s, indent=2), encoding="utf-8")


def _safe(fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception as e:
        return f"(unavailable: {type(e).__name__})"


@tool("daily_briefing",
      "Gather the user's daily briefing: weather, today's calendar, unread emails, reminders, to-dos and top headlines. "
      "Use for 'good morning', 'brief me', 'any updates', 'what did I miss', 'catch me up'.")
def daily_briefing():
    from skills import web, productivity, google_services as gs
    jobs = {
        "Weather": (web.get_weather, (), {}),
        "Headlines": (web.get_news, (None, 3), {}),
        "Reminders": (productivity.list_reminders, (), {}),
        "To-dos": (productivity.list_todos, (), {}),
    }
    if gs.connected():
        jobs["Calendar today"] = (gs.list_events, (), {})
        jobs["Email"] = (gs.check_email, (4,), {})
    from skills import finance, career, travel
    if finance._load():
        jobs["Portfolio"] = (finance.portfolio_status, (), {})
    if career._load(career.JOBS, []):
        jobs["Job applications"] = (career.list_applications, (), {})
    if travel._load():
        jobs["Upcoming trips"] = (travel.upcoming_trips, (), {})
    from skills import goals_agent, self_review
    if any(g["status"] == "active" for g in goals_agent._load()["goals"].values()):
        jobs["Long-term goals"] = (goals_agent.goal_status, (), {})
    if any(a["status"] == "pending" for a in goals_agent._load()["approvals"]):
        jobs["Waiting for approval"] = (goals_agent.list_approvals, (), {})
    note = self_review.morning_note()
    if note:
        jobs["Self-review"] = (lambda: note, (), {})
    with ThreadPoolExecutor(6) as ex:
        futures = {k: ex.submit(_safe, f, *a, **kw) for k, (f, a, kw) in jobs.items()}
        parts = {k: f.result() for k, f in futures.items()}
    mark_done()
    now = dt.datetime.now()
    out = [f"Time: {now:%A %d %B, %I:%M %p}"] + [f"== {k} ==\n{v}" for k, v in parts.items()]
    if "Email" not in parts:
        out.append("(Gmail/Calendar not connected yet)")
    part = "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening"
    out.append(f"Deliver this as a natural spoken briefing of about 5-8 sentences: open with 'Good {part}' "
               "(it is the {part} - use that even if the user said otherwise), weather first, ".replace("{part}", part) +
               "then calendar, important emails (sender + gist), reminders/to-dos, then 2 headlines. Skip empty sections.")
    return "\n\n".join(out)
