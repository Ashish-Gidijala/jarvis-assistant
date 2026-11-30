"""Reminders, timers, alarms, notes and to-dos (saved in the data folder)."""
import datetime as dt
import json
import threading
import time
import uuid

import config
from core.events import announce
from core.tools import tool

DATA = config.ROOT / "data"
DATA.mkdir(exist_ok=True)
_lock = threading.Lock()


def _load(name: str) -> list:
    f = DATA / f"{name}.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _save(name: str, items: list):
    (DATA / f"{name}.json").write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")


def _when(minutes_from_now=None, at_time=None) -> dt.datetime:
    if minutes_from_now is not None:
        return dt.datetime.now() + dt.timedelta(minutes=float(minutes_from_now))
    t = dt.datetime.fromisoformat(at_time.replace("T", " "))
    if t < dt.datetime.now() and len(at_time) <= 8:      # time only, already passed -> tomorrow
        t += dt.timedelta(days=1)
    return t


def _nice(t: dt.datetime) -> str:
    today = dt.date.today()
    day = "today" if t.date() == today else "tomorrow" if t.date() == today + dt.timedelta(days=1) else t.strftime("%A %d %B")
    return f"{t.strftime('%I:%M %p').lstrip('0')} {day}"


# ---------------------------------------------------------------- reminders
@tool("set_reminder",
      "Set a reminder, timer or alarm. Give EITHER minutes_from_now OR at_time.",
      {"message": {"type": "string", "description": "What to remind about (for a timer, e.g. 'Your 10 minute timer is done')"},
       "minutes_from_now": {"type": "number"},
       "at_time": {"type": "string", "description": "Local datetime 'YYYY-MM-DD HH:MM'"},
       "kind": {"type": "string", "enum": ["reminder", "timer", "alarm"]}},
      ["message"],
      confirm=lambda message, minutes_from_now=None, at_time=None, kind="reminder":
          f"I'll set a {kind} for {_nice(_when(minutes_from_now, at_time))}: {message}.")
def set_reminder(message: str, minutes_from_now=None, at_time=None, kind: str = "reminder"):
    if minutes_from_now is None and not at_time:
        return "Error: need minutes_from_now or at_time."
    t = _when(minutes_from_now, at_time)
    with _lock:
        items = _load("reminders")
        items.append({"id": uuid.uuid4().hex[:6], "message": message, "due": t.isoformat(timespec="seconds"), "kind": kind})
        _save("reminders", items)
    return f"{kind.capitalize()} set for {_nice(t)}."


@tool("list_reminders", "List upcoming reminders, timers and alarms.")
def list_reminders():
    items = sorted(_load("reminders"), key=lambda r: r["due"])
    if not items:
        return "No reminders set."
    return "\n".join(f"[{r['id']}] {r['kind']} at {_nice(dt.datetime.fromisoformat(r['due']))}: {r['message']}" for r in items)


@tool("cancel_reminder", "Cancel a reminder/timer/alarm by its id or by words in its message.",
      {"match": {"type": "string"}}, ["match"],
      confirm=lambda match: f"I'll cancel the reminder matching '{match}'.")
def cancel_reminder(match: str):
    with _lock:
        items = _load("reminders")
        keep = [r for r in items if not (r["id"] == match or match.lower() in r["message"].lower())]
        _save("reminders", keep)
    n = len(items) - len(keep)
    return f"Cancelled {n} reminder(s)." if n else "No matching reminder."


def _scheduler():
    while True:
        now = dt.datetime.now()
        with _lock:
            items = _load("reminders")
            due = [r for r in items if dt.datetime.fromisoformat(r["due"]) <= now]
            if due:
                _save("reminders", [r for r in items if r not in due])
        for r in due:
            if r["kind"] in ("alarm", "timer"):
                try:
                    import winsound
                    for _ in range(3):
                        winsound.Beep(880, 250)
                        time.sleep(0.1)
                except Exception:
                    pass
            prefix = {"timer": "Sir, time's up.", "alarm": "Sir, your alarm.", "reminder": "Sir, a reminder:"}[r["kind"]]
            announce(f"{prefix} {r['message']}")
        time.sleep(5)


def start_scheduler():
    threading.Thread(target=_scheduler, daemon=True).start()


# ---------------------------------------------------------------- notes
@tool("add_note", "Save a note.", {"text": {"type": "string"}}, ["text"],
      confirm=lambda text: f"I'll save a note: {text}")
def add_note(text: str):
    notes = _load("notes")
    notes.append({"text": text, "created": dt.datetime.now().isoformat(timespec="minutes")})
    _save("notes", notes)
    return "Note saved."


@tool("list_notes", "Read saved notes, optionally filtered by a search word.",
      {"search": {"type": "string"}})
def list_notes(search: str | None = None):
    notes = _load("notes")
    if search:
        notes = [n for n in notes if search.lower() in n["text"].lower()]
    if not notes:
        return "No notes found."
    return "\n".join(f"{i + 1}. ({n['created'][:10]}) {n['text']}" for i, n in enumerate(notes[-20:]))


@tool("delete_note", "Delete a note by its number (from list_notes) or matching words.",
      {"match": {"type": "string"}}, ["match"], confirm=lambda match: f"I'll delete the note matching '{match}'.")
def delete_note(match: str):
    notes = _load("notes")
    if match.isdigit() and 0 < int(match) <= len(notes[-20:]):
        target = notes[-20:][int(match) - 1]
        notes.remove(target)
    else:
        before = len(notes)
        notes = [n for n in notes if match.lower() not in n["text"].lower()]
        if len(notes) == before:
            return "No matching note."
    _save("notes", notes)
    return "Deleted."


# ---------------------------------------------------------------- to-dos
@tool("add_todo", "Add an item to the to-do list.", {"task": {"type": "string"}}, ["task"],
      confirm=lambda task: f"I'll add '{task}' to your to-do list.")
def add_todo(task: str):
    todos = _load("todos")
    todos.append({"task": task, "done": False})
    _save("todos", todos)
    return "Added."


@tool("list_todos", "Show the to-do list.")
def list_todos():
    todos = _load("todos")
    if not todos:
        return "The to-do list is empty."
    return "\n".join(f"{i + 1}. [{'x' if t['done'] else ' '}] {t['task']}" for i, t in enumerate(todos))


@tool("complete_todo", "Mark a to-do done by number or matching words. Use remove=true to delete it instead.",
      {"match": {"type": "string"}, "remove": {"type": "boolean"}}, ["match"],
      confirm=lambda match, remove=False: f"I'll {'remove' if remove else 'tick off'} '{match}' on your to-do list.")
def complete_todo(match: str, remove: bool = False):
    todos = _load("todos")
    idx = [int(match) - 1] if match.isdigit() else [i for i, t in enumerate(todos) if match.lower() in t["task"].lower()]
    idx = [i for i in idx if 0 <= i < len(todos)]
    if not idx:
        return "No matching to-do."
    for i in sorted(idx, reverse=True):
        if remove:
            todos.pop(i)
        else:
            todos[i]["done"] = True
    _save("todos", todos)
    return "Done."
