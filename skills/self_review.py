"""Nightly self-improvement: JARVIS reviews the day's conversations and problems, works out where he failed or
misunderstood, and proposes concrete improvements - new behaviour rules, new skills, setting tweaks, or code changes.
Nothing is applied without the user's approval ("apply improvement 2")."""
import datetime as dt
import json
import re
from pathlib import Path

import config
from core import events
from core.tools import tool

PATH = config.ROOT / "data" / "improvements.json"
REPORTS = Path.home() / "Documents" / "JARVIS Reports"
TUNABLE = {   # settings the review may suggest changing (and that can be changed safely by voice)
    "VOICE_ID_THRESHOLD": float, "WAKE_THRESHOLD": float, "WAKE_BARGE_THRESHOLD": float, "FOLLOW_UP_SECONDS": float,
    "CHECK_IN_TIME": str, "LIVE_IDLE_MINUTES": float, "BREAK_REMINDER_MINUTES": int, "EYE_BREAK_MINUTES": int,
    "PRESENCE_AWAY_SECONDS": int, "PRESENCE_LOCK_SECONDS": int, "STOCK_ALERT_PCT": float, "GOALS_HOUR": int,
    "WEEKLY_REPORT_HOUR": int, "MEETING_HEADS_UP": int, "STREAM_REPLIES": bool, "TONE_AWARE": bool,
    "SCREEN_AWARE": bool, "CLAP_WAKE": bool, "BARGE_IN": bool,
}

REVIEW = """You are JARVIS reviewing your OWN performance as Mr. Ashish's voice assistant, to get better.
Period: {period}. Below are your conversations with him (his words -> your reply, with tools used where known) and
the problems logged by the system (tool errors, failed services, retries, permission denials).

Find where you FAILED or fell short: misunderstood requests, wrong tool, he had to repeat or rephrase, he corrected
you, errors, slow or overly long answers, things you said you couldn't do, repeated failures of a service. Ignore
one-off network blips. For each real problem propose ONE concrete fix of one of these types:
- "rule": a behaviour rule to add to your instructions (short, imperative, general)
- "skill": a new ability to build (describe it precisely - it will be written as a plugin)
- "setting": change one of these settings: {tunable}  (give "setting" and "value")
- "code": a change to JARVIS's own code that a developer must make (describe file/behaviour precisely)
Existing behaviour rules (don't duplicate): {rules}
Return JSON: {{"summary": "2 spoken sentences on how the period went", "score": 1-10,
"improvements": [{{"title": "...", "problem": "what went wrong, with a quoted example", "type": "rule|skill|setting|code",
"proposal": "the rule text / skill description / code change", "setting": "", "value": "", "priority": "high|medium|low"}}]}}
Max 6 improvements, most valuable first. If everything went well, say so and return few or none.

CONVERSATIONS:
{convos}

LOGGED PROBLEMS:
{issues}""".replace("Mr. Ashish", config.USER_TITLE)


def _load() -> dict:
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"last_review": "", "items": [], "reports": []}


def _save(d: dict):
    PATH.parent.mkdir(exist_ok=True)
    PATH.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")


def _conversations(since: str) -> list[dict]:
    from skills.memory import LOGS
    out = []
    for f in sorted(LOGS.glob("*.jsonl"))[-2:]:
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e["time"] >= since:
                out.append(e)
    return out


def review(since: str | None = None) -> dict:
    from core import issues
    from skills.corrections import _load as rules
    d = _load()
    since = since or d.get("last_review") or (dt.datetime.now() - dt.timedelta(days=1)).isoformat(timespec="seconds")
    convos = _conversations(since)
    probs = issues.since(since)
    now = dt.datetime.now().isoformat(timespec="seconds")
    if len(convos) < 3 and len(probs) < 3:
        d["last_review"] = now
        _save(d)
        return {"summary": "Too little activity to review.", "improvements": []}
    conv_txt = "\n".join(f"[{c['time'][11:16]}] {c['user'][:220]} -> {c['assistant'][:260]}" for c in convos[-120:])
    seen, iss = set(), []
    for p in probs:                                   # de-duplicate repeated errors
        key = (p.get("kind"), (p.get("line") or p.get("name") or "")[:60])
        if key in seen:
            continue
        seen.add(key)
        iss.append(f"[{p['t'][11:16]}] {p.get('kind')}: " + "; ".join(f"{k}={v}" for k, v in p.items() if k not in ("t", "kind")))
    from skills.content import _gem
    prompt = REVIEW.format(period=f"{since[:16]} to {now[:16]}", tunable=", ".join(TUNABLE),
                           rules="; ".join(r["rule"] for r in rules()) or "(none)",
                           convos=conv_txt[-14000:] or "(none)", issues="\n".join(iss[-80:])[-6000:] or "(none)")
    try:
        out = _gem(prompt, json_mode=True)
    except Exception:
        from skills.people import _llm_json
        out = _llm_json(prompt)
    if isinstance(out, list):
        out = out[0]
    n = max([i["n"] for i in d["items"]] + [0])
    new = []
    for imp in (out.get("improvements") or [])[:6]:
        n += 1
        imp.update(n=n, status="proposed", created=now[:10])
        new.append(imp)
    d["items"] = (d["items"] + new)[-60:]
    d["last_review"] = now
    d["reports"] = (d.get("reports", []) + [{"date": now[:10], "summary": out.get("summary", ""),
                                            "score": out.get("score"), "items": [i["n"] for i in new]}])[-30:]
    _save(d)
    REPORTS.mkdir(parents=True, exist_ok=True)
    md = REPORTS / f"Self-review {now[:10]}.md"
    md.write_text(f"# JARVIS self-review - {now[:10]}\n\n**Score:** {out.get('score', '?')}/10  \n{out.get('summary', '')}\n\n"
                  f"_{len(convos)} conversations, {len(probs)} logged problems reviewed._\n\n" +
                  "".join(f"## {i['n']}. {i.get('title', '')} ({i.get('type')}, {i.get('priority', '')})\n"
                          f"**Problem:** {i.get('problem', '')}\n\n**Proposal:** {i.get('proposal', '')}"
                          + (f" (`{i.get('setting')} = {i.get('value')}`)" if i.get("type") == "setting" else "") + "\n\n"
                          for i in new), encoding="utf-8")
    out["file"] = str(md)
    out["new"] = new
    return out


def nightly_check():
    """Proactive hook: once a day, late evening (or the next time JARVIS runs if the laptop was off)."""
    if not config.SELF_REVIEW:
        return
    d = _load()
    now = dt.datetime.now()
    last = d.get("last_review", "")[:10]
    due = (now.hour >= 23 and last != now.date().isoformat()) or \
          (last and last < (now.date() - dt.timedelta(days=1)).isoformat() and now.hour >= 8)
    if not d.get("last_review"):
        d["last_review"] = now.isoformat(timespec="seconds")       # start the clock on first run
        _save(d)
        return
    if due:
        out = review()
        d = _load()
        d.setdefault("pending_morning", True)
        _save(d)
        if out.get("new"):
            print(f"  [self-review: {len(out['new'])} improvement ideas]")


def morning_note() -> str | None:
    """For the briefing: one line about last night's review, then cleared."""
    d = _load()
    if not d.get("pending_morning"):
        return None
    d["pending_morning"] = False
    _save(d)
    rep = (d.get("reports") or [None])[-1]
    if not rep or not rep.get("items"):
        return None
    return (f"I reviewed my performance last night ({rep.get('score', '?')}/10): {rep.get('summary', '')} "
            f"I have {len(rep['items'])} improvement idea(s) - say 'show my improvement ideas'.")


@tool("run_self_review", "JARVIS reviews his recent conversations and errors now and proposes improvements to himself.")
def run_self_review():
    events.progress("Reviewing my recent performance, sir.")
    out = review()
    if not out.get("new"):
        return out.get("summary", "Nothing to improve right now.")
    return (f"{out.get('summary', '')} Score {out.get('score', '?')}/10. Ideas: " +
            "; ".join(f"#{i['n']} {i.get('title')} ({i.get('type')})" for i in out["new"]) +
            f". Report saved to {out['file']}. He can say 'apply improvement N' or 'reject improvement N'.")


@tool("list_improvements", "Show JARVIS's self-improvement ideas from his reviews (proposed / applied / rejected).",
      {"status": {"type": "string", "enum": ["proposed", "applied", "rejected", "all"]}})
def list_improvements(status: str = "proposed"):
    items = [i for i in _load()["items"] if status == "all" or i["status"] == status]
    if not items:
        return f"No {status} improvement ideas." + (" Say 'review yourself' to run a review now." if status == "proposed" else "")
    return "\n".join(f"#{i['n']} [{i['type']}, {i.get('priority', '')}] {i.get('title')}: {i.get('proposal', '')[:220]}"
                     + (f" ({i.get('setting')} -> {i.get('value')})" if i["type"] == "setting" else "")
                     + (f"\n   problem: {i.get('problem', '')[:200]}" if status != "all" else "") for i in items[-12:])


def _set_config(name: str, value) -> str:
    cfg = config.ROOT / "config.py"
    text = cfg.read_text(encoding="utf-8")
    typ = TUNABLE[name]
    if typ is bool:
        v = str(value).strip().lower() in ("true", "1", "yes", "on")
        lit = "True" if v else "False"
    elif typ is str:
        v = str(value).strip().strip("'\"")
        lit = json.dumps(v)
    else:
        v = typ(float(value))
        lit = repr(v)
    new, k = re.subn(rf"(?m)^({name}\s*=\s*)(.*?)(\s+#.*)?$", lambda m: m.group(1) + lit + (m.group(3) or ""),
                     text, count=1)
    if not k:
        return f"Couldn't find {name} in config.py."
    cfg.write_text(new, encoding="utf-8")
    setattr(config, name, v)
    return f"{name} set to {lit} (active now)."


def _apply_confirm(item: str, **_):
    i = next((x for x in _load()["items"] if str(x["n"]) == str(item).lstrip("#")), None)
    if i and i["type"] == "setting":
        return f"I'll change the setting {i.get('setting')} to {i.get('value')}"
    return None


@tool("apply_improvement", "Apply one of JARVIS's self-improvement ideas by number (rules are added, settings changed, "
                           "skills built for review; code changes are written up for the developer).",
      {"item": {"type": "string"}}, ["item"], confirm=_apply_confirm)
def apply_improvement(item: str):
    d = _load()
    i = next((x for x in d["items"] if str(x["n"]) == str(item).lstrip("#")), None)
    if not i:
        return "No improvement with that number."
    kind = i["type"]
    if kind == "rule":
        from skills.corrections import _load as load_rules, _save as save_rules
        rules = load_rules()
        rules.append({"rule": i["proposal"].strip(), "added": dt.date.today().isoformat(), "from": f"self-review #{i['n']}"})
        save_rules(rules[-25:])
        result = f"New rule active: {i['proposal']}"
    elif kind == "setting":
        if i.get("setting") not in TUNABLE:
            return f"{i.get('setting')} isn't a setting I'm allowed to change by myself."
        result = _set_config(i["setting"], i.get("value"))
    elif kind == "skill":
        from skills.self_build import learn_new_skill
        result = learn_new_skill(i["proposal"])          # writes it, opens it for review, asks before installing
    else:
        todo = config.ROOT / "IMPROVEMENTS_TODO.md"
        with todo.open("a", encoding="utf-8") as f:
            f.write(f"\n## #{i['n']} {i.get('title')} ({dt.date.today()})\n**Problem:** {i.get('problem')}\n\n"
                    f"**Change:** {i.get('proposal')}\n")
        result = (f"That one needs a change to my own code, so I've added it to {todo.name} in the JARVIS folder - "
                  "double-click 'Fix JARVIS.bat' and pick it from the list. It drafts the change with Gemini and "
                  "shows you the diff before applying anything.")
    i["status"] = "applied" if not result.startswith(("The user declined", "No ", "Couldn't")) else i["status"]
    i["applied"] = dt.date.today().isoformat()
    _save(d)
    return result


@tool("reject_improvement", "Reject one of JARVIS's self-improvement ideas.", {"item": {"type": "string"}}, ["item"])
def reject_improvement(item: str):
    d = _load()
    for i in d["items"]:
        if str(i["n"]) == str(item).lstrip("#"):
            i["status"] = "rejected"
            _save(d)
            return f"Dropped idea #{i['n']}."
    return "No improvement with that number."
