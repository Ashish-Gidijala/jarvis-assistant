"""Career: mock interview coach, job-application tracker (from Gmail), resume & cover-letter tailoring."""
import datetime as dt
import json
import re
from pathlib import Path

import config
from core.tools import tool

DATA = config.ROOT / "data"
CAREER_DIR = Path.home() / "Documents" / "JARVIS Career"
INTERVIEW = DATA / "interview.json"
JOBS = DATA / "jobs.json"
STATE = DATA / "career_state.json"


def _load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _save(p: Path, obj):
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")


def _gem(prompt, json_mode=False):
    from skills.content import _gem as g
    return g(prompt, json_mode=json_mode)


# ================================================================ mock interview
def interview_active() -> bool:
    return bool(_load(INTERVIEW, {}).get("active"))


@tool("start_interview", "Start a spoken mock interview: JARVIS asks real questions one at a time, the user answers "
                         "aloud, and each answer is scored with feedback.",
      {"role": {"type": "string", "description": "e.g. 'AI Engineer', 'Data Scientist intern'"},
       "company": {"type": "string"},
       "kind": {"type": "string", "enum": ["technical", "behavioral", "mixed", "hr"]},
       "questions": {"type": "integer", "description": "How many questions (default 5)"},
       "job_description": {"type": "string", "description": "Optional pasted job description"}},
      ["role"])
def start_interview(role: str, company: str | None = None, kind: str = "mixed", questions: int = 5,
                    job_description: str | None = None):
    n = max(2, min(12, questions))
    plan = _gem(f"You are a senior interviewer{' at ' + company if company else ''} hiring for: {role}. "
                f"Write {n} {kind} interview questions a real interviewer would ask a strong early-career candidate, "
                "from warm-up to harder. Mix concepts, practical problem-solving and experience questions. "
                + (f"Job description:\n{job_description[:4000]}\n" if job_description else "")
                + 'JSON: {"questions": [{"q": "question as spoken aloud", "type": "technical|behavioral|hr", '
                  '"good_answer": "what an excellent answer covers"}]}', json_mode=True)
    _save(INTERVIEW, {"active": True, "role": role, "company": company, "kind": kind, "questions": plan["questions"],
                      "i": 0, "results": [], "started": dt.datetime.now().isoformat(timespec="minutes")})
    q = plan["questions"][0]["q"]
    return (f"Interview ready: {len(plan['questions'])} questions for {role}{' at ' + company if company else ''}. "
            "Welcome the candidate briefly in character as the interviewer, say they can take their time and answer "
            f"in full, then ask question 1 exactly: \"{q}\". Pass their next reply verbatim to interview_answer.")


@tool("interview_answer", "Submit the user's spoken answer to the current mock-interview question (verbatim). Returns "
                          "the score/feedback and the next question.",
      {"answer": {"type": "string"}}, ["answer"])
def interview_answer(answer: str):
    s = _load(INTERVIEW, {})
    if not s.get("active"):
        return "There's no interview in progress."
    q = s["questions"][s["i"]]
    ev = _gem(f"Interview question ({q['type']}): {q['q']}\nWhat an excellent answer covers: {q['good_answer']}\n"
              f"Candidate's spoken answer (transcribed, may have speech-recognition errors): {answer}\n"
              'Grade honestly like a real interviewer. JSON: {"score": 1-10, "strength": "one sentence", '
              '"improve": "the single most useful improvement, one or two sentences", '
              '"key_missing": ["points they missed"]}', json_mode=True)
    s["results"].append({"q": q["q"], "answer": answer, **ev})
    s["i"] += 1
    if s["i"] >= len(s["questions"]):
        _save(INTERVIEW, s)
        return (f"Answer scored {ev['score']}/10. Strength: {ev['strength']} Improve: {ev['improve']}\n"
                "That was the last question - call end_interview for the final report.")
    _save(INTERVIEW, s)
    nxt = s["questions"][s["i"]]["q"]
    return (f"Score {ev['score']}/10. Strength: {ev['strength']} Improve: {ev['improve']}\n"
            f"Give that feedback in two short spoken sentences, then ask question {s['i'] + 1} exactly: \"{nxt}\"")


@tool("end_interview", "Finish the mock interview: overall score, per-question breakdown, top improvements, saved as a "
                       "report in Documents\\JARVIS Career.")
def end_interview():
    s = _load(INTERVIEW, {})
    if not s.get("results"):
        INTERVIEW.unlink(missing_ok=True)
        return "Interview cancelled - no answers were given."
    avg = sum(r["score"] for r in s["results"]) / len(s["results"])
    summary = _gem("Write a concise interview debrief in Markdown for this mock interview. Sections: '## Verdict' "
                   "(2 sentences, would they advance?), '## Top 3 things to work on', '## Question by question'. "
                   f"Role: {s['role']} at {s.get('company') or 'a company'}.\nResults:\n"
                   + json.dumps(s["results"], ensure_ascii=False)[:20000])
    CAREER_DIR.mkdir(parents=True, exist_ok=True)
    role = re.sub(r"[^\w ]", "", s["role"])[:40]
    path = CAREER_DIR / f"Interview {dt.datetime.now():%Y-%m-%d %H%M} {role}.md"
    path.write_text(f"# Mock interview - {s['role']}\n\nAverage score: {avg:.1f}/10\n\n{summary}", encoding="utf-8")
    INTERVIEW.unlink(missing_ok=True)
    verdict = summary.split("## Verdict", 1)[-1].split("##", 1)[0].strip()[:500]
    return f"Average {avg:.1f}/10 over {len(s['results'])} questions. {verdict}\nFull debrief saved to {path}"


# ================================================================ job tracker
JOB_QUERY = ('newer_than:{days}d -category:promotions -category:social (subject:(application OR applied OR '
             '"thank you for applying" OR interview OR assessment OR assignment OR "coding test" OR "online test" OR '
             'offer OR shortlisted OR "next steps" OR "next round" OR unfortunately OR regret OR internship OR '
             'candidature OR "your candidacy") OR from:(greenhouse OR lever OR workday OR myworkday OR smartrecruiters '
             'OR naukri OR unstop OR internshala OR hackerrank OR hackerearth OR wellfound OR ashbyhq))')


@tool("scan_job_emails", "Scan Gmail for job/internship applications, assignments, interview invites, offers and "
                         "rejections, and update the application tracker.",
      {"days": {"type": "integer", "description": "How far back (default 60)"}})
def scan_job_emails(days: int = 60):
    from skills import google_services as gs
    from skills.gmail_tools import _ids, _meta
    if not gs.connected():
        return gs.NOT_SET_UP
    ids = _ids(JOB_QUERY.format(days=days), 80)
    if not ids:
        return "No job-related emails found."
    meta = _meta(ids, ("From", "Subject", "Date"))
    lines = [f"{gs._headers(m).get('date', '')[:16]} | {gs._headers(m).get('from', '')[:50]} | "
             f"{gs._headers(m).get('subject', '')[:100]} | {m.get('snippet', '')[:220]}" for m in meta.values()]
    found = _gem(f"Today is {dt.date.today()}. From these emails, build the user's job/internship application list. "
                 "Ignore job-alert newsletters and generic marketing. One entry per company+role with its LATEST status. "
                 'JSON: {"applications": [{"company": "...", "role": "...", "status": "applied|assignment|test|'
                 'interview|offer|rejected|other", "last_update": "YYYY-MM-DD", "deadline": "YYYY-MM-DD or null", '
                 '"interview_at": "YYYY-MM-DD HH:MM or null", "next_step": "short"}]}\n\n' + "\n".join(lines),
                 json_mode=True)["applications"]
    jobs = {f"{j['company'].lower()}|{j['role'].lower()}": j for j in _load(JOBS, [])}
    for a in found:
        key = f"{a['company'].lower()}|{a['role'].lower()}"
        old = jobs.get(key, {})
        jobs[key] = {**old, **a, "notes": old.get("notes", "")}
    _save(JOBS, list(jobs.values()))
    return f"Tracker updated from {len(ids)} emails.\n" + list_applications()


@tool("list_applications", "Show the job/internship application tracker (optionally filtered by status).",
      {"status": {"type": "string"}})
def list_applications(status: str | None = None):
    jobs = _load(JOBS, [])
    if status:
        jobs = [j for j in jobs if j.get("status") == status.lower()]
    if not jobs:
        return "No applications tracked yet. I can scan your Gmail for them."
    order = {"offer": 0, "interview": 1, "assignment": 2, "test": 3, "applied": 4, "other": 5, "rejected": 6}
    jobs.sort(key=lambda j: (order.get(j.get("status"), 5), j.get("deadline") or "9999"))
    return "\n".join(f"- {j['company']} - {j['role']}: {j.get('status', '?').upper()}"
                     + (f", deadline {j['deadline']}" if j.get("deadline") else "")
                     + (f", interview {j['interview_at']}" if j.get("interview_at") else "")
                     + (f" ({j['next_step']})" if j.get("next_step") else "")
                     + (f" [note: {j['notes']}]" if j.get("notes") else "") for j in jobs)


@tool("update_application", "Add or update a job application manually (status, deadline, interview time, note).",
      {"company": {"type": "string"}, "role": {"type": "string"},
       "status": {"type": "string", "enum": ["applied", "assignment", "test", "interview", "offer", "rejected", "other"]},
       "deadline": {"type": "string"}, "interview_at": {"type": "string"}, "note": {"type": "string"}},
      ["company"])
def update_application(company: str, role: str | None = None, status: str | None = None, deadline: str | None = None,
                       interview_at: str | None = None, note: str | None = None):
    jobs = _load(JOBS, [])
    j = next((x for x in jobs if company.lower() in x["company"].lower()
              and (not role or role.lower() in x["role"].lower())), None)
    if not j:
        j = {"company": company, "role": role or "unknown role", "status": status or "applied",
             "last_update": dt.date.today().isoformat(), "notes": ""}
        jobs.append(j)
    for k, v in {"status": status, "deadline": deadline, "interview_at": interview_at}.items():
        if v:
            j[k] = v
    if note:
        j["notes"] = (j.get("notes", "") + " " + note).strip()
    j["last_update"] = dt.date.today().isoformat()
    _save(JOBS, jobs)
    return f"Updated {j['company']} - {j['role']}: {j['status']}."


def jobs_due_soon() -> list[str]:
    """For the proactive loop: deadlines in the next 2 days and interviews in the next 24 hours."""
    out, now = [], dt.datetime.now()
    for j in _load(JOBS, []):
        if j.get("status") in ("rejected", "offer"):
            continue
        if j.get("deadline"):
            try:
                d = dt.date.fromisoformat(j["deadline"][:10])
                if 0 <= (d - now.date()).days <= 2:
                    out.append(f"job:{j['company']}:{d}|Sir, your {j['company']} {j['status']} is due "
                               f"{'today' if d == now.date() else d.strftime('%A')}.")
            except ValueError:
                pass
        if j.get("interview_at"):
            try:
                t = dt.datetime.fromisoformat(j["interview_at"])
                if dt.timedelta(0) <= t - now <= dt.timedelta(hours=24):
                    out.append(f"interview:{j['company']}:{t}|Sir, your {j['company']} interview is at "
                               f"{t:%I:%M %p on %A}. Want a quick mock interview to warm up?")
            except ValueError:
                pass
    return out


# ================================================================ resume tailoring
def _resume_text() -> tuple[str, str] | None:
    path = _load(STATE, {}).get("resume")
    if not path or not Path(path).exists():
        return None
    p = Path(path)
    if p.suffix.lower() == ".pdf":
        from pypdf import PdfReader
        return p.name, "\n".join(pg.extract_text() or "" for pg in PdfReader(str(p)).pages)
    from skills.documents import _text
    return p.name, _text(p)


@tool("set_resume", "Tell JARVIS which file is the user's resume/CV (path or part of the file name).",
      {"file": {"type": "string"}}, ["file"])
def set_resume(file: str):
    from skills.documents import _locate
    p = _locate(file)
    if not p:
        return f"Couldn't find a file matching '{file}'."
    s = _load(STATE, {})
    s["resume"] = str(p)
    _save(STATE, s)
    return f"Resume set: {p}"


@tool("tailor_resume", "Compare the user's resume with a job posting (the page open in Chrome, a URL, or pasted text): "
                       "match score, gaps, rewritten bullet points and a tailored cover letter, saved to "
                       "Documents\\JARVIS Career.",
      {"job_url": {"type": "string"}, "job_text": {"type": "string"}})
def tailor_resume(job_url: str | None = None, job_text: str | None = None):
    res = _resume_text()
    if not res:
        return "I don't know where your resume is yet. Ask the user for it, then call set_resume."
    name, resume = res
    if not job_text:
        from skills.content import _current_tab_url
        from skills.web import _page_text
        url = job_url or _current_tab_url()
        if not url:
            return "Open the job posting in Chrome (or give me the link) and ask again."
        job_text = _page_text(url, 15000)
        if len(job_text) < 200:
            try:
                from skills.browser import B
                job_text = B.call(lambda b: b.page.evaluate("() => document.body.innerText"), timeout=20)[:15000]
            except Exception:
                pass
    if len(job_text or "") < 150:
        return "I couldn't read the job posting."
    out = _gem("You are an expert tech recruiter and resume writer. Compare the RESUME with the JOB POSTING.\n"
               "Write Markdown: '## Match' (score out of 100 + one-line verdict), '## Strong matches', "
               "'## Gaps & missing keywords' (be specific; don't invent experience), '## Rewritten bullet points' "
               "(5-8 improved bullets using only facts from the resume, reworded with the job's language and "
               "quantified where the resume supports it), '## Tailored summary' (3 lines), '## Cover letter' "
               "(under 250 words, specific, no clichés, signed " + config.USER_NAME + ").\n\n"
               f"RESUME ({name}):\n{resume[:12000]}\n\nJOB POSTING:\n{job_text[:12000]}")
    company = re.search(r"(?i)\bat\s+([A-Z][\w&.\- ]{1,30})", job_text[:600])
    CAREER_DIR.mkdir(parents=True, exist_ok=True)
    path = CAREER_DIR / f"Tailored {dt.datetime.now():%Y-%m-%d %H%M}{' ' + company.group(1).strip() if company else ''}.md"
    path.write_text(out, encoding="utf-8")
    match = out.split("## Match", 1)[-1].split("##", 1)[0].strip()[:200]
    gaps = out.split("## Gaps", 1)[-1].split("##", 1)[0].strip()[:500] if "## Gaps" in out else ""
    return f"Match: {match}\nGaps: {gaps}\nFull analysis, new bullets and cover letter saved to {path}"
