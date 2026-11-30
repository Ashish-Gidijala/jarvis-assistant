"""Applying: one-command application packs, assisted applying, referral outreach, LinkedIn makeover.

Application pack (per job): an ATS-friendly tailored resume (PDF + Word, single column, real text - using ONLY facts
from his resume, re-ordered and re-worded for the job), cover letter, a 300-character recruiter note, and answers to
common application questions. Then the web agent can fill the application form, upload the resume, and STOP before
submitting (he approves). Referrals: finds alumni / team members / recruiters at the company from public search
results and drafts personal messages - he sends them himself (nothing is sent automatically); replies are tracked.
"""
import datetime as dt
import json
import os
import re
from pathlib import Path

import config
from core import events
from core.tools import tool

CAREER = Path.home() / "Documents" / "JARVIS Career"
APPS = CAREER / "Applications"
OUTREACH = config.ROOT / "data" / "outreach.json"
PACKS = config.ROOT / "data" / "application_packs.json"


def _load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _save(p, obj):
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(obj, indent=1, ensure_ascii=False), encoding="utf-8")


def _llm_json(prompt: str, big: bool = True):
    from skills.research_pro import _llm
    return _llm(prompt, json_mode=True, big=big, max_tokens=6000)


def _job_from(ref: str | None, url: str | None, text: str | None) -> dict:
    """A job from a lead number/company, a URL, pasted text, or the page open in Chrome."""
    from skills.job_finder import get_lead
    if ref and not url and not text:
        j = get_lead(ref)
        if j:
            return dict(j)
    if not text:
        from skills.web import _page_text
        if not url:
            from skills.content import _current_tab_url
            url = _current_tab_url()
        if not url:
            raise ValueError("Which job? Give a lead number, a link, or open the posting in Chrome.")
        text = _page_text(url, 12000)
        if len(text) < 300:
            try:
                from skills.browser import B
                text = B.call(lambda b: b.page.evaluate("() => document.body.innerText"), timeout=20)[:12000]
            except Exception:
                pass
    if len(text or "") < 150:
        raise ValueError("I couldn't read that job posting.")
    meta = _llm_json(f"From this job posting give JSON {{\"company\": \"\", \"title\": \"\", \"location\": \"\"}}:\n{text[:3000]}", big=False)
    return {"company": meta.get("company") or "Company", "title": meta.get("title") or "Role",
            "location": meta.get("location", ""), "url": url or "", "desc": text[:9000], "id": None}


# ---------------------------------------------------------------- tailored resume -> PDF / DOCX
RESUME_PROMPT = """You are an elite tech resume writer. Tailor this candidate's resume to the JOB, ATS-optimised.
STRICT: use ONLY facts present in the original resume (no invented employers, titles, dates, metrics or skills). You
may reorder, re-word with the job's vocabulary, tighten, and emphasise relevant items; quantify only with numbers that
are in the resume. Keep it to one page worth: max 4 bullets per role/project, each 1-2 lines, starting with strong verbs.
Return JSON:
{{"name": "", "contact": {{"email": "", "phone": "", "location": "", "linkedin": "", "github": "", "portfolio": ""}},
 "headline": "target title | 2-3 key strengths", "summary": "2-3 lines tailored to this job",
 "skills": [{{"category": "e.g. Languages", "items": [""]}}],
 "experience": [{{"role": "", "company": "", "location": "", "dates": "", "bullets": [""]}}],
 "projects": [{{"name": "", "tech": "", "link": "", "bullets": [""]}}],
 "education": [{{"degree": "", "school": "", "dates": "", "details": ""}}],
 "achievements": [""], "certifications": [""],
 "keywords_used": ["job keywords naturally included"], "keywords_missing": ["important job keywords he truly lacks"],
 "match_score": 0-100}}
ORIGINAL RESUME:
{resume}

JOB: {title} at {company}
{desc}"""


def _fonts(pdf):
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for reg, bold, ital in (("calibri.ttf", "calibrib.ttf", "calibrii.ttf"), ("arial.ttf", "arialbd.ttf", "ariali.ttf"),
                            ("segoeui.ttf", "segoeuib.ttf", "segoeuii.ttf")):
        if (fonts / reg).exists() and (fonts / bold).exists():
            pdf.add_font("R", "", str(fonts / reg))
            pdf.add_font("R", "B", str(fonts / bold))
            pdf.add_font("R", "I", str(fonts / (ital if (fonts / ital).exists() else reg)))
            return "R"
    return "Helvetica"


def render_pdf(r: dict, path: Path):
    """Single-column, text-based, ATS-safe PDF that auto-shrinks to fit one page (two at most)."""
    from fpdf import FPDF
    for size in (10.5, 10, 9.5, 9, 8.6):
        pdf = FPDF(format="A4", unit="mm")
        pdf.set_margins(14, 12, 14)
        pdf.set_auto_page_break(True, 12)
        f = _fonts(pdf)
        pdf.add_page()
        W = pdf.w - 28
        pdf.set_font(f, "B", size + 9)
        pdf.cell(W, 9, r.get("name", ""), new_x="LMARGIN", new_y="NEXT", align="C")
        c = r.get("contact", {})
        line = "  |  ".join(x for x in [c.get("location"), c.get("phone"), c.get("email"), c.get("linkedin"),
                                         c.get("github"), c.get("portfolio")] if x)
        pdf.set_font(f, "", size - 1)
        pdf.multi_cell(W, 4.6, line, align="C", new_x="LMARGIN", new_y="NEXT")
        if r.get("headline"):
            pdf.set_font(f, "B", size)
            pdf.multi_cell(W, 5, r["headline"], align="C", new_x="LMARGIN", new_y="NEXT")

        def section(title):
            pdf.ln(1.6)
            pdf.set_font(f, "B", size + 1)
            pdf.cell(W, 5.5, title.upper(), new_x="LMARGIN", new_y="NEXT")
            y = pdf.get_y()
            pdf.set_draw_color(60, 60, 60)
            pdf.line(14, y, 14 + W, y)
            pdf.ln(1.2)

        def bullets(items):
            pdf.set_font(f, "", size)
            for b in items:
                x = pdf.get_x()
                pdf.cell(4, 4.8, "-")
                pdf.multi_cell(W - 4, 4.8, b, align="L", new_x="LMARGIN", new_y="NEXT")
                pdf.set_x(x)

        def head(left, right):
            pdf.set_font(f, "B", size)
            rw = pdf.get_string_width(right) + 2 if right else 0
            pdf.cell(W - rw, 5, left)
            pdf.set_font(f, "I", size - 0.5)
            pdf.cell(rw, 5, right, align="R", new_x="LMARGIN", new_y="NEXT")

        if r.get("summary"):
            section("Summary")
            pdf.set_font(f, "", size)
            pdf.multi_cell(W, 4.8, r["summary"], align="L", new_x="LMARGIN", new_y="NEXT")
        if r.get("skills"):
            section("Skills")
            for s in r["skills"]:
                pdf.set_font(f, "B", size)
                lw = pdf.get_string_width(s.get("category", "") + ": ") + 1
                pdf.cell(lw, 4.8, s.get("category", "") + ":")
                pdf.set_font(f, "", size)
                pdf.multi_cell(W - lw, 4.8, ", ".join(s.get("items", [])), align="L", new_x="LMARGIN", new_y="NEXT")
        if r.get("experience"):
            section("Experience")
            for e in r["experience"]:
                head(f"{e.get('role', '')} - {e.get('company', '')}" + (f", {e['location']}" if e.get("location") else ""),
                     e.get("dates", ""))
                bullets(e.get("bullets", []))
        if r.get("projects"):
            section("Projects")
            for p in r["projects"]:
                head(p.get("name", "") + (f"  ({p['tech']})" if p.get("tech") else ""), p.get("link", "")[:45])
                bullets(p.get("bullets", []))
        if r.get("education"):
            section("Education")
            for e in r["education"]:
                head(f"{e.get('degree', '')} - {e.get('school', '')}", e.get("dates", ""))
                if e.get("details"):
                    pdf.set_font(f, "", size)
                    pdf.multi_cell(W, 4.8, e["details"], align="L", new_x="LMARGIN", new_y="NEXT")
        extra = [x for x in (r.get("achievements") or []) + (r.get("certifications") or []) if x]
        if extra:
            section("Achievements & Certifications")
            bullets(extra)
        if pdf.pages_count <= 1 or size <= 8.6:
            break
    pdf.set_title(f"{r.get('name', '')} - Resume")
    pdf.set_author(r.get("name", ""))
    pdf.output(str(path))
    return pdf.pages_count


def render_docx(r: dict, path: Path):
    import docx
    from docx.shared import Pt
    d = docx.Document()
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(10.5)
    h = d.add_paragraph()
    run = h.add_run(r.get("name", ""))
    run.bold, run.font.size = True, Pt(20)
    c = r.get("contact", {})
    d.add_paragraph(" | ".join(x for x in [c.get("location"), c.get("phone"), c.get("email"), c.get("linkedin"),
                                            c.get("github"), c.get("portfolio")] if x))
    if r.get("headline"):
        d.add_paragraph().add_run(r["headline"]).bold = True
    if r.get("summary"):
        d.add_heading("Summary", 2)
        d.add_paragraph(r["summary"])
    if r.get("skills"):
        d.add_heading("Skills", 2)
        for s in r["skills"]:
            p = d.add_paragraph()
            p.add_run(s.get("category", "") + ": ").bold = True
            p.add_run(", ".join(s.get("items", [])))
    for title, key in (("Experience", "experience"), ("Projects", "projects")):
        if r.get(key):
            d.add_heading(title, 2)
            for e in r[key]:
                p = d.add_paragraph()
                p.add_run((f"{e.get('role', '')} - {e.get('company', '')}" if key == "experience" else
                           e.get("name", "") + (f" ({e['tech']})" if e.get("tech") else ""))).bold = True
                p.add_run(f"    {e.get('dates', '') or e.get('link', '')}").italic = True
                for b in e.get("bullets", []):
                    d.add_paragraph(b, style="List Bullet")
    if r.get("education"):
        d.add_heading("Education", 2)
        for e in r["education"]:
            p = d.add_paragraph()
            p.add_run(f"{e.get('degree', '')} - {e.get('school', '')}").bold = True
            p.add_run(f"    {e.get('dates', '')}").italic = True
            if e.get("details"):
                d.add_paragraph(e["details"])
    extra = [x for x in (r.get("achievements") or []) + (r.get("certifications") or []) if x]
    if extra:
        d.add_heading("Achievements & Certifications", 2)
        for x in extra:
            d.add_paragraph(x, style="List Bullet")
    d.save(path)


EXTRAS_PROMPT = """Write application materials for {name} applying to {title} at {company}. Use ONLY facts from the
resume; be specific to this company/job, warm and confident, no clichés ("I am writing to express"), Indian-English ok.
Return JSON: {{"cover_letter": "under 230 words, 3 short paragraphs, signed {name}",
"recruiter_note": "LinkedIn connection note to the recruiter/hiring manager, max 280 characters",
"answers": [{{"q": "...", "a": "..."}}] }}
Answers for: Why do you want to work at {company}? / Why are you a good fit for this role? / Tell us about yourself (80
words) / Describe a project you're proud of / What's your expected CTC? / What's your notice period / availability? /
Are you willing to relocate? -- For CTC, notice period and relocation, if the resume/preferences don't say, write a
sensible placeholder and start it with [CHECK].
Preferences: {prefs}
RESUME:
{resume}

JOB POSTING:
{desc}"""


def build_pack(job: dict) -> dict:
    from skills.job_finder import resume_text, profile
    resume = resume_text()
    if not resume:
        raise ValueError("I need his resume first (set_resume).")
    p = profile()
    events.progress(f"Tailoring your resume for {job['company']}.")
    r = _llm_json(RESUME_PROMPT.format(resume=resume[:12000], title=job["title"], company=job["company"],
                                       desc=job["desc"][:7000]))
    events.progress("Writing the cover letter and answers.")
    x = _llm_json(EXTRAS_PROMPT.format(name=r.get("name") or config.USER_NAME, title=job["title"], company=job["company"],
                                       prefs=json.dumps({k: p.get(k) for k in ("locations", "min_ctc_lpa", "graduation_year")}),
                                       resume=resume[:9000], desc=job["desc"][:6000]))
    safe = re.sub(r"[^\w\- ]", "", f"{job['company']} - {job['title']}")[:70].strip()
    folder = APPS / safe
    folder.mkdir(parents=True, exist_ok=True)
    first = (r.get("name") or config.USER_NAME).split()[0]
    pdf = folder / f"{first}_Resume_{re.sub(r'[^A-Za-z0-9]', '', job['company'])[:20]}.pdf"
    pages = render_pdf(r, pdf)
    render_docx(r, pdf.with_suffix(".docx"))
    cl = x.get("cover_letter", "")
    (folder / "Cover letter.txt").write_text(cl, encoding="utf-8")
    (folder / "Recruiter note.txt").write_text(x.get("recruiter_note", ""), encoding="utf-8")
    qa = "\n\n".join(f"Q: {a['q']}\nA: {a['a']}" for a in x.get("answers", []))
    (folder / "Application answers.txt").write_text(qa, encoding="utf-8")
    (folder / "Job posting.txt").write_text(f"{job['title']} at {job['company']}\n{job.get('url', '')}\n\n{job['desc']}",
                                            encoding="utf-8")
    pack = {"company": job["company"], "title": job["title"], "url": job.get("url", ""), "lead": job.get("id"),
            "folder": str(folder), "resume_pdf": str(pdf), "pages": pages, "match": r.get("match_score"),
            "missing": r.get("keywords_missing", []), "cover_letter": cl, "answers": x.get("answers", []),
            "recruiter_note": x.get("recruiter_note", ""), "contact": r.get("contact", {}), "name": r.get("name", ""),
            "version": "tailored-v1", "created": dt.datetime.now().isoformat(timespec="minutes")}
    packs = _load(PACKS, {})
    packs[safe] = pack
    _save(PACKS, packs)
    if job.get("id"):
        from skills.job_finder import set_lead_status
        set_lead_status(job["id"], "prepared")
    return pack


def _find_pack(ref: str) -> dict | None:
    packs = _load(PACKS, {})
    ref_l = (ref or "").lower()
    hit = [p for k, p in packs.items() if ref_l and ref_l in k.lower()]
    if hit:
        return sorted(hit, key=lambda p: p["created"])[-1]
    from skills.job_finder import get_lead
    j = get_lead(ref) if ref else None
    if j:
        return next((p for p in packs.values() if p.get("lead") == j["id"]), None)
    return sorted(packs.values(), key=lambda p: p["created"])[-1] if packs and not ref else None


@tool("prepare_application",
      "Build a complete application pack for a job: ATS-friendly tailored resume (PDF + Word, only real facts), cover "
      "letter, recruiter note, and answers to common application questions - saved in Documents\\JARVIS Career\\"
      "Applications and opened. The job can be a lead number/company from job_leads, a link, pasted text, or the "
      "posting open in Chrome.",
      {"job": {"type": "string", "description": "Lead number or company name"}, "url": {"type": "string"},
       "job_text": {"type": "string"}})
def prepare_application(job: str | None = None, url: str | None = None, job_text: str | None = None):
    try:
        j = _job_from(job, url, job_text)
        p = build_pack(j)
    except ValueError as e:
        return str(e)
    try:
        os.startfile(p["folder"])
    except Exception:
        pass
    return (f"Application pack ready for {p['company']} - {p['title']} ({p['pages']}-page resume, match ~{p['match']}%). "
            f"Folder opened: {p['folder']}." + (f" Honest gaps for this role: {', '.join(p['missing'][:4])}." if p["missing"] else "")
            + " Answers marked [CHECK] need his input (CTC, notice period). He can say 'apply to it' and I'll fill the "
            "form and stop before submitting.")


@tool("apply_to_job",
      "Apply to a job: prepares the application pack if needed, then fills the online application form in JARVIS's "
      "Chrome (uploading the tailored resume, cover letter, answers) and STOPS before the final submit for his OK.",
      {"job": {"type": "string", "description": "Lead number, company, or 'last'"}, "url": {"type": "string"}})
def apply_to_job(job: str | None = None, url: str | None = None):
    pack = _find_pack(job or "") if not url else None
    if not pack:
        try:
            pack = build_pack(_job_from(job, url, None))
        except ValueError as e:
            return str(e)
    if not pack.get("url"):
        return "I have the pack but no application link - open the posting in Chrome and ask again."
    from skills import web_agent
    answers = "\n".join(f"- {a['q']} -> {a['a']}" for a in pack["answers"] if not a["a"].startswith("[CHECK]"))
    checks = [a["q"] for a in pack["answers"] if a["a"].startswith("[CHECK]")]
    c = pack.get("contact", {})
    goal = (f"Apply for '{pack['title']}' at {pack['company']} using the application form at {pack['url']} (click "
            f"'Apply' if needed). Applicant details: name {pack.get('name') or config.USER_NAME}, email {c.get('email', '')}, "
            f"phone {c.get('phone', '')}, location {c.get('location', '')}, LinkedIn {c.get('linkedin', '')}, GitHub "
            f"{c.get('github', '')}. Upload this resume file where it asks for a resume/CV: {pack['resume_pdf']}. "
            f"Cover letter (paste if there's a field): {pack['cover_letter'][:1500]}\nPrepared answers:\n{answers}\n"
            + (f"If the form asks about {', '.join(checks)}, ask him. " if checks else "") +
            "Fill everything, then submit only after his approval. If the site needs an account or login, ask him.")
    out = web_agent._run(goal, pack["url"])
    s = web_agent._session
    if s.get("finished") and any(re.search(r"submit|apply|send", a, re.I) for a in s.get("approved", [])):
        _record_applied(pack)
        out += " (Marked as applied in the tracker.)"
    return out


def _record_applied(pack: dict):
    from skills.career import update_application, _load as cl, _save as cs, JOBS
    update_application(pack["company"], pack["title"], "applied", note="applied via JARVIS")
    jobs = cl(JOBS, [])
    for j in jobs:
        if j["company"].lower() == pack["company"].lower() and pack["title"].lower()[:20] in j["role"].lower():
            j.update(resume_version=pack.get("version", "tailored"), source="jarvis-finder" if pack.get("lead") else "manual",
                     applied_on=dt.date.today().isoformat(), url=pack.get("url", ""))
    cs(JOBS, jobs)
    if pack.get("lead"):
        from skills.job_finder import set_lead_status
        set_lead_status(pack["lead"], "applied")


@tool("mark_applied", "Record that he applied to a job himself (lead number/company), for the tracker and insights.",
      {"job": {"type": "string"}, "role": {"type": "string"}}, ["job"])
def mark_applied(job: str, role: str | None = None):
    pack = _find_pack(job)
    if pack:
        _record_applied(pack)
        return f"Marked {pack['company']} - {pack['title']} as applied (tailored resume)."
    from skills.job_finder import get_lead, set_lead_status
    from skills.career import update_application
    j = get_lead(job)
    if j:
        set_lead_status(j["id"], "applied")
        return update_application(j["company"], j["title"], "applied", note="applied (base resume)")
    return update_application(job, role, "applied")


# ---------------------------------------------------------------- referrals & outreach
@tool("find_referrals",
      "Find people who could refer him at a company - alumni from his college, engineers on relevant teams, and "
      "recruiters - from public search results, and draft a personal connection note + referral message for each. "
      "He sends them himself (JARVIS can open their profiles); replies are tracked.",
      {"company": {"type": "string"}, "role": {"type": "string", "description": "The job he's targeting there"}},
      ["company"])
def find_referrals(company: str, role: str | None = None):
    from skills.web import search
    from skills.job_finder import profile
    p = profile()
    college = p.get("college") or ""
    role = role or (p.get("target_roles") or ["AI Engineer"])[0]
    queries = [f'site:linkedin.com/in "{company}" "{college}"' if college else None,
               f'site:linkedin.com/in "{company}" {role} India', f'site:linkedin.com/in "{company}" "machine learning" Bengaluru',
               f'site:linkedin.com/in "{company}" (recruiter OR "talent acquisition") India']
    results = []
    for q in [q for q in queries if q]:
        try:
            results += [f"{r['title']} | {r['url']} | {r['snippet'][:200]}" for r in search(q, 8)
                        if "linkedin.com/in/" in r["url"]]
        except Exception:
            pass
    if not results:
        return f"Couldn't find public profiles for people at {company} right now."
    out = _llm_json(
        f"From these LinkedIn search results, pick up to 6 people who CURRENTLY work at {company} and could help "
        f"{p.get('name') or config.USER_NAME} (a {p.get('seniority', 'early-career')} candidate from {college or 'his college'}, "
        f"targeting '{role}'). Prefer: alumni of his college, people in relevant engineering/ML teams, recruiters. Only "
        f"use names/titles visible in the results. Label someone 'alumni' ONLY if their result text explicitly mentions "
        f"{college or 'his college'} - never assume; otherwise use 'team' or 'recruiter', and don't mention a shared "
        "college in their note. For each, write a LinkedIn connection note (max 280 chars, specific, "
        "mentions the shared college/team, no hard ask) and a follow-up referral message for after they accept (max 90 "
        f"words, polite, mentions the role and why he fits, offers resume).\nHis summary: {p.get('summary', '')}\n\n"
        "RESULTS:\n" + "\n".join(results[:30]) +
        '\n\nJSON: {"people": [{"name": "", "title": "", "url": "", "why": "alumni|team|recruiter", "note": "", "message": ""}]}')
    raw = out if isinstance(out, list) else (out or {}).get("people", [])
    people = [x for x in raw if isinstance(x, dict) and x.get("url")]
    data = _load(OUTREACH, [])
    n0 = max([x["n"] for x in data] + [0])
    for i, x in enumerate(people, 1):
        data.append({**x, "n": n0 + i, "company": company, "role": role, "status": "drafted",
                     "created": dt.date.today().isoformat()})
    _save(OUTREACH, data)
    CAREER.mkdir(parents=True, exist_ok=True)
    safe_company = re.sub(r"[^\w ]", "", company)
    md = CAREER / f"Referrals - {safe_company}.md"
    md.write_text(f"# Referral outreach - {company} ({role})\n\n" + "\n\n".join(
        f"## #{n0 + i} {x['name']} - {x['title']} ({x['why']})\n{x['url']}\n\n**Connection note:** {x['note']}\n\n"
        f"**After they accept:** {x['message']}" for i, x in enumerate(people, 1)), encoding="utf-8")
    return (f"Found {len(people)} people at {company}: " + "; ".join(f"#{n0 + i} {x['name']} ({x['why']})"
            for i, x in enumerate(people, 1)) + f". Messages drafted in {md}. He can say 'open number N' to open a "
            "profile and copy the note, then 'mark N sent'. (Sending is his click - LinkedIn doesn't allow automation.)")


@tool("outreach_status", "Show referral/outreach messages: drafted, sent, replied, referred - and who needs a follow-up.")
def outreach_status():
    data = _load(OUTREACH, [])
    if not data:
        return "No outreach yet. Say 'find referrals at <company>'."
    out = []
    for x in data[-20:]:
        due = x.get("status") == "sent" and x.get("sent_on") and \
            (dt.date.today() - dt.date.fromisoformat(x["sent_on"])).days >= 6
        out.append(f"#{x['n']} {x['name']} ({x['company']}, {x['why']}): {x['status']}" + (" - follow up due" if due else ""))
    return "\n".join(out)


@tool("update_outreach", "Update a referral contact (number): mark sent / replied / referred / no_response, open "
                         "their profile, or copy the drafted note to the clipboard.",
      {"n": {"type": "integer"}, "status": {"type": "string", "enum": ["sent", "replied", "referred", "no_response"]},
       "open_profile": {"type": "boolean"}, "copy": {"type": "string", "enum": ["note", "message"]}}, ["n"])
def update_outreach(n: int, status: str | None = None, open_profile: bool = False, copy: str | None = None):
    data = _load(OUTREACH, [])
    x = next((d for d in data if d["n"] == n), None)
    if not x:
        return "No such contact."
    msg = []
    if status:
        x["status"] = status
        if status == "sent":
            x["sent_on"] = dt.date.today().isoformat()
        msg.append(f"{x['name']}: {status}.")
    if copy:
        import pyperclip
        pyperclip.copy(x["note"] if copy == "note" else x["message"])
        msg.append(f"The {copy} is on the clipboard - paste it into LinkedIn.")
    if open_profile:
        from skills.browser import browser_open
        browser_open(x["url"])
        msg.append("Profile opened in Chrome.")
    _save(OUTREACH, data)
    return " ".join(msg) or "Nothing changed."


def outreach_followups(once, say):
    for x in _load(OUTREACH, []):
        if x.get("status") == "sent" and x.get("sent_on"):
            days = (dt.date.today() - dt.date.fromisoformat(x["sent_on"])).days
            if days >= 6 and once(f"outreach:{x['n']}"):
                say(f"Sir, {x['name']} at {x['company']} hasn't replied in {days} days. Want me to draft a short follow-up?")


# ---------------------------------------------------------------- LinkedIn makeover
@tool("linkedin_makeover",
      "Rewrite his LinkedIn profile for recruiters: 3 headline options, an About section, experience rewrites, the top "
      "skills to list (in search order), featured-section ideas and 3 ready-to-post drafts (incl. one about building "
      "JARVIS). Reads his profile from a link/open page if possible, otherwise from the resume. Saved and opened.",
      {"profile_url": {"type": "string"}, "target_role": {"type": "string"}})
def linkedin_makeover(profile_url: str | None = None, target_role: str | None = None):
    from skills.job_finder import resume_text, profile
    p = profile()
    current = ""
    if profile_url:
        try:
            from skills.browser import B, browser_open
            browser_open(profile_url)
            current = B.call(lambda b: b.page.evaluate("() => document.body.innerText"), timeout=30)[:9000]
        except Exception:
            current = ""
    resume = resume_text()
    if not (resume or current):
        return "I need his resume or LinkedIn profile first."
    role = target_role or ", ".join(p.get("target_roles", [])[:3]) or "AI Engineer"
    events.progress("Rewriting your LinkedIn profile.")
    from skills.research_pro import _llm
    md = _llm(f"You are a top LinkedIn profile strategist for tech recruiting in India. Target roles: {role}.\n"
              "Using ONLY true facts from the material below, write Markdown with: '## Headlines' (3 options, max 220 "
              "chars, keyword-rich, e.g. 'AI Engineer | LLMs, RAG & Agents | ...'), '## About' (180-250 words, first "
              "person, hook first line, achievements with numbers, what he's looking for, keywords recruiters search), "
              "'## Experience rewrites' (per role: 3-4 punchy bullets), '## Skills to list' (top 15 in priority order "
              "for recruiter search), '## Featured section' (3 ideas), '## Profile checklist' (photo/banner/URL/open-to-"
              "work tips), '## Post drafts' (3 posts, 120-200 words each, authentic, with a hook and 3-5 hashtags; one "
              "about building his own JARVIS voice assistant - a local AI system with voice, vision and 200+ tools).\n\n"
              f"RESUME:\n{resume[:9000]}\n\nCURRENT LINKEDIN (may be empty):\n{current[:6000]}", big=True, max_tokens=5000)
    CAREER.mkdir(parents=True, exist_ok=True)
    path = CAREER / f"LinkedIn makeover {dt.date.today()}.md"
    path.write_text(md, encoding="utf-8")
    try:
        os.startfile(path)
    except Exception:
        pass
    head = md.split("## Headlines", 1)[-1].split("##", 1)[0].strip().splitlines()
    return f"LinkedIn makeover saved and opened: {path}. First headline option: {head[0] if head else ''}"


@tool("draft_linkedin_post", "Draft a LinkedIn post (about a project, achievement, learning, event) in his voice.",
      {"topic": {"type": "string"}, "tone": {"type": "string", "enum": ["professional", "storytelling", "technical", "casual"]}},
      ["topic"])
def draft_linkedin_post(topic: str, tone: str = "storytelling"):
    from skills.research_pro import _llm
    from skills.job_finder import profile
    p = profile()
    post = _llm(f"Write a {tone} LinkedIn post (120-220 words) for {p.get('name') or config.USER_NAME}, "
                f"{p.get('summary', '')}. Topic: {topic}. Strong first-line hook, short paragraphs, concrete details, a "
                "question or call to action at the end, 3-5 relevant hashtags. No emojis overload (max 2). Only claim "
                "things that are true from the topic description.", max_tokens=900)
    import pyperclip
    pyperclip.copy(post)
    return f"Post drafted and copied to the clipboard:\n{post}"
