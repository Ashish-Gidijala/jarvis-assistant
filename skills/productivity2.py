"""Dictation mode, follow-up reminders (nudge if someone doesn't reply), weekly report, file search by meaning."""
import datetime as dt
import json
import re
from pathlib import Path

import config
from core.tools import tool

DATA = config.ROOT / "data"
DICTATION = DATA / "dictation.json"
FOLLOWUPS = DATA / "followups.json"
REPORTS = Path.home() / "Documents" / "JARVIS Reports"
DICT_DIR = Path.home() / "Documents" / "JARVIS Dictation"


def _load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _save(p: Path, obj):
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")


# ================================================================ dictation
def dictation_active() -> bool:
    return bool(_load(DICTATION, {}).get("active"))


@tool("start_dictation", "Start dictation mode: the user speaks freely (no wake word needed) and JARVIS writes it up "
                         "cleanly as a document, an email draft or a note. They say 'stop dictation' to finish.",
      {"mode": {"type": "string", "enum": ["document", "email", "note"]},
       "title": {"type": "string"}, "to": {"type": "string", "description": "Email recipient (for email mode)"}})
def start_dictation(mode: str = "document", title: str | None = None, to: str | None = None):
    _save(DICTATION, {"active": True, "mode": mode, "title": title or f"Dictation {dt.datetime.now():%d %b %H%M}",
                      "to": to, "segments": []})
    return ("Dictation started. Tell the user: speak freely, take your time; say 'new paragraph', 'scratch that' to "
            "remove the last bit, and 'stop dictation' when done.")


STOP_RE = re.compile(r"\b(stop|end|finish|done with)\b.{0,12}\b(dictation|dictating)\b|^that'?s all\b", re.I)


def dictation_utterance(text: str) -> str | None:
    """Handle one spoken piece while dictating. Returns something to say, or None to stay quiet."""
    s = _load(DICTATION, {})
    low = text.lower().strip(" .!?")
    if STOP_RE.search(low):
        return finish_dictation()
    if re.fullmatch(r"(scratch that|delete that|undo that|remove that)", low):
        if s["segments"]:
            s["segments"].pop()
            _save(DICTATION, s)
        return "Removed."
    if re.fullmatch(r"(new paragraph|next paragraph|new line)", low):
        s["segments"].append("\n\n")
    else:
        s["segments"].append(text.strip())
    _save(DICTATION, s)
    return None


@tool("stop_dictation", "Finish dictation and save the cleaned-up text.")
def finish_dictation():
    from skills.content import _gem
    s = _load(DICTATION, {})
    DICTATION.unlink(missing_ok=True)
    raw = " ".join(s.get("segments", [])).replace(" \n\n ", "\n\n").strip()
    if not raw:
        return "Dictation ended - nothing was recorded."
    clean = _gem(f"Clean up this dictated text ({s['mode']}): fix punctuation, capitalisation and paragraphing, remove "
                 "filler words (um, uh, like) and false starts, and fix obvious speech-recognition mistakes. Keep the "
                 "speaker's words and meaning - don't add content." + (" Format it as an email body signed " + config.USER_NAME + "."
                                                                       if s["mode"] == "email" else "")
                 + f"\n\nDICTATED TEXT:\n{raw}")
    title = s["title"]
    if s["mode"] == "note":
        from skills.productivity import add_note
        add_note(clean)
        where = "saved to your notes"
    elif s["mode"] == "email":
        from skills import google_services as gs
        if not gs.connected():
            return gs.NOT_SET_UP
        gs._send(s.get("to") or "", title, clean, draft=True)
        where = "saved as a Gmail draft" + (f" to {s['to']}" if s.get("to") else " (add the recipient in Gmail)")
    else:
        import docx
        DICT_DIR.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^\w\- ]", "", title)[:60] or "Dictation"
        path = DICT_DIR / f"{safe}.docx"
        d = docx.Document()
        d.add_heading(title, 1)
        for para in clean.split("\n\n"):
            d.add_paragraph(para.strip())
        d.save(path)
        import os
        os.startfile(path)
        where = f"saved and opened: {path}"
    return f"Dictation finished ({len(clean.split())} words), {where}."


# ================================================================ follow-up reminders
@tool("follow_up_reminder", "Watch an email the user sent and remind them if the person hasn't replied by a deadline "
                            "(and say when they do reply).",
      {"person": {"type": "string", "description": "Recipient name or email"},
       "by": {"type": "string", "description": "Deadline YYYY-MM-DD (default 3 days)"},
       "subject": {"type": "string", "description": "Optional words from the subject"}},
      ["person"])
def follow_up_reminder(person: str, by: str | None = None, subject: str | None = None):
    from skills import google_services as gs
    from skills.gmail_tools import _ids
    if not gs.connected():
        return gs.NOT_SET_UP
    ids = _ids(f"in:sent to:{person}" + (f" subject:({subject})" if subject else ""), 1)
    if not ids:
        return f"I couldn't find an email you sent to {person}" + (f" about {subject}." if subject else ".")
    m = gs._svc("gmail", "v1").users().messages().get(userId="me", id=ids[0], format="metadata",
                                                       metadataHeaders=["To", "Subject"]).execute()
    h = gs._headers(m)
    deadline = by or (dt.date.today() + dt.timedelta(days=3)).isoformat()
    f = _load(FOLLOWUPS, [])
    f.append({"thread": m["threadId"], "sent_ms": int(m["internalDate"]), "to": h.get("to", person),
              "subject": h.get("subject", ""), "deadline": deadline, "nudged": False})
    _save(FOLLOWUPS, f)
    return f"Watching '{h.get('subject', '')}' to {h.get('to', person)}. I'll tell you when they reply, or nudge you on {deadline}."


@tool("list_follow_ups", "List emails being watched for replies.")
def list_follow_ups():
    f = _load(FOLLOWUPS, [])
    return "\n".join(f"- '{x['subject']}' to {x['to']} (nudge on {x['deadline']})" for x in f) or "No follow-ups being watched."


@tool("cancel_follow_up", "Stop watching an email for a reply.", {"match": {"type": "string"}}, ["match"])
def cancel_follow_up(match: str):
    f = _load(FOLLOWUPS, [])
    keep = [x for x in f if match.lower() not in (x["subject"] + x["to"]).lower()]
    _save(FOLLOWUPS, keep)
    return f"Stopped watching {len(f) - len(keep)}."


def check_follow_ups() -> list[str]:
    """For the proactive loop."""
    from email.utils import parseaddr
    from skills import google_services as gs
    f = _load(FOLLOWUPS, [])
    if not f or not gs.connected():
        return []
    u = gs._svc("gmail", "v1").users()
    me = u.getProfile(userId="me").execute()["emailAddress"].lower()
    out, keep = [], []
    for x in f:
        t = u.threads().get(userId="me", id=x["thread"], format="metadata", metadataHeaders=["From"]).execute()
        replies = [m for m in t.get("messages", []) if int(m["internalDate"]) > x["sent_ms"]
                   and parseaddr(gs._headers(m).get("from", ""))[1].lower() != me]
        name = parseaddr(x["to"])[0] or parseaddr(x["to"])[1] or x["to"]
        if replies:
            out.append(f"Sir, {name} replied to your email about {x['subject']}.")
            continue
        if not x["nudged"] and dt.date.today().isoformat() >= x["deadline"]:
            out.append(f"Sir, still no reply from {name} about {x['subject']}. Shall I draft a polite follow-up?")
            x["nudged"] = True
        keep.append(x)
    _save(FOLLOWUPS, keep)
    return out


# ================================================================ weekly report
@tool("weekly_report", "Generate the weekly review: habits, spending, screen time, focus sessions, goals, learning, "
                       "job applications, portfolio, upcoming bills - spoken summary + saved report.")
def weekly_report():
    from skills.content import _gem
    from skills import life, study, career, finance, gmail_tools, wellbeing, journal
    def safe(fn, *a):
        try:
            return fn(*a)
        except Exception as e:
            return f"(unavailable: {type(e).__name__})"
    screen = wellbeing.week_totals()
    top = sorted(screen.items(), key=lambda x: -x[1])[:8]
    focus = [s for s in _load(DATA / "focus_log.json", []) if s["end"] >= (dt.date.today() - dt.timedelta(days=7)).isoformat()]
    data = {
        "habits_and_goals": safe(life.habit_status),
        "spending_this_week": safe(life.expense_report, "week"),
        "screen_time_hours": {k: round(v / 3600, 1) for k, v in top},
        "total_screen_hours": round(sum(screen.values()) / 3600, 1),
        "focus_sessions": f"{len(focus)} sessions, {sum(s['minutes'] for s in focus)} minutes",
        "learning": safe(study.course_progress),
        "job_applications": safe(career.list_applications),
        "portfolio": safe(finance.portfolio_status) if finance._load() else "no portfolio",
        "bills_next_week": safe(gmail_tools.list_bills, 7),
        "mood_and_energy_this_week": journal.mood_summary(7) or "no check-ins",
        "mood_patterns_30_days": safe(journal.mood_patterns, 30) if len(journal.entries(30)) >= 5 else "not enough data",
    }
    report = _gem("Write " + config.USER_TITLE + "'s weekly review in Markdown, like a sharp personal chief of staff. Start with "
                  "'## Summary' (3 spoken sentences: the headline wins and the one thing to improve), then sections for "
                  "each area that has data, with specific numbers, then '## Focus for next week' (3 bullets). Skip "
                  f"empty areas. Week ending {dt.date.today():%d %B %Y}.\nDATA:\n{json.dumps(data, ensure_ascii=False)}")
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / f"Week ending {dt.date.today():%Y-%m-%d}.md"
    path.write_text(f"# Weekly review - {dt.date.today():%d %B %Y}\n\n{report}", encoding="utf-8")
    summary = report.split("## Summary", 1)[-1].split("##", 1)[0].strip()
    return f"Report saved to {path}\nSummary: {summary[:900]}"


# ================================================================ file search by meaning
def _index_confirm(folders=None):
    return ("I'll read your Documents, Downloads and Desktop files into the search index. Their text goes to Google's "
            "embedding service to make them searchable by meaning. This can take a few minutes the first time.")


@tool("index_my_files", "Index the user's Documents, Downloads and Desktop so files can be found by what they're about "
                        "(re-run any time to pick up new files).", confirm=_index_confirm)
def index_my_files():
    from skills.files import search_roots
    from skills.study import KB
    kb, total = KB(), 0
    for root in [r for r in search_roots() if r.name in ("Documents", "Downloads", "Desktop")]:
        changed, _ = kb.index(root)
        total += changed
    return f"Indexed. {total} files (re)read; {len(kb.meta['files'])} files searchable."


@tool("find_file", "Find a file by what it's about, e.g. 'the PDF about my internship offer', 'my electricity bill "
                   "from March', 'notes on neural networks'. Searches file contents (if indexed) and names.",
      {"description": {"type": "string"}}, ["description"])
def find_file(description: str):
    from skills.files import search_roots, _walk
    from skills.study import KB, _embed
    import numpy as np
    hits: dict[str, float] = {}
    kb = KB()
    if kb.meta["chunks"]:
        q = _embed([description], "RETRIEVAL_QUERY")[0]
        scores = kb.vecs @ q
        for i in np.argsort(-scores)[:40]:
            f = kb.meta["chunks"][i]["file"]
            hits[f] = max(hits.get(f, 0), float(scores[i]))
    words = [w for w in re.findall(r"\w+", description.lower()) if len(w) > 2 and w not in
             {"the", "about", "file", "files", "my", "from", "pdf", "document", "with", "and", "for", "that"}]
    if words:
        own = str(config.ROOT).lower()
        for root in search_roots():
            for f in _walk(root, 60000):
                if str(f).lower().startswith(own):
                    continue
                name = f.name.lower()
                n = sum(w in name for w in words)
                if n:
                    hits[str(f)] = max(hits.get(str(f), 0), 0.4 + 0.15 * n)
    if not hits:
        return ("Nothing found." + ("" if kb.meta["chunks"] else
                                    " Tip: run index_my_files so I can search inside documents, not just names."))
    best = sorted(hits.items(), key=lambda x: -x[1])[:6]
    note = "" if kb.meta["chunks"] else "\n(Only file names were searched - index_my_files lets me search contents.)"
    return "Best matches:\n" + "\n".join(f"{i + 1}. {p}" for i, (p, _) in enumerate(best) if Path(p).exists()) + note
