"""Long-term goals: autonomous agents that work towards a goal every day, for days or weeks.

"Get me an AI engineer job by March" -> JARVIS makes a plan (milestones), then once a day works on it by itself in the
background: researching, scanning email, finding openings, tailoring material, drafting messages. It never sends,
applies, buys or deletes on its own - anything outward-facing goes into an APPROVAL QUEUE. The user hears a short daily
update and approves or rejects items by voice ("approve 2", "show me the drafts").
"""
import datetime as dt
import json
import re
import threading
import time
from pathlib import Path

import config
from core import events, tools, ui
from core.tools import tool

PATH = config.ROOT / "data" / "goals.json"
OUT = Path.home() / "Documents" / "JARVIS Goals"
MAX_ACTIVE = 3
_lock = threading.Lock()
_running = threading.local()          # .goal_id while an agent run is in progress (for its private tools)

AGENT_BRIEF = """You are JARVIS working AUTONOMOUSLY on one of Mr. Ashish's long-term goals. This is your daily work
session (he is not listening; don't ask him questions - decide sensibly yourself).

GOAL: {goal}
DEADLINE: {deadline}   (today is {today}, day {day} of this goal)
PLAN / MILESTONES:
{plan}
YOUR NOTES FROM PREVIOUS SESSIONS:
{notes}
ITEMS ALREADY WAITING FOR HIS APPROVAL: {pending}
WHAT HE DECIDED ON PREVIOUS ITEMS: {decisions}

Today: make real progress on the next unfinished milestone(s). Use your tools (web_search, read_webpage, email
reading/searching, job and calendar tools, documents...). Rules:
- You may only READ, RESEARCH and DRAFT. Anything outward-facing (sending an email or message, applying, booking,
  buying, posting, creating calendar events, deleting) must go through propose_action so he can approve it.
  Propose only high-quality, specific items (max 3 per day) - a full email draft, not "maybe email someone".
- Don't repeat work from your notes. Don't re-propose what he rejected.
- At the end ALWAYS call update_goal with: progress_percent, milestone statuses, and notes for tomorrow (what you did,
  what you found with specifics/links, what's next).
- Finish with a 2-3 sentence spoken update for him.
""".replace("Mr. Ashish", config.USER_TITLE)

PLAN_PROMPT = """Make a concrete plan for this long-term goal of Mr. Ashish (location: {location}). Goal: "{goal}". Deadline: {deadline}. Today: {today}.
What JARVIS knows about him: {facts}
Return JSON: {{"title": "short name", "milestones": [{{"name": "...", "how": "what JARVIS will do daily to advance it"}}],
"daily_focus": "one line", "success_looks_like": "one line"}}. 4-7 milestones, ordered.""".replace("Mr. Ashish", config.USER_TITLE)


def _load() -> dict:
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"goals": {}, "approvals": []}


def _save(d: dict):
    PATH.parent.mkdir(exist_ok=True)
    PATH.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")


def _gid(d: dict) -> str:
    n = 1
    while f"g{n}" in d["goals"]:
        n += 1
    return f"g{n}"


def _find_goal(d: dict, which: str | None):
    goals = d["goals"]
    if not which:
        act = [g for g in goals.values() if g["status"] == "active"]
        return act[0] if len(act) == 1 else None
    if which in goals:
        return goals[which]
    return next((g for g in goals.values() if which.lower() in (g["goal"] + g.get("title", "")).lower()), None)


# ---------------------------------------------------------------- agent-only tools
@tool("propose_action",
      "(Goal agents only) Put an outward-facing action in the user's approval queue instead of doing it.",
      {"kind": {"type": "string", "enum": ["email", "whatsapp", "calendar_event", "reminder", "todo", "note", "other"]},
       "title": {"type": "string", "description": "Short description, e.g. 'Email Rahul (Databricks) to follow up'"},
       "why": {"type": "string", "description": "Why this helps the goal"},
       "to": {"type": "string", "description": "Email address / phone / person (if any)"},
       "subject": {"type": "string"}, "body": {"type": "string", "description": "Full text of the email/message/note"},
       "when": {"type": "string", "description": "For events/reminders: ISO date-time"}},
      ["kind", "title"])
def propose_action(kind: str, title: str, why: str = "", to: str = "", subject: str = "", body: str = "", when: str = ""):
    gid = getattr(_running, "goal_id", None)
    with _lock:
        d = _load()
        n = max([a["n"] for a in d["approvals"]] + [0]) + 1
        d["approvals"].append({"n": n, "goal": gid, "kind": kind, "title": title, "why": why, "to": to,
                               "subject": subject, "body": body, "when": when, "status": "pending",
                               "created": dt.datetime.now().isoformat(timespec="minutes")})
        _save(d)
    return f"Queued for his approval as item {n}."


@tool("update_goal",
      "(Goal agents only) Record today's progress on the goal: percent, milestone statuses and notes for next time.",
      {"progress_percent": {"type": "integer"},
       "milestones_done": {"type": "array", "items": {"type": "string"}, "description": "Names of milestones now done"},
       "notes": {"type": "string", "description": "What you did and found today (specifics, links) and what's next"}},
      ["notes"])
def update_goal(notes: str, progress_percent: int | None = None, milestones_done: list | None = None):
    gid = getattr(_running, "goal_id", None)
    with _lock:
        d = _load()
        g = d["goals"].get(gid)
        if not g:
            return "No goal session is running."
        if progress_percent is not None:
            g["progress"] = max(0, min(100, int(progress_percent)))
        for m in g["plan"]:
            if any(x and x.lower() in m["name"].lower() for x in (milestones_done or [])):
                m["done"] = True
        g["log"].append({"date": dt.date.today().isoformat(), "notes": notes[:2500]})
        g["log"] = g["log"][-30:]
        _save(d)
    return "Progress recorded."


AGENT_TOOLS = {"propose_action", "update_goal"}
for _n in AGENT_TOOLS:
    tools.TOOL_GROUPS[_n] = "goalagent"          # never offered in normal conversation


# ---------------------------------------------------------------- running the agent
def _agent_groups(goal: str) -> set[str]:
    return tools.route(goal) | {"web", "research", "email", "calendar", "career", "docs", "notes", "people",
                                "askdata", "followup", "findfile", "summary", "goalagent"}


def run_goal(gid: str, announce: bool = True) -> str:
    """One daily work session for a goal (runs in the background thread that calls it)."""
    from core.brain import Brain
    d = _load()
    g = d["goals"].get(gid)
    if not g or g["status"] != "active":
        return "Goal not active."
    events.set_background(True)
    _running.goal_id = gid
    denied: list[str] = []
    events._local.denied = denied
    t0 = time.time()
    try:
        pending = [f"#{a['n']} {a['title']}" for a in d["approvals"] if a["goal"] == gid and a["status"] == "pending"]
        decided = [f"#{a['n']} {a['title']}: {a['status']}" for a in d["approvals"]
                   if a["goal"] == gid and a["status"] in ("approved", "rejected", "done")][-8:]
        plan = "\n".join(f"- [{'x' if m.get('done') else ' '}] {m['name']}: {m.get('how', '')}" for m in g["plan"])
        notes = "\n".join(f"{x['date']}: {x['notes']}" for x in g["log"][-5:]) or "(first session)"
        day = (dt.date.today() - dt.date.fromisoformat(g["created"][:10])).days + 1
        brief = AGENT_BRIEF.format(goal=g["goal"], deadline=g.get("deadline") or "none", today=dt.date.today(),
                                        location=config.HOME_LOCATION or "not set",
                                   day=day, plan=plan, notes=notes, pending=", ".join(pending) or "none",
                                   decisions="; ".join(decided) or "none")
        ui.tool("goal agent", f"working on: {g['title']}")
        b = Brain()
        out = b.think(brief, "jarvis", lambda s, det="": (denied.append(s), False)[1], max_steps=22,
                      groups=_agent_groups(g["goal"]))
        with _lock:
            d = _load()
            g = d["goals"][gid]
            g["last_run"] = dt.date.today().isoformat()
            g["runs"] = g.get("runs", 0) + 1
            if not g["log"] or g["log"][-1]["date"] != dt.date.today().isoformat():
                g["log"].append({"date": dt.date.today().isoformat(), "notes": out[:2000]})
            _save(d)
            new_items = [a for a in d["approvals"] if a["goal"] == gid and a["status"] == "pending"
                         and a["created"] >= dt.datetime.fromtimestamp(t0).isoformat(timespec="minutes")]
        _write_journal(g, out, new_items)
        summary = re.sub(r"\s+", " ", out).strip()[:500]
        msg = (f"Sir, a quick update on your goal '{g['title']}' ({g.get('progress', 0)}% there): {summary}"
               + (f" {len(new_items)} item{'s' if len(new_items) != 1 else ''} need{'s' if len(new_items) == 1 else ''} "
                  "your approval - just say 'show my approvals'." if new_items else ""))
        if announce:
            events.announce(msg)
        return msg
    except Exception as e:
        print(f"  [goal agent {gid} failed: {type(e).__name__}: {e}]")
        return f"The goal session failed: {type(e).__name__}"
    finally:
        _running.goal_id = None
        events.set_background(False)


def _write_journal(g: dict, out: str, items: list):
    OUT.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w\- ]", "", g["title"])[:50].strip() or "Goal"
    p = OUT / f"{safe}.md"
    head = "" if p.exists() else (f"# Goal: {g['goal']}\nDeadline: {g.get('deadline') or 'none'}\n\n## Plan\n" +
                                  "".join(f"- {m['name']}\n" for m in g["plan"]) + "\n")
    with p.open("a", encoding="utf-8") as f:
        f.write(head + f"\n## {dt.date.today():%A %d %B %Y} - {g.get('progress', 0)}%\n{out}\n" +
                "".join(f"\n**Proposed #{a['n']}:** {a['title']}\n" for a in items))


def daily_check():
    """Proactive hook: run each active goal once a day after GOALS_HOUR, one at a time, in the background."""
    now = dt.datetime.now()
    if now.hour < config.GOALS_HOUR:
        return
    d = _load()
    due = [gid for gid, g in d["goals"].items() if g["status"] == "active" and g.get("last_run") != now.date().isoformat()]
    if due and not getattr(daily_check, "busy", False):
        daily_check.busy = True

        def work():
            try:
                for gid in due:
                    run_goal(gid)
            finally:
                daily_check.busy = False
        threading.Thread(target=work, daemon=True, name="goal-agents").start()


# ---------------------------------------------------------------- user-facing tools
@tool("set_long_term_goal",
      "Give JARVIS a long-term goal to work on AUTONOMOUSLY every day until it's done - e.g. 'get me an AI engineer job "
      "by March', 'help me get to 1600 on LeetCode', 'plan and book-ready my Goa trip for December', 'grow my GitHub "
      "portfolio'. JARVIS plans milestones, works daily in the background, and queues outward actions for approval. "
      "(Simple habit/goal counters are set_goal.)",
      {"goal": {"type": "string"}, "deadline": {"type": "string", "description": "YYYY-MM-DD or a phrase like 'March'"}},
      ["goal"])
def set_long_term_goal(goal: str, deadline: str | None = None):
    from skills.people import _llm_json
    from skills.memory import facts_for_prompt
    with _lock:
        d = _load()
        if sum(g["status"] == "active" for g in d["goals"].values()) >= MAX_ACTIVE:
            return f"There are already {MAX_ACTIVE} active goals - pause or finish one first."
    if deadline and not re.match(r"\d{4}-\d{2}-\d{2}$", deadline):
        try:
            import dateparser
            p = dateparser.parse(deadline, settings={"PREFER_DATES_FROM": "future"})
            deadline = p.date().isoformat() if p else deadline
        except Exception:
            pass
    plan = _llm_json(PLAN_PROMPT.format(goal=goal, deadline=deadline or "none", today=dt.date.today(),
                                        location=config.HOME_LOCATION or "not set",
                                        facts=facts_for_prompt()[:1500]))
    with _lock:
        d = _load()
        gid = _gid(d)
        d["goals"][gid] = {"id": gid, "goal": goal, "title": plan.get("title") or goal[:40], "deadline": deadline or "",
                           "plan": [{"name": m.get("name", ""), "how": m.get("how", ""), "done": False}
                                    for m in plan.get("milestones", [])][:8],
                           "daily_focus": plan.get("daily_focus", ""), "success": plan.get("success_looks_like", ""),
                           "status": "active", "progress": 0, "created": dt.datetime.now().isoformat(timespec="minutes"),
                           "log": [], "last_run": ""}
        _save(d)
    threading.Thread(target=run_goal, args=(gid,), daemon=True, name=f"goal-{gid}").start()    # first session now
    steps = "; ".join(m["name"] for m in d["goals"][gid]["plan"])
    return (f"Goal {gid} '{d['goals'][gid]['title']}' set. Plan: {steps}. The first work session has started in the "
            f"background; after that I'll work on it every day after {config.GOALS_HOUR}:00 and report back. Tell him "
            "the plan briefly and that anything I want to send or apply for will wait for his approval.")


@tool("goal_status", "Progress on the user's long-term goals: plan, % done, latest work, pending approvals.",
      {"goal": {"type": "string", "description": "Goal id or words from it (omit for all)"}})
def goal_status(goal: str | None = None):
    d = _load()
    goals = [_find_goal(d, goal)] if goal else list(d["goals"].values())
    goals = [g for g in goals if g]
    if not goals:
        return "No long-term goals yet."
    out = []
    for g in goals:
        done = sum(m.get("done", False) for m in g["plan"])
        last = g["log"][-1] if g["log"] else None
        pend = sum(a["goal"] == g["id"] and a["status"] == "pending" for a in d["approvals"])
        out.append(f"{g['id']} [{g['status']}] {g['title']} - {g.get('progress', 0)}%, {done}/{len(g['plan'])} milestones"
                   + (f", deadline {g['deadline']}" if g.get("deadline") else "") + (f", {pend} awaiting approval" if pend else "")
                   + (f"\n   latest ({last['date']}): {last['notes'][:400]}" if last else ""))
    return "\n".join(out)


@tool("work_on_goal_now", "Run a work session on a long-term goal right now (in the background) instead of waiting.",
      {"goal": {"type": "string"}})
def work_on_goal_now(goal: str | None = None):
    g = _find_goal(_load(), goal)
    if not g:
        return "Which goal? " + goal_status()
    threading.Thread(target=run_goal, args=(g["id"],), daemon=True).start()
    return f"Working on '{g['title']}' now in the background - I'll report when done."


@tool("set_goal_status", "Pause, resume, complete or drop a long-term goal.",
      {"goal": {"type": "string"}, "status": {"type": "string", "enum": ["active", "paused", "done", "dropped"]}},
      ["goal", "status"])
def set_goal_status(goal: str, status: str):
    with _lock:
        d = _load()
        g = _find_goal(d, goal)
        if not g:
            return "No such goal."
        g["status"] = status
        if status in ("done", "dropped"):
            for a in d["approvals"]:
                if a["goal"] == g["id"] and a["status"] == "pending":
                    a["status"] = "expired"
        _save(d)
    return f"Goal '{g['title']}' is now {status}."


@tool("list_approvals", "Show items JARVIS's goal agents want to do and are waiting for the user's approval (drafted "
                        "emails, messages, events...).",
      {"show_full": {"type": "boolean", "description": "Include full email/message text"}})
def list_approvals(show_full: bool = False):
    d = _load()
    items = [a for a in d["approvals"] if a["status"] == "pending"]
    if not items:
        return "Nothing is waiting for approval."
    out = []
    for a in items:
        g = d["goals"].get(a["goal"], {})
        line = f"#{a['n']} [{a['kind']}] {a['title']}" + (f" -> {a['to']}" if a.get("to") else "") + \
               (f" (goal: {g.get('title')})" if g else "") + (f"\n   why: {a['why']}" if a.get("why") else "")
        if show_full and a.get("body"):
            line += f"\n   subject: {a.get('subject', '')}\n   ---\n{a['body'][:1500]}\n   ---"
        out.append(line)
    return "\n".join(out) + "\n(Summarise briefly; he can say 'approve 2', 'reject 1', or 'read me number 2'.)"


def _execute(a: dict) -> str:
    kind = a["kind"]
    if kind == "email":
        from skills import google_services as gs
        if not gs.connected():
            return gs.NOT_SET_UP
        gs._send(a.get("to", ""), a.get("subject", "") or a["title"], a.get("body", ""), draft=False)
        return f"Email sent to {a.get('to')}."
    if kind == "whatsapp":
        return tools.run("send_whatsapp", {"phone": a.get("to", ""), "message": a.get("body", "")}, lambda *x: True)
    if kind == "calendar_event":
        return tools.run("add_event", {"title": a["title"], "start": a.get("when", ""), "description": a.get("body", "")},
                         lambda *x: True)
    if kind == "reminder":
        return tools.run("set_reminder", {"message": a["title"], "at_time": a.get("when", "")}, lambda *x: True)
    if kind == "todo":
        from skills.productivity import add_todo
        return add_todo(a["title"])
    if kind == "note":
        from skills.productivity import add_note
        return add_note(a.get("body") or a["title"])
    return "Marked as approved (it's something you'll do yourself)."


def _approve_confirm(item: str, **_):
    a = next((x for x in _load()["approvals"] if str(x["n"]) == str(item).lstrip("#") and x["status"] == "pending"), None)
    if not a:
        return None
    if a["kind"] in ("email", "whatsapp"):
        return f"I'll send item {a['n']}: {a['title']}" + (f" to {a['to']}" if a.get("to") else "")
    return None                     # todos, notes, reminders, events: approving is the permission


@tool("approve_item", "Approve (and carry out) an item from the approval queue, by number.",
      {"item": {"type": "string", "description": "Item number, e.g. 2"},
       "edits": {"type": "string", "description": "Optional changes to the text before sending"}}, ["item"],
      confirm=_approve_confirm)
def approve_item(item: str, edits: str | None = None):
    with _lock:
        d = _load()
        a = next((x for x in d["approvals"] if str(x["n"]) == str(item).lstrip("#") and x["status"] == "pending"), None)
        if not a:
            return "No pending item with that number."
    if edits and a.get("body"):
        from core.brain import quick_llm
        a["body"] = quick_llm(f"Apply these edits to the text and return only the new text.\nEDITS: {edits}\nTEXT:\n{a['body']}")
    try:
        result = _execute(a)
        status = "done"
    except Exception as e:
        result, status = f"Failed: {type(e).__name__}: {e}", "pending"
    with _lock:
        d = _load()
        for x in d["approvals"]:
            if x["n"] == a["n"]:
                x.update(status=status, body=a.get("body", ""), decided=dt.date.today().isoformat(), result=result[:300])
        _save(d)
    return result


@tool("reject_item", "Reject an item from the approval queue (the goal agent will learn from it).",
      {"item": {"type": "string"}, "reason": {"type": "string"}}, ["item"])
def reject_item(item: str, reason: str = ""):
    with _lock:
        d = _load()
        for a in d["approvals"]:
            if str(a["n"]) == str(item).lstrip("#") and a["status"] == "pending":
                a.update(status="rejected", reason=reason, decided=dt.date.today().isoformat())
                _save(d)
                return f"Rejected #{a['n']}." + (" I'll keep that in mind." if reason else "")
    return "No pending item with that number."
