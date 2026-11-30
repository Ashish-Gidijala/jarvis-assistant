"""Job-hunt guard + insights.

Assessment & deadline guard: every couple of hours JARVIS reads new job emails, spots online assessments, take-home
assignments and interview invites, updates the tracker, BLOCKS TIME on the calendar (prep/attempt slot before the
deadline, the interview itself), writes a prep plan for each, and reminds 48h / 24h / 3h before deadlines.
Insights: funnel (found -> applied -> responses -> interviews -> offers), response rates by company type, source and
resume version (base vs tailored), time to response, rejection patterns - plus a visual pipeline dashboard.
"""
import datetime as dt
import json
import os
import re
import threading
from pathlib import Path

import config
from core import events
from core.tools import tool

DATA = config.ROOT / "data"
ASSESS = DATA / "assessments.json"
CTYPES = DATA / "company_types.json"
CAREER = Path.home() / "Documents" / "JARVIS Career"
QUERY = ('newer_than:{days}d -category:promotions -category:social (subject:(assessment OR "coding test" OR "online test" '
         'OR "coding challenge" OR assignment OR "take-home" OR "take home" OR interview OR "next round" OR shortlisted '
         'OR "technical round" OR offer OR unfortunately) OR from:(hackerrank OR hackerearth OR codesignal OR mettl OR '
         'codility OR testgorilla OR imocha OR karat OR hirepro OR mercer OR coderbyte OR greenhouse OR lever OR ashbyhq))')


def _load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _save(p, obj):
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(obj, indent=1, ensure_ascii=False), encoding="utf-8")


def _llm_json(prompt: str, big: bool = False):
    from skills.research_pro import _llm
    return _llm(prompt, json_mode=True, big=big, max_tokens=2500)


# ---------------------------------------------------------------- calendar helpers
def _cal():
    from skills import google_services as gs
    return gs._svc("calendar", "v3")


def _busy(start: dt.datetime, end: dt.datetime) -> bool:
    tz = dt.datetime.now().astimezone().tzinfo
    r = _cal().freebusy().query(body={"timeMin": start.astimezone(tz).isoformat(), "timeMax": end.astimezone(tz).isoformat(),
                                      "items": [{"id": "primary"}]}).execute()
    return bool(r["calendars"]["primary"]["busy"])


def _add_event(title: str, start: dt.datetime, minutes: int, desc: str) -> str | None:
    tz = dt.datetime.now().astimezone().tzinfo
    s = start.replace(tzinfo=start.tzinfo or tz)
    ev = _cal().events().insert(calendarId="primary", body={
        "summary": title, "description": desc + "\n\n(added by JARVIS)",
        "start": {"dateTime": s.isoformat()}, "end": {"dateTime": (s + dt.timedelta(minutes=minutes)).isoformat()},
        "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 30}]}}).execute()
    return ev.get("id")


def _slot_before(deadline: dt.datetime, minutes: int) -> dt.datetime:
    """A free evening slot (6-10 PM, or 10 AM-1 PM on weekends) at least a few hours before the deadline."""
    now = dt.datetime.now().astimezone()
    deadline = deadline if deadline.tzinfo else deadline.replace(tzinfo=now.tzinfo)
    day = max(now.date(), (deadline - dt.timedelta(days=1)).date())
    for d_off in range(0, 6):
        d = day - dt.timedelta(days=d_off)
        if d < now.date():
            break
        hours = [10, 11, 12] if d.weekday() >= 5 else [18, 19, 20]
        for h in hours:
            st = dt.datetime.combine(d, dt.time(h, 0), tzinfo=now.tzinfo)
            en = st + dt.timedelta(minutes=minutes)
            if st > now + dt.timedelta(hours=1) and en < deadline - dt.timedelta(hours=2):
                try:
                    if not _busy(st, en):
                        return st
                except Exception:
                    return st
    return max(now + dt.timedelta(hours=2), deadline - dt.timedelta(minutes=minutes + 180))


# ---------------------------------------------------------------- scanning
EXTRACT = """Read this email to a job seeker. Today is {today}. Is it an online assessment / coding test, a take-home
assignment, an interview invitation/schedule, an offer, or a rejection - or something else? Return JSON:
{{"kind": "assessment|take_home|interview|offer|rejection|other", "company": "", "role": "", "platform": "e.g. HackerRank",
"link": "test/assignment/meeting URL if present", "deadline": "YYYY-MM-DDTHH:MM (local) for assessments/assignments or ''",
"duration_minutes": 0, "interview_at": "YYYY-MM-DDTHH:MM or ''", "round": "e.g. technical round 1", "topics": ["topics or
skills mentioned"], "rejection_reason": "if stated", "summary": "one line"}}
EMAIL:
{email}"""


def scan(days: int = 3, announce: bool = True) -> list[dict]:
    from skills import google_services as gs
    from skills.career import update_application
    if not gs.connected():
        return []
    svc = gs._svc("gmail", "v1")
    msgs = svc.users().messages().list(userId="me", q=QUERY.format(days=days), maxResults=25).execute().get("messages", [])
    st = _load(ASSESS, {"seen": [], "items": []})
    new = [m["id"] for m in msgs if m["id"] not in st["seen"]]
    found = []
    for mid in new[:12]:
        full = svc.users().messages().get(userId="me", id=mid, format="full").execute()
        h = gs._headers(full)
        body = gs._body(full["payload"])[:5000]
        try:
            info = _llm_json(EXTRACT.format(today=dt.datetime.now().strftime("%Y-%m-%d %H:%M %A"),
                                            email=f"From: {h.get('from')}\nDate: {h.get('date')}\nSubject: {h.get('subject')}\n\n{body}"))
        except Exception as e:
            print(f"  [assessment scan failed for one email: {e}]")
            continue
        st["seen"].append(mid)
        if not isinstance(info, dict) or info.get("kind") in (None, "other"):
            continue
        info.update(email_id=mid, subject=h.get("subject", ""), received=dt.date.today().isoformat(), done=False, events=[])
        company, role = info.get("company") or "Unknown", info.get("role") or None
        status = {"assessment": "test", "take_home": "assignment", "interview": "interview", "offer": "offer",
                  "rejection": "rejected"}[info["kind"]]
        try:
            update_application(company, role, status, deadline=(info.get("deadline") or "")[:10] or None,
                               interview_at=info.get("interview_at") or None,
                               note=(f"rejected: {info['rejection_reason']}" if info.get("rejection_reason") else None))
        except Exception:
            pass
        if info["kind"] in ("assessment", "take_home", "interview"):
            _plan_and_block(info)
        st["items"].append(info)
        found.append(info)
    st["seen"] = st["seen"][-500:]
    _save(ASSESS, st)
    if announce:
        for i in found:
            events.announce(_announcement(i))
    return found


def _plan_and_block(info: dict):
    """Calendar blocks + prep plan for an assessment / assignment / interview."""
    from skills import google_services as gs
    company = info.get("company") or "the company"
    try:
        if info["kind"] == "interview" and info.get("interview_at"):
            t = dt.datetime.fromisoformat(info["interview_at"])
            if not _busy(t, t + dt.timedelta(minutes=45)):          # not already on the calendar
                eid = _add_event(f"Interview: {company} - {info.get('round') or info.get('role') or ''}".strip(" -"), t, 60,
                                 f"{info.get('summary', '')}\n{info.get('link', '')}")
                info["events"].append(eid)
            prep = t - dt.timedelta(days=1)
            ps = _slot_before(t, 60) if prep > dt.datetime.now() else None
            if ps:
                info["events"].append(_add_event(f"Prep: {company} interview", ps, 60, "Mock interview + company research"))
                info["prep_slot"] = ps.isoformat()
        elif info.get("deadline"):
            dl = dt.datetime.fromisoformat(info["deadline"])
            mins = max(60, min(240, int(info.get("duration_minutes") or (180 if info["kind"] == "take_home" else 90))))
            s = _slot_before(dl, mins)
            info["events"].append(_add_event(f"{'Take-home' if info['kind'] == 'take_home' else 'Assessment'}: {company}"
                                             f" ({info.get('platform') or 'online'})", s, mins,
                                             f"Due {dl:%a %d %b %I:%M %p}. {info.get('link', '')}\n{info.get('summary', '')}"))
            info["slot"] = s.isoformat()
    except Exception as e:
        print(f"  [calendar block failed: {e}]")
    try:
        info["prep_file"] = str(_prep_plan(info))
    except Exception as e:
        print(f"  [prep plan failed: {e}]")


def _prep_plan(info: dict) -> Path:
    from skills.research_pro import _llm
    from skills.job_finder import profile
    p = profile()
    when = info.get("deadline") or info.get("interview_at") or ""
    left = ""
    try:
        hrs = (dt.datetime.fromisoformat(when) - dt.datetime.now()).total_seconds() / 3600
        left = f"about {hrs / 24:.1f} days ({hrs:.0f} hours)" if hrs > 0 else "it's due now"
    except ValueError:
        left = "unknown"
    md = _llm(f"TODAY is {dt.datetime.now():%A %d %B %Y, %I:%M %p}; time left until it's due: {left}. Plan for exactly "
              f"that much time.\nWrite a focused prep plan (Markdown) for this {info['kind'].replace('_', ' ')}: {info.get('company')} "
              f"{info.get('role') or ''}, platform {info.get('platform') or 'unknown'}, round {info.get('round') or ''}, "
              f"topics mentioned {info.get('topics')}, time available until {info.get('deadline') or info.get('interview_at')}."
              f" Candidate: {p.get('summary', '')}; skills {', '.join(p.get('skills', [])[:15])}.\nSections: '## What to "
              "expect' (format, typical difficulty, what this company/platform usually asks - say if unsure), '## Plan' "
              "(day-by-day or hour-by-hour until it's due), '## Practice' (8-12 specific problem types or LeetCode-style "
              "problems / concepts to revise), '## On the day' (checklist: environment, time management, edge cases, "
              "proctoring rules), '## Questions to ask them' (for interviews).", max_tokens=2500)
    CAREER.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w\- ]", "", f"{info.get('company')} {info['kind']}")[:50]
    path = CAREER / f"Prep - {safe} {dt.date.today()}.md"
    path.write_text(md, encoding="utf-8")
    return path


def _announcement(i: dict) -> str:
    c = i.get("company") or "a company"
    if i["kind"] == "rejection":
        return f"Sir, {c} replied about the {i.get('role') or 'role'} - unfortunately it's a no. I've updated the tracker."
    if i["kind"] == "offer":
        return f"Sir, congratulations - it looks like {c} sent an offer! Want me to break it down and compare it?"
    when = ""
    if i.get("deadline"):
        when = f", due {dt.datetime.fromisoformat(i['deadline']):%A %d %B at %I:%M %p}"
    if i.get("interview_at"):
        when = f" on {dt.datetime.fromisoformat(i['interview_at']):%A %d %B at %I:%M %p}"
    blocked = ""
    if i.get("slot"):
        blocked = f" I've blocked {dt.datetime.fromisoformat(i['slot']):%A %I:%M %p} on your calendar to do it"
    elif i.get("prep_slot"):
        blocked = f" It's on your calendar, and I've added a prep slot {dt.datetime.fromisoformat(i['prep_slot']):%A %I:%M %p}"
    what = {"assessment": f"a {i.get('platform') or 'online'} assessment", "take_home": "a take-home assignment",
            "interview": f"an interview{(' - ' + i['round']) if i.get('round') else ''}"}[i["kind"]]
    return (f"Sir, {c} sent {what}{when}.{blocked}" + (", and" if blocked else " I've") +
            f" written a prep plan - say 'show my prep plan for {c}'.")


def reminders(once, say):
    """Proactive: deadline reminders 48h / 24h / 3h before (until marked done); scans email every 2 hours."""
    st = _load(ASSESS, {"seen": [], "items": []})
    now = dt.datetime.now()
    for i in st["items"]:
        if i.get("done") or not i.get("deadline") or i["kind"] not in ("assessment", "take_home"):
            continue
        try:
            dl = dt.datetime.fromisoformat(i["deadline"])
        except ValueError:
            continue
        hrs = (dl - now).total_seconds() / 3600
        for mark in (48, 24, 3):
            if mark - 1 < hrs <= mark and once(f"assess:{i['email_id']}:{mark}"):
                say(f"Sir, your {i.get('company')} {'assignment' if i['kind'] == 'take_home' else 'assessment'} is due in "
                    f"{'about ' + str(mark) + ' hours' if mark < 48 else '2 days'}" + (f" - the link is in your email." if mark == 3 else "."))


def periodic(once, say):
    from skills import google_services as gs
    st = _load(DATA / "job_finder_state.json", {})
    if gs.connected() and st.get("guard_scan", "") < (dt.datetime.now() - dt.timedelta(hours=2)).isoformat():
        st["guard_scan"] = dt.datetime.now().isoformat(timespec="minutes")
        _save(DATA / "job_finder_state.json", st)
        threading.Thread(target=scan, daemon=True, name="job-guard").start()
    reminders(once, say)


# ---------------------------------------------------------------- tools: guard
@tool("check_assessments", "Check email now for online assessments, take-home assignments, interview invites, offers "
                           "and rejections: update the tracker, block calendar time, write prep plans.",
      {"days": {"type": "integer", "description": "How far back (default 7)"}})
def check_assessments(days: int = 7):
    from skills import google_services as gs
    if not gs.connected():
        return gs.NOT_SET_UP
    found = scan(days, announce=False)
    if not found:
        return "Nothing new: no assessments, assignments or interview invites in your recent email." + \
               (" Current ones: " + list_assessments() if _load(ASSESS, {}).get("items") else "")
    return " ".join(_announcement(i) for i in found)


@tool("list_assessments", "List upcoming assessments, take-homes and interviews with deadlines and status.")
def list_assessments():
    items = [i for i in _load(ASSESS, {"items": []})["items"] if i["kind"] in ("assessment", "take_home", "interview")]
    if not items:
        return "No assessments or interviews tracked."
    return "\n".join(f"- {i.get('company')}: {i['kind'].replace('_', ' ')}" + (f" ({i['platform']})" if i.get("platform") else "")
                     + (f", due {i['deadline']}" if i.get("deadline") else "") + (f", at {i['interview_at']}" if i.get("interview_at") else "")
                     + (" - DONE" if i.get("done") else "") for i in items[-12:])


@tool("assessment_prep", "Show (or create) the prep plan for an upcoming assessment/assignment/interview at a company.",
      {"company": {"type": "string"}}, ["company"])
def assessment_prep(company: str):
    items = [i for i in _load(ASSESS, {"items": []})["items"] if company.lower() in (i.get("company") or "").lower()]
    i = items[-1] if items else {"kind": "interview", "company": company, "role": "", "platform": "", "topics": [],
                                 "deadline": "", "interview_at": ""}
    path = Path(i["prep_file"]) if i.get("prep_file") and Path(i["prep_file"]).exists() else _prep_plan(i)
    try:
        os.startfile(path)
    except Exception:
        pass
    text = path.read_text(encoding="utf-8")
    return f"Prep plan opened ({path}). Key part: {text.split('## Plan', 1)[-1][:700]}"


@tool("mark_assessment_done", "Mark a company's assessment/assignment as submitted (stops the reminders).",
      {"company": {"type": "string"}}, ["company"])
def mark_assessment_done(company: str):
    st = _load(ASSESS, {"seen": [], "items": []})
    n = 0
    for i in st["items"]:
        if company.lower() in (i.get("company") or "").lower() and not i.get("done"):
            i["done"] = True
            n += 1
    _save(ASSESS, st)
    return f"Marked {n} item(s) at {company} as done. Good luck, sir." if n else "Nothing pending for that company."


# ---------------------------------------------------------------- insights
POSITIVE = {"test", "assignment", "interview", "offer"}


def _company_types(names: list[str]) -> dict:
    cache = _load(CTYPES, {})
    todo = [n for n in names if n and n not in cache]
    if todo:
        try:
            out = _llm_json("Classify each company as one of: big tech, unicorn/late-stage startup, early-stage startup, "
                            "mid-size product company, IT services, other. JSON {\"types\": {\"Company\": \"type\"}}\n"
                            + "\n".join(todo))
            cache.update((out or {}).get("types", {}))
            _save(CTYPES, cache)
        except Exception:
            pass
    return cache


def stats() -> dict:
    from skills.career import _load as cl, JOBS
    from skills.job_finder import _load as jl, LEADS
    jobs = cl(JOBS, [])
    leads = list(jl(LEADS, {}).values())
    packs = _load(DATA / "application_packs.json", {})
    outreach = _load(DATA / "outreach.json", [])
    applied = [j for j in jobs if j.get("status") != "other"]
    pos = [j for j in applied if j.get("status") in POSITIVE]
    resp = [j for j in applied if j.get("status") != "applied"]
    types = _company_types(sorted({j["company"] for j in applied}))

    def rate(group):
        g = list(group)
        return {"applied": len(g), "responses": sum(j.get("status") != "applied" for j in g),
                "positive": sum(j.get("status") in POSITIVE for j in g)}
    by_type, by_version, by_source = {}, {}, {}
    for j in applied:
        by_type.setdefault(types.get(j["company"], "unknown"), []).append(j)
        by_version.setdefault(j.get("resume_version", "base resume"), []).append(j)
        by_source.setdefault(j.get("source", "own search"), []).append(j)
    waits = []
    for j in resp:
        try:
            a = dt.date.fromisoformat((j.get("applied_on") or "")[:10])
            b = dt.date.fromisoformat((j.get("last_update") or "")[:10])
            if b >= a:
                waits.append((b - a).days)
        except ValueError:
            pass
    stale = [j for j in applied if j.get("status") == "applied" and j.get("last_update")
             and j["last_update"] < (dt.date.today() - dt.timedelta(days=21)).isoformat()]
    return {
        "funnel": {"leads_found": len(leads), "packs_prepared": len(packs), "applied": len(applied),
                   "responses": len(resp), "assessments_or_interviews": len([j for j in applied if j.get("status") in
                                                                             ("test", "assignment", "interview")]),
                   "offers": sum(j.get("status") == "offer" for j in applied),
                   "rejections": sum(j.get("status") == "rejected" for j in applied)},
        "response_rate": round(len(resp) / len(applied) * 100) if applied else 0,
        "positive_rate": round(len(pos) / len(applied) * 100) if applied else 0,
        "by_company_type": {k: rate(v) for k, v in by_type.items()},
        "by_resume_version": {k: rate(v) for k, v in by_version.items()},
        "by_source": {k: rate(v) for k, v in by_source.items()},
        "median_days_to_response": sorted(waits)[len(waits) // 2] if waits else None,
        "no_reply_3_weeks": [f"{j['company']} - {j['role']}" for j in stale][:10],
        "rejection_notes": [j.get("notes", "") for j in applied if j.get("status") == "rejected" and j.get("notes")][:10],
        "outreach": {"drafted": len(outreach), "sent": sum(o.get("status") != "drafted" for o in outreach),
                     "replied": sum(o.get("status") in ("replied", "referred") for o in outreach),
                     "referred": sum(o.get("status") == "referred" for o in outreach)},
    }


@tool("job_hunt_insights",
      "Analyse the job hunt: funnel (found -> applied -> responses -> interviews -> offers), response rates by company "
      "type / source / resume version (base vs tailored), time to response, applications with no reply, rejection "
      "patterns - and what to change. Use for 'how's my job hunt going', 'what's working'.")
def job_hunt_insights():
    s = stats()
    if not s["funnel"]["applied"]:
        return "No applications tracked yet - scan_job_emails or apply to some leads first."
    from skills.research_pro import _llm
    advice = _llm("You are a sharp career coach. From these job-hunt statistics, give: 3-4 spoken sentences of honest "
                  "insight (what's working, what isn't, with the numbers), then 3 specific actions for this week. Small "
                  f"sample sizes: say so rather than over-claiming.\n{json.dumps(s)}", max_tokens=700)
    f = s["funnel"]
    return (f"Funnel: {f['leads_found']} leads found, {f['packs_prepared']} packs, {f['applied']} applied, "
            f"{f['responses']} responses ({s['response_rate']}%), {f['assessments_or_interviews']} assessments/interviews, "
            f"{f['offers']} offers. Outreach: {s['outreach']['sent']} sent, {s['outreach']['replied']} replied.\n{advice}")


@tool("open_job_dashboard", "Open the visual job-hunt dashboard: application pipeline (leads -> applied -> assessment -> "
                            "interview -> offer), stats and upcoming deadlines.")
def open_job_dashboard():
    from core import ui
    if ui.window is None:
        return "The job dashboard needs the dashboard window (start JARVIS normally)."
    import webview
    from skills.career import _load as cl, JOBS
    from skills.job_finder import _numbered

    class Api:
        def open(self, url):
            if url:
                os.startfile(url)
    data = {"stats": stats(), "jobs": cl(JOBS, []), "leads": [{k: j.get(k) for k in ("company", "title", "fit", "url", "why")}
                                                              for j in _numbered(60, "new")[:12]],
            "assessments": [i for i in _load(ASSESS, {"items": []})["items"] if not i.get("done")][-8:]}
    w = webview.create_window("J.A.R.V.I.S. Job Hunt", str(config.ROOT / "ui" / "career.html"), js_api=Api(),
                              width=1380, height=860, background_color="#03080d")

    def feed():
        import time
        time.sleep(1.5)
        try:
            w.evaluate_js(f"window.board && board.load({json.dumps(data, default=str, ensure_ascii=False)})")
        except Exception as e:
            print(f"  [job dashboard feed failed: {e}]")
    threading.Thread(target=feed, daemon=True).start()
    f = data["stats"]["funnel"]
    return f"Job dashboard open: {f['applied']} applications, {f['responses']} responses, {len(data['leads'])} open leads."
