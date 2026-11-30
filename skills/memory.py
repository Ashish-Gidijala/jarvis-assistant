"""Long-term memory: facts about the user (remembered across restarts) + a searchable conversation log."""
import datetime as dt
import json
import re

import config
from core.tools import tool

MEMORY = config.ROOT / "data" / "memory.json"
LOGS = config.ROOT / "data" / "conversations"
PROMPT_LIMIT = 60          # most recent facts included in every request


def _load() -> list[dict]:
    try:
        return json.loads(MEMORY.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _save(items: list[dict]):
    MEMORY.parent.mkdir(exist_ok=True)
    MEMORY.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")


def _second_person(fact: str) -> str:
    """'His favourite colour is red' -> 'your favourite colour is red' (for the spoken confirmation)."""
    s = fact.rstrip(".")
    for a, b in [(r"\bhe is\b", "you are"), (r"\bhe's\b", "you're"), (r"\bhe has\b", "you have"),
                 (r"\bhis\b", "your"), (r"\bhim\b", "you"), (r"\bhe\b", "you"),
                 (r"\b(mr\.? )?ashish's\b", "your"), (r"\b(mr\.? )?ashish is\b", "you are")]:
        s = re.sub(a, b, s, flags=re.I)
    return s[0].lower() + s[1:] if s else s


def facts_for_prompt() -> str:
    facts = _load()[-PROMPT_LIMIT:]
    if not facts:
        return ""
    return ("\nThings you remember about " + config.USER_TITLE + " (use naturally when relevant; don't recite them):\n"
            + "\n".join(f"- {f['fact']}" for f in facts))


SESSION = config.ROOT / "data" / "session_history.json"


def save_session(history: list[dict]):
    """Keep the running conversation on disk so a restart doesn't wipe what we were just talking about."""
    msgs = [{"role": m["role"], "content": m["content"]} for m in history
            if m.get("role") in ("user", "assistant") and m.get("content")]
    SESSION.write_text(json.dumps({"saved": dt.datetime.now().isoformat(timespec="seconds"),
                                   "history": msgs[-2 * config.HISTORY_TURNS:]}, ensure_ascii=False), encoding="utf-8")


def load_session(max_age_hours: float = 24) -> list[dict]:
    try:
        d = json.loads(SESSION.read_text(encoding="utf-8"))
        if dt.datetime.now() - dt.datetime.fromisoformat(d["saved"]) > dt.timedelta(hours=max_age_hours):
            return []
        return d["history"]
    except (OSError, json.JSONDecodeError, KeyError, ValueError):
        return []


def log_exchange(user: str, assistant: str, persona: str):
    LOGS.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now()
    with open(LOGS / f"{now:%Y-%m}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"time": now.isoformat(timespec="seconds"), "persona": persona,
                            "user": user, "assistant": assistant}, ensure_ascii=False) + "\n")


@tool("remember", "Save a lasting fact about the user - preferences, people, birthdays, projects, habits - "
                  "so you remember it in future sessions. Use when the user says 'remember...' or shares something "
                  "clearly worth keeping.",
      {"fact": {"type": "string", "description": "Short, self-contained fact, e.g. 'His sister Priya's birthday is 12 March'"}},
      ["fact"], confirm=lambda fact: f"I'll remember that {_second_person(fact)}.")
def remember(fact: str):
    items = _load()
    if any(f["fact"].lower() == fact.lower() for f in items):
        return "Already remembered."
    items.append({"fact": fact, "added": dt.date.today().isoformat()})
    _save(items)
    return "Remembered."


@tool("recall_memories", "Look through everything remembered about the user, optionally filtered by a word.",
      {"search": {"type": "string"}})
def recall_memories(search: str | None = None):
    items = _load()
    if search:
        words = search.lower().split()
        items = [f for f in items if any(w in f["fact"].lower() for w in words)]
    if not items:
        return "Nothing remembered" + (f" about '{search}'." if search else " yet.")
    return "\n".join(f"- {f['fact']} (since {f['added']})" for f in items[-40:])


@tool("forget_memory", "Delete a remembered fact (matching words).", {"match": {"type": "string"}}, ["match"],
      confirm=lambda match: f"I'll forget what I know about '{match}'.")
def forget_memory(match: str):
    items = _load()
    keep = [f for f in items if match.lower() not in f["fact"].lower()]
    _save(keep)
    n = len(items) - len(keep)
    return f"Forgot {n} fact(s)." if n else "Nothing matched."


@tool("search_past_conversations", "Search earlier conversations with the user, e.g. 'what did I ask you about "
                                   "laptops last week'.",
      {"query": {"type": "string"}, "days": {"type": "integer", "description": "How far back (default 365)"}},
      ["query"])
def search_past_conversations(query: str, days: int = 365):
    since = dt.datetime.now() - dt.timedelta(days=days)
    words = [w for w in query.lower().split() if len(w) > 2]
    hits = []
    for f in sorted(LOGS.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if dt.datetime.fromisoformat(e["time"]) < since:
                continue
            text = (e["user"] + " " + e["assistant"]).lower()
            score = sum(w in text for w in words)
            if score:
                hits.append((score, e))
    if not hits:
        return "No matching past conversations."
    hits.sort(key=lambda x: (-x[0], x[1]["time"]))
    return "\n".join(f"[{e['time'][:16]}] You: {e['user'][:150]} | Reply: {e['assistant'][:200]}" for _, e in hits[:8])
