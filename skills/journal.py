"""End-of-day check-in: a short spoken journal. Tracks mood and energy, finds patterns over time.

The conversation runs like dictation: once started, everything the user says goes straight here (no wake word),
JARVIS reacts in a sentence and asks the next question. At the end the entry is summarised and saved.
"""
import datetime as dt
import json
import re
from collections import Counter
from pathlib import Path
from statistics import mean

import config
from core.tools import tool

DATA = config.ROOT / "data"
SESSION = DATA / "checkin_session.json"
JOURNAL = DATA / "journal.json"
JOURNAL_DIR = Path.home() / "Documents" / "JARVIS Journal"

QUESTIONS = [
    "How was your day? Anything good happen?",
    "Anything that drained you, or didn't go the way you wanted?",
    "On a scale of one to ten, how's your mood right now? And your energy?",
    "What's the one thing you want to get done tomorrow?",
]
STOP_RE = re.compile(r"\b(stop|end|cancel|finish|that'?s (all|it)|i'?m done)\b.{0,15}\b(check.?in|journal|"
                     r"for (today|now|tonight))?\b", re.I)
SKIP_RE = re.compile(r"^(skip|pass|next|nothing|no|nope|not really|none)\b", re.I)


def _load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _save(p: Path, obj):
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")


def entries(days: int | None = None) -> list[dict]:
    e = _load(JOURNAL, [])
    if days:
        since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
        e = [x for x in e if x["date"] > since]
    return e


def done_today() -> bool:
    today = dt.date.today().isoformat()
    return any(x["date"] == today for x in entries(2))


def check_in_active() -> bool:
    return bool(_load(SESSION, {}).get("active"))


# ---------------------------------------------------------------- the conversation
@tool("start_check_in",
      "Start the end-of-day check-in: a short spoken journal (how the day went, what drained you, mood and energy "
      "1-10, one goal for tomorrow). Use for 'let's check in', 'end of day check-in', 'journal', 'debrief my day'. "
      "The user just talks - no wake word needed until it's finished.")
def start_check_in():
    _save(SESSION, {"active": True, "step": 0, "answers": [], "started": dt.datetime.now().isoformat()})
    hello = "Let's do your check-in, sir." if not done_today() else "Another check-in today - I'll add it to tonight's."
    return f"Check-in started. Say exactly this to the user: \"{hello} {QUESTIONS[0]}\""


def _react(answer: str, next_q: str | None) -> str:
    """One short human reaction to what the user said, then the next question."""
    from core.brain import quick_llm
    ask = f" Then ask exactly: \"{next_q}\"" if next_q else ""
    try:
        line = quick_llm(f"You are JARVIS doing an end-of-day check-in with Mr. {config.USER_NAME}. He just said: "
                         f"\"{answer}\". Reply with ONE short, warm, natural sentence reacting to it (no advice "
                         f"unless it's obvious, no questions of your own, call him sir at most once).{ask} "
                         "Output only the words to speak.")
        line = line.strip().strip('"')
        if line and len(line) < 400:
            return line if not next_q or next_q.split("?")[0][:20].lower() in line.lower() else f"{line} {next_q}"
    except Exception:
        pass
    return next_q or "Thank you, sir."


def check_in_utterance(text: str) -> str:
    """Handle one answer during the check-in. Returns what to say next."""
    s = _load(SESSION, {})
    low = text.lower().strip(" .!?")
    if STOP_RE.search(low) and len(low.split()) <= 6:
        if not any(a for a in s.get("answers", [])):
            SESSION.unlink(missing_ok=True)
            return "No problem, sir. We'll skip it tonight."
        return finish_check_in()
    s["answers"].append("" if SKIP_RE.match(low) and len(low.split()) <= 3 else text.strip())
    s["step"] += 1
    _save(SESSION, s)
    if s["step"] >= len(QUESTIONS):
        return finish_check_in()
    nxt = QUESTIONS[s["step"]]
    return nxt if not s["answers"][-1] else _react(text, nxt)


def finish_check_in() -> str:
    from skills.content import _gem
    s = _load(SESSION, {})
    SESSION.unlink(missing_ok=True)
    qa = "\n".join(f"Q: {q}\nA: {a or '(skipped)'}" for q, a in zip(QUESTIONS, s.get("answers", [])))
    try:
        e = _gem("Turn this end-of-day check-in into a journal entry. Reply as JSON with keys: "
                 "mood (integer 1-10, or null if he gave none - infer only if clearly stated), energy (1-10 or null), "
                 "highlights (short string), lowlights (short string), tomorrow (short string - his one goal, or ''), "
                 "tags (2-5 lowercase topic words like 'work','gym','friends','sleep','exams','job hunt'), "
                 "entry (3-5 sentence first-person journal paragraph in his words), "
                 "closing (one warm spoken sentence from JARVIS to end the check-in, mention tomorrow's goal if any).\n\n"
                 + qa, json_mode=True)
        if isinstance(e, list):
            e = e[0]
    except Exception as ex:
        e = {"mood": None, "energy": None, "highlights": "", "lowlights": "", "tomorrow": "", "tags": [],
             "entry": qa, "closing": "Saved, sir. Rest well."}
        print(f"  [check-in summary failed: {ex}]")

    def num(v):
        try:
            return max(1, min(10, int(v)))
        except (TypeError, ValueError):
            return None
    today = dt.date.today()
    rec = {"date": today.isoformat(), "time": dt.datetime.now().strftime("%H:%M"), "mood": num(e.get("mood")),
           "energy": num(e.get("energy")), "highlights": e.get("highlights", ""), "lowlights": e.get("lowlights", ""),
           "tomorrow": e.get("tomorrow", ""), "tags": e.get("tags", [])[:5], "entry": e.get("entry", "")}
    all_e = _load(JOURNAL, [])
    all_e.append(rec)
    _save(JOURNAL, all_e)

    JOURNAL_DIR.mkdir(parents=True, exist_ok=True)                  # readable monthly journal file
    md = JOURNAL_DIR / f"{today:%Y-%m}.md"
    scores = " · ".join(x for x in [f"Mood {rec['mood']}/10" if rec["mood"] else "",
                                    f"Energy {rec['energy']}/10" if rec["energy"] else ""] if x)
    with md.open("a", encoding="utf-8") as f:
        f.write(f"\n## {today:%A %d %B}  {scores}\n\n{rec['entry']}\n"
                + (f"\n**Tomorrow:** {rec['tomorrow']}\n" if rec["tomorrow"] else ""))

    if rec["tomorrow"]:
        try:
            from skills.productivity import add_todo
            add_todo(rec["tomorrow"])
        except Exception:
            pass
    note = _streak_note(all_e)
    return " ".join(x for x in [e.get("closing", "Saved, sir."), note,
                                "(I've added tomorrow's goal to your to-dos.)" if rec["tomorrow"] else ""] if x)


def _streak_note(all_e: list[dict]) -> str:
    """A gentle observation if there's a clear recent trend."""
    recent = [x["mood"] for x in all_e[-3:] if x.get("mood")]
    if len(recent) == 3 and all(m <= 4 for m in recent):
        return "Your mood's been low three check-ins running, sir - worth going easy on yourself, or talking to someone."
    days = {x["date"] for x in all_e}
    streak, d = 0, dt.date.today()
    while d.isoformat() in days:
        streak, d = streak + 1, d - dt.timedelta(days=1)
    return f"That's a {streak}-day check-in streak." if streak in (3, 7, 14, 30, 50, 100) else ""


# ---------------------------------------------------------------- patterns
def _daily_context(day: str) -> dict:
    """What else happened that day (from data JARVIS already keeps) - for finding patterns."""
    out = {}
    try:
        from skills.wellbeing import _day_totals
        totals = {k: v for k, v in _day_totals(dt.date.fromisoformat(day)).items() if isinstance(v, (int, float))}
        out["screen_h"] = round(sum(totals.values()) / 3600, 1)
        fun = sum(v for k, v in totals.items() if re.search(r"youtube|netflix|instagram|prime|hotstar|game|reddit|"
                                                            r"twitter|x\.com|facebook", k, re.I))
        out["entertainment_h"] = round(fun / 3600, 1)
    except Exception:
        pass
    focus = [f for f in _load(DATA / "focus_log.json", []) if str(f.get("end", "")).startswith(day)]
    out["focus_min"] = sum(f.get("minutes", 0) for f in focus)
    try:
        from skills.life import _load as life_load
        out["habits_done"] = sum(day in h.get("done", []) for h in life_load("habits.json", {}).values())
    except Exception:
        pass
    return out


def mood_summary(days: int = 7) -> dict:
    e = [x for x in entries(days) if x.get("mood") or x.get("energy")]
    if not e:
        return {}
    moods = [x["mood"] for x in e if x.get("mood")]
    energy = [x["energy"] for x in e if x.get("energy")]
    return {"check_ins": len(e), "avg_mood": round(mean(moods), 1) if moods else None,
            "avg_energy": round(mean(energy), 1) if energy else None,
            "best_day": max(e, key=lambda x: x.get("mood") or 0)["date"],
            "lowest_day": min(e, key=lambda x: x.get("mood") or 11)["date"],
            "lowlights": [x["lowlights"] for x in e if x.get("lowlights")][-4:]}


@tool("mood_patterns",
      "Show mood and energy trends from the user's check-ins, and patterns like what his better days have in common "
      "(focus time, screen time, habits, weekdays, topics). Use for 'how's my mood been', 'mood trends', "
      "'what makes my good days', 'read my journal from last week'.",
      {"days": {"type": "integer", "description": "How far back (default 30)"}})
def mood_patterns(days: int = 30):
    e = [x for x in entries(days) if x.get("mood")]
    if not e:
        n = len(entries(days))
        return ("No mood scores yet - " + (f"{n} check-ins without scores." if n else "no check-ins yet.")
                + " Say 'let's check in' tonight to start.")
    moods = [x["mood"] for x in e]
    lines = [f"{len(e)} check-ins over the last {days} days. Average mood {mean(moods):.1f}/10"
             + (f", energy {mean([x['energy'] for x in e if x.get('energy')]):.1f}/10"
                if any(x.get("energy") for x in e) else "") + "."]
    week = [x["mood"] for x in e if x["date"] > (dt.date.today() - dt.timedelta(days=7)).isoformat()]
    prev = [x["mood"] for x in e if (dt.date.today() - dt.timedelta(days=14)).isoformat() < x["date"]
            <= (dt.date.today() - dt.timedelta(days=7)).isoformat()]
    if week and prev:
        diff = mean(week) - mean(prev)
        lines.append(f"This week {mean(week):.1f} vs {mean(prev):.1f} the week before "
                     f"({'up' if diff > 0 else 'down' if diff < 0 else 'flat'}).")
    by_wd = {}
    for x in e:
        by_wd.setdefault(dt.date.fromisoformat(x["date"]).strftime("%A"), []).append(x["mood"])
    if len(by_wd) >= 3:
        wd = sorted(((mean(v), k) for k, v in by_wd.items()), reverse=True)
        lines.append(f"Best weekday: {wd[0][1]} ({wd[0][0]:.1f}); toughest: {wd[-1][1]} ({wd[-1][0]:.1f}).")

    if len(e) >= 5:                                   # compare good days with the rest
        ctx = {x["date"]: _daily_context(x["date"]) for x in e}
        cut = sorted(moods)[len(moods) // 2]
        good = [x for x in e if x["mood"] > cut] or [x for x in e if x["mood"] >= cut]
        rest = [x for x in e if x not in good]
        for key, label in [("focus_min", "minutes of focus"), ("entertainment_h", "hours of entertainment"),
                           ("screen_h", "hours of screen time"), ("habits_done", "habits done")]:
            g = [ctx[x["date"]].get(key) for x in good if ctx[x["date"]].get(key) is not None]
            r = [ctx[x["date"]].get(key) for x in rest if ctx[x["date"]].get(key) is not None]
            if len(g) >= 2 and len(r) >= 2 and abs(mean(g) - mean(r)) >= max(0.5, 0.25 * max(mean(g), mean(r), 1)):
                lines.append(f"On your better days: {mean(g):.1f} {label} vs {mean(r):.1f} on other days.")
        gt, rt = Counter(t for x in good for t in x.get("tags", [])), Counter(t for x in rest for t in x.get("tags", []))
        up = [t for t, c in gt.most_common(5) if c >= 2 and c > rt.get(t, 0)]
        down = [t for t, c in rt.most_common(5) if c >= 2 and c > gt.get(t, 0)]
        if up:
            lines.append(f"Better days often mention: {', '.join(up[:3])}.")
        if down:
            lines.append(f"Harder days often mention: {', '.join(down[:3])}.")
    else:
        lines.append(f"(Patterns need about 5 scored check-ins - {5 - len(e)} more to go.)")
    last = e[-1]
    lines.append(f"Last entry ({last['date']}): mood {last['mood']}, {last.get('highlights') or last.get('entry', '')[:120]}")
    return "\n".join(lines)


@tool("read_journal", "Read back the user's check-in journal entries for a day or recent days.",
      {"date": {"type": "string", "description": "YYYY-MM-DD, 'yesterday', or empty for the last 3 entries"}})
def read_journal(date: str | None = None):
    e = entries()
    if date:
        d = {"today": dt.date.today(), "yesterday": dt.date.today() - dt.timedelta(days=1)}.get(date.lower())
        if d is None:
            try:
                import dateparser
                p = dateparser.parse(date, settings={"PREFER_DATES_FROM": "past"})
                d = p.date() if p else None
            except Exception:
                d = None
        e = [x for x in e if d and x["date"] == d.isoformat()]
    else:
        e = e[-3:]
    if not e:
        return "No journal entries for that."
    return "\n\n".join(f"{x['date']} (mood {x.get('mood') or '?'}, energy {x.get('energy') or '?'}): {x['entry']}"
                       for x in e)
