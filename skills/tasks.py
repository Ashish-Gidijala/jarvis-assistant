"""Background tasks: JARVIS works on something (research, comparisons, drafting, building) while the user carries on.

Each task gets its own brain with a fresh conversation, runs in a thread, shows live progress on the dashboard and
announces the result when it's done. Background work never interrupts to ask: anything risky (sending, deleting,
buying, running code) is skipped and reported back for the user to approve.
"""
import datetime as dt
import itertools
import re
import threading
import time
from pathlib import Path

import config
from core import events, tools, ui
from core.tools import tool

OUT_DIR = Path.home() / "Documents" / "JARVIS Tasks"
TASKS: dict[str, dict] = {}
_ids = itertools.count(1)
_lock = threading.Lock()

BRIEF = """You are working on a task IN THE BACKGROUND while Mr. Ashish does other things. He is NOT listening to
you right now and cannot answer questions, so:
- Finish the whole task yourself with your tools (web_search, read_webpage, deep_research, browser tools, files,
  email reading...). Make sensible assumptions instead of asking.
- Risky actions (sending messages/emails, deleting, buying, running code, changing settings) will be refused in the
  background. Don't attempt them; at the end, list exactly what still needs his approval.
- When done, reply in this exact format:
SUMMARY: <2-4 spoken sentences with the key result/recommendation>
DETAILS:
<full findings: specifics, numbers, names, links, comparisons - as long as useful>

THE TASK: """.replace("Mr. Ashish", config.USER_TITLE)


class Cancelled(Exception):
    pass


def _publish():
    rows = [{"id": t["id"], "goal": t["goal"], "status": t["status"], "step": t["steps"][-1] if t["steps"] else "starting",
             "elapsed": int((t.get("finished") or time.time()) - t["started"])}
            for t in sorted(TASKS.values(), key=lambda t: t["started"], reverse=True)[:6]]
    ui._js("tasks", rows)


def _make_brain(task):
    from core.brain import Brain

    class TaskBrain(Brain):
        def _do_tool(self, name, args, confirm_fn, actions):
            if task["cancel"].is_set():
                raise Cancelled()
            task["steps"].append(name.replace("_", " "))
            _publish()
            return super()._do_tool(name, args, confirm_fn, actions)
    return TaskBrain()


def _run(task, persona):
    events.set_background(True)
    events._local.denied = task["denied"]
    try:
        b = _make_brain(task)
        groups = tools.route(task["goal"]) | {"web", "research", "browser", "files", "docs", "summary", "email",
                                              "calendar", "notes", "code"}

        def deny(spoken, detail=""):
            task["denied"].append(spoken)
            return False
        out = b.think(BRIEF + task["goal"], persona, deny, max_steps=20, groups=groups)
        if task["cancel"].is_set():
            raise Cancelled()
        m = re.search(r"SUMMARY:\s*(.+?)(?:\n\s*DETAILS:\s*(.*))?$", out, re.S)
        summary = (m.group(1).strip() if m else out.strip())[:700]
        details = (m.group(2) or "").strip() if m else ""
        task.update(status="done", result=out, summary=summary)
        if len(details) > 300:
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            safe = re.sub(r"[^\w\- ]", "", task["goal"])[:60].strip() or "Task"
            path = OUT_DIR / f"{dt.datetime.now():%Y-%m-%d %H%M} {safe}.md"
            path.write_text(f"# {task['goal']}\n\n_{dt.datetime.now():%d %B %Y, %I:%M %p}_\n\n## Summary\n{summary}\n\n"
                            f"## Details\n{details}\n", encoding="utf-8")
            task["file"] = str(path)
        need = f" It still needs your approval for: {'; '.join(task['denied'][:3])}." if task["denied"] else ""
        events.announce(f"Sir, your background task is finished: {task['goal'][:80]}. {summary}"
                        + (" The full write-up is saved in Documents, JARVIS Tasks." if task.get("file") else "") + need)
    except Cancelled:
        task["status"] = "cancelled"
    except Exception as e:
        task.update(status="failed", result=f"{type(e).__name__}: {e}")
        events.announce(f"Sir, the background task '{task['goal'][:60]}' ran into a problem: {type(e).__name__}.")
    finally:
        task["finished"] = time.time()
        events.set_background(False)
        _publish()


@tool("start_background_task",
      "Run a task in the BACKGROUND while the user keeps talking about other things - research, comparisons, "
      "shopping research, finding information, drafting documents, summarising lots of material, building a coding "
      "project. Use when he says 'in the background', 'while I...', 'let me know when you're done', 'take your time', "
      "or for any request that will clearly take more than a minute. JARVIS announces the result when finished.",
      {"goal": {"type": "string", "description": "The complete task, with every detail and constraint the user gave"}},
      ["goal"])
def start_background_task(goal: str):
    with _lock:
        running = [t for t in TASKS.values() if t["status"] == "running"]
        if len(running) >= config.MAX_BACKGROUND_TASKS:
            return f"Already running {len(running)} background tasks (the maximum). Wait for one or cancel one."
        tid = f"t{next(_ids)}"
        task = {"id": tid, "goal": goal.strip(), "status": "running", "started": time.time(), "steps": [],
                "denied": [], "cancel": threading.Event()}
        TASKS[tid] = task
    from skills.protocols import _persona
    threading.Thread(target=_run, args=(task, _persona.get("name", "jarvis")), daemon=True, name=f"task-{tid}").start()
    _publish()
    return f"Started background task {tid}. Tell the user briefly that you're on it and will report back when it's done."


@tool("task_status", "Show background tasks: running, finished, what each is doing now.")
def task_status():
    if not TASKS:
        return "No background tasks."
    out = []
    for t in sorted(TASKS.values(), key=lambda t: t["started"], reverse=True)[:8]:
        mins = int(((t.get("finished") or time.time()) - t["started"]) // 60)
        line = f"{t['id']} [{t['status']}, {mins} min] {t['goal'][:90]}"
        if t["status"] == "running":
            line += f" - now: {t['steps'][-1] if t['steps'] else 'starting'} ({len(t['steps'])} steps so far)"
        elif t["status"] == "done":
            line += f" - result: {t['summary'][:200]}"
        out.append(line)
    return "\n".join(out)


@tool("task_result", "Get the full result of a finished background task.",
      {"task_id": {"type": "string", "description": "e.g. t1; omit for the latest"}})
def task_result(task_id: str | None = None):
    done = [t for t in TASKS.values() if t["status"] in ("done", "failed")]
    t = TASKS.get(task_id or "") or (max(done, key=lambda t: t["started"]) if done else None)
    if not t:
        return "No finished background task found."
    return f"Task: {t['goal']}\n{t['result'][:3500]}" + (f"\nSaved to: {t['file']}" if t.get("file") else "")


@tool("cancel_task", "Cancel a running background task (or all of them).",
      {"task_id": {"type": "string", "description": "e.g. t2, or 'all'"}}, ["task_id"])
def cancel_task(task_id: str):
    hit = [t for t in TASKS.values() if t["status"] == "running" and (task_id == "all" or t["id"] == task_id)]
    for t in hit:
        t["cancel"].set()
        t["status"] = "cancelled"
    _publish()
    return f"Cancelled {len(hit)} task(s)." if hit else "No running task matched."
