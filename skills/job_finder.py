"""Daily job finder + opportunities (hackathons, competitions, fellowships).

Jobs: pulls fresh openings straight from company career boards (Greenhouse, Lever and Ashby public APIs - 47 AI/tech
companies to start, add more by voice) plus web search across LinkedIn / Wellfound / Instahyre / Naukri listings.
Filters by role, location and freshness, then scores each one 0-100 against the user's resume (with the reason and the
missing skills). Every morning: a short list of the best matches.
Opportunities: Unstop + Devfolio hackathons (APIs) and web search for Kaggle competitions, fellowships, GSoC-style
programmes - with registration-deadline reminders for the ones he's interested in.
"""
import datetime as dt
import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

import config
from core import events
from core.tools import tool

DATA = config.ROOT / "data"
PROFILE = DATA / "job_profile.json"
LEADS = DATA / "job_leads.json"
COMPANIES = DATA / "job_companies.json"
OPPS = DATA / "opportunities.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"}

DEFAULT_COMPANIES = {
    "greenhouse": ["anthropic", "databricks", "groww", "observeai", "druva", "rubrik", "scaleai", "snorkelai",
                   "togetherai", "assemblyai", "fivetran", "mongodb", "dataiku", "stripe", "zscaler", "airbnb"],
    "lever": ["cred", "meesho", "zeta", "paytm", "fampay", "palantir", "spotify"],
    "ashby": ["sarvam", "openai", "perplexity", "cohere", "elevenlabs", "langchain", "llamaindex", "composio", "atlan",
              "deepgram", "replit", "modal", "baseten", "mercor", "notion", "sierra", "harvey", "supabase", "pinecone",
              "weaviate", "smallest", "linear", "ramp"],
}
_lock = threading.Lock()


def _load(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _save(p, obj):
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(obj, indent=1, ensure_ascii=False), encoding="utf-8")


def _llm_json(prompt: str):
    from skills.research_pro import _llm
    return _llm(prompt, json_mode=True, max_tokens=3000)


# ---------------------------------------------------------------- profile (from the resume)
def resume_text() -> str:
    from skills.career import _resume_text
    r = _resume_text()
    return r[1] if r else ""


def profile(refresh: bool = False) -> dict:
    p = _load(PROFILE, {})
    if p.get("summary") and not refresh:
        return p
    text = resume_text()
    if not text:
        return p
    out = _llm_json("Read this resume and build a job-search profile. JSON: {\"name\": \"\", \"summary\": \"3-line "
                    "professional summary\", \"target_roles\": [\"5-8 realistic job titles to search, e.g. 'AI Engineer', "
                    "'ML Engineer', 'Software Engineer - AI'\"], \"skills\": [\"top 25 skills/tools\"], \"years_experience\": "
                    "number, \"seniority\": \"intern|entry|junior|mid|senior\", \"education\": \"degree, college, year\", "
                    "\"college\": \"college name only\", \"graduation_year\": number, \"highlights\": [\"4-6 strongest "
                    f"achievements with numbers\"]}}\n\nRESUME:\n{text[:12000]}")
    keep = {k: p[k] for k in ("locations", "remote_ok", "exclude", "min_ctc_lpa", "extra_roles") if k in p}
    p = {**out, "locations": ["Bengaluru", "Bangalore", "India", "Remote"], "remote_ok": True, "exclude": [],
         **keep, "built": dt.date.today().isoformat()}
    _save(PROFILE, p)
    return p


# ---------------------------------------------------------------- sources
def _companies() -> dict:
    c = _load(COMPANIES, {})
    return {k: sorted(set(DEFAULT_COMPANIES[k]) | set(c.get(k, []))) for k in DEFAULT_COMPANIES}


def _clean(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or "")).replace("&nbsp;", " ").replace("&amp;", "&")


def _greenhouse(slug):
    j = httpx.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", params={"content": "true"}, timeout=25).json()
    import html as h
    return [{"company": x.get("company_name") or slug.title(), "title": x["title"], "location": (x.get("location") or {}).get("name", ""),
             "url": x["absolute_url"], "posted": (x.get("first_published") or x.get("updated_at") or "")[:10],
             "desc": _clean(h.unescape(x.get("content", "")))[:2500], "source": "greenhouse"} for x in j.get("jobs", [])]


def _lever(slug):
    j = httpx.get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"}, timeout=25).json()
    return [{"company": slug.title(), "title": x["text"], "location": ", ".join(x["categories"].get("allLocations") or
             [x["categories"].get("location", "")]) + (" (remote)" if x.get("workplaceType") == "remote" else ""),
             "url": x["hostedUrl"], "posted": dt.datetime.fromtimestamp(x.get("createdAt", 0) / 1000).date().isoformat(),
             "desc": (x.get("descriptionPlain") or "")[:2500], "source": "lever"} for x in j if isinstance(x, dict)]


def _ashby(slug):
    j = httpx.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", timeout=25).json()
    return [{"company": slug.title(), "title": x["title"], "location": (x.get("location") or "") +
             (" (remote)" if x.get("isRemote") else ""), "url": x["jobUrl"], "posted": (x.get("publishedAt") or "")[:10],
             "desc": (x.get("descriptionPlain") or "")[:2500], "source": "ashby"} for x in j.get("jobs", []) if x.get("isListed", True)]


def _search_jobs(p: dict) -> list[dict]:
    """Web search for postings on job sites (results are titles/snippets/links)."""
    from skills.web import search
    roles = (p.get("target_roles") or ["AI Engineer"])[:4]
    loc = (p.get("locations") or ["Bengaluru"])[0]
    queries = [f"{r} jobs {loc} {dt.date.today():%B %Y}" for r in roles[:2]] + \
              [f"site:linkedin.com/jobs {roles[0]} {loc}", f"site:wellfound.com {roles[0]} India",
               f"site:instahyre.com {roles[0]}", f"{roles[1] if len(roles) > 1 else roles[0]} fresher hiring {loc} apply"]
    out = []
    for q in queries:
        try:
            for r in search(q, 6):
                if re.search(r"/jobs?/|/job-|careers|wellfound\.com/(jobs|company)|instahyre|naukri|linkedin\.com/jobs/view",
                             r["url"], re.I):
                    out.append({"company": "", "title": r["title"][:120], "location": "", "url": r["url"],
                                "posted": "", "desc": r.get("snippet", "")[:800], "source": "web"})
        except Exception:
            pass
    return out


SENIOR = re.compile(r"\b(senior|sr\.?|staff|principal|lead|manager|director|head|vp|architect|distinguished)\b", re.I)
NOT_ENG = re.compile(r"\b(sales|account (executive|manager)|marketing|recruit|talent|program manager|product manager|"
                     r"deployment manager|enablement|customer success|support|legal|counsel|finance|accountant|designer|"
                     r"partnerships|business development|bdr|sdr|gtm|go-to-market|operations manager|people|hr\b|"
                     r"content|writer|community|events|executive assistant|policy)\b", re.I)
FOREIGN = re.compile(r"\b(united states|usa|u\.s\.|us\b|new york|nyc|san francisco|sf\b|bay area|seattle|austin|boston|"
                     r"chicago|los angeles|denver|atlanta|miami|washington|california|texas|canada|toronto|vancouver|"
                     r"montreal|united kingdom|uk\b|london|dublin|ireland|europe|emea|germany|berlin|munich|france|"
                     r"paris|amsterdam|netherlands|spain|madrid|portugal|lisbon|poland|warsaw|switzerland|zurich|"
                     r"sweden|stockholm|israel|tel aviv|singapore|japan|tokyo|korea|seoul|australia|sydney|"
                     r"melbourne|brazil|mexico|latam|americas|north america|dubai|uae)\b", re.I)
INDIA_OK = re.compile(r"\b(india|bengaluru|bangalore|hyderabad|pune|mumbai|delhi|gurgaon|gurugram|noida|chennai|"
                      r"kolkata|ahmedabad|apac|asia|anywhere|worldwide|global)\b", re.I)


def _prefilter(jobs: list[dict], p: dict) -> list[dict]:
    words = set()
    for r in (p.get("target_roles") or []) + (p.get("extra_roles") or []):
        words |= {w.lower() for w in re.findall(r"[A-Za-z]{2,}", r) if w.lower() not in ("and", "the", "of")}
    core = re.compile(r"\b(ai|ml|machine learning|llm|genai|gen ai|nlp|data scien|deep learning|applied scien|"
                      r"research engineer|software engineer|sde|backend|python|agent|mlops|computer vision)\b", re.I)
    locs = [l.lower() for l in p.get("locations", []) if l.lower() != "remote"]
    cutoff = (dt.date.today() - dt.timedelta(days=30)).isoformat()
    targets = " ".join((p.get("target_roles") or []) + (p.get("extra_roles") or [])).lower()
    out, seen = [], set()
    for j in jobs:
        t = j["title"]
        if not core.search(t) and not any(w in t.lower() for w in words if len(w) > 3):
            continue
        m = NOT_ENG.search(t)
        if m and m.group(0).lower() not in targets:          # sales / PM / GTM etc. unless he targets them
            continue
        if any(x.lower() in (t + j["company"]).lower() for x in p.get("exclude", [])):
            continue
        key = (j["company"].lower(), re.sub(r"\W+", " ", t.lower()).strip())
        if key in seen:                                      # same role posted for several cities
            continue
        loc = j["location"]
        if j["source"] != "web" and loc:
            in_city = any(l in loc.lower() for l in locs) or INDIA_OK.search(loc)
            pure_remote = re.fullmatch(r"\s*(remote|\(remote\)|remote \(remote\))\s*", loc.lower()) is not None
            if not in_city and not (pure_remote and p.get("remote_ok", True)):
                continue                                     # e.g. "New York (remote)" isn't open to India
            if FOREIGN.search(loc) and not INDIA_OK.search(loc):
                continue
        seen.add(key)
        if j["posted"] and j["posted"] < cutoff:
            continue
        if re.search(r"\b(intern(ship)?)\b", t, re.I) and p.get("seniority") not in ("intern", "entry"):
            continue
        out.append(j)
    return out


def _jid(j) -> str:
    return hashlib.md5((j["url"].split("?")[0]).encode()).hexdigest()[:10]


def _score(batch: list[dict], p: dict) -> list[dict]:
    lines = "\n\n".join(f"JOB {i + 1}: {j['title']} at {j['company'] or '(see link)'} | {j['location']} | {j['url']}\n"
                        f"{j['desc'][:1200]}" for i, j in enumerate(batch))
    out = _llm_json(f"Score how well each job fits this candidate (0-100), like a sharp tech recruiter. Consider role, "
                    "skills, seniority (penalise roles needing far more experience), location. Be honest and spread "
                    "the scores: 85+ = apply today, 70-84 = strong, 50-69 = stretch, <50 = poor. The candidate lives in "
                    "Bengaluru, India and needs roles open to India-based people: any role that is clearly tied to "
                    "another country (US/UK/EU-only, visa needed) scores at most 30. Non-engineering roles (sales, "
                    f"program/product management, GTM) score at most 40.\nTarget roles: {', '.join(p.get('target_roles', [])[:8])}\n"
                    f"CANDIDATE: {p.get('summary', '')}\nSkills: {', '.join(p.get('skills', [])[:25])}\n"
                    f"Experience: {p.get('years_experience', '?')} years, {p.get('seniority', '?')}; {p.get('education', '')}\n\n"
                    f"{lines}\n\nJSON: {{\"scores\": [{{\"job\": 1, \"fit\": 0-100, \"why\": \"one line\", "
                    "\"gaps\": [\"missing skill\"], \"company\": \"company name if job had none\", \"title\": \"clean "
                    "job title\", \"seniority_ok\": true}}]}}")
    for s in (out or {}).get("scores", []):
        i = int(s.get("job", 0)) - 1
        if 0 <= i < len(batch):
            batch[i].update(fit=int(s.get("fit", 0)), why=s.get("why", ""), gaps=s.get("gaps", [])[:5])
            if not batch[i]["company"] and s.get("company"):
                batch[i]["company"] = s["company"]
            if batch[i]["source"] == "web" and s.get("title"):
                batch[i]["title"] = s["title"]
    return [b for b in batch if "fit" in b]


def find_jobs(announce: bool = False, extra_query: str | None = None) -> dict:
    p = profile()
    if not p.get("summary"):
        return {"error": "no resume"}
    if extra_query:
        p = {**p, "target_roles": [extra_query] + p.get("target_roles", [])}
    comps = _companies()
    calls = [(_greenhouse, s) for s in comps["greenhouse"]] + [(_lever, s) for s in comps["lever"]] + \
            [(_ashby, s) for s in comps["ashby"]]
    raw = []

    def safe(c):
        try:
            return c[0](c[1])
        except Exception:
            return []
    with ThreadPoolExecutor(10) as ex:
        for res in ex.map(safe, calls):
            raw += res
    raw += _search_jobs(p)
    leads = _load(LEADS, {})
    cands = [j for j in _prefilter(raw, p) if _jid(j) not in leads]
    cands.sort(key=lambda j: (j["source"] == "web", j["posted"] or ""), reverse=False)
    cands = sorted(cands, key=lambda j: j["posted"] or "", reverse=True)[:45]
    scored = []
    for i in range(0, len(cands), 8):
        try:
            scored += _score(cands[i:i + 8], p)
        except Exception as e:
            print(f"  [job scoring failed: {e}]")
    today = dt.date.today().isoformat()
    with _lock:
        leads = _load(LEADS, {})
        for j in scored:
            leads[_jid(j)] = {**j, "id": _jid(j), "found": today, "status": "new"}
        _save(LEADS, leads)
    good = sorted([j for j in scored if j["fit"] >= 70], key=lambda j: -j["fit"])
    res = {"checked": len(raw), "matched": len(cands), "scored": len(scored), "good": good[:8]}
    if announce and good:
        top = good[0]
        events.announce(f"Sir, I found {len(good)} strong job match{'es' if len(good) != 1 else ''} today. Top one: "
                        f"{top['company']}, {top['title']}, {top['fit']}% fit - {top['why']} Say 'show my job leads' "
                        "for the list.")
    return res


def daily_check():
    """Proactive: once a day after JOB_FINDER_HOUR, in the background."""
    st = _load(DATA / "job_finder_state.json", {})
    now = dt.datetime.now()
    if now.hour < config.JOB_FINDER_HOUR or st.get("last") == now.date().isoformat() or not resume_text():
        return
    st["last"] = now.date().isoformat()
    _save(DATA / "job_finder_state.json", st)
    threading.Thread(target=lambda: find_jobs(announce=True), daemon=True, name="job-finder").start()


def _numbered(min_fit: int = 0, status: str | None = "new") -> list[dict]:
    leads = sorted(_load(LEADS, {}).values(), key=lambda j: (-(j.get("fit") or 0), j.get("found", "")))
    return [j for j in leads if (j.get("fit") or 0) >= min_fit and (status is None or j.get("status") == status)]


def get_lead(ref: str) -> dict | None:
    ref = str(ref).strip().lstrip("#")
    leads = _load(LEADS, {})
    if ref in leads:
        return leads[ref]
    lst = _numbered(0, None if not ref.isdigit() else "new")
    if ref.isdigit() and 0 < int(ref) <= len(lst):
        return lst[int(ref) - 1]
    return next((j for j in lst if ref.lower() in (j["company"] + " " + j["title"]).lower()), None)


def set_lead_status(lead_id: str, status: str):
    with _lock:
        leads = _load(LEADS, {})
        if lead_id in leads:
            leads[lead_id]["status"] = status
            _save(LEADS, leads)


# ---------------------------------------------------------------- tools: jobs
@tool("find_jobs_now", "Search for new job openings right now that match the user's resume (company career boards + job "
                       "sites), score them for fit, and list the best. Optionally focus on a role/keyword.",
      {"focus": {"type": "string", "description": "Optional role or keyword, e.g. 'LLM engineer', 'NLP'"}})
def find_jobs_now(focus: str | None = None):
    if not resume_text():
        return "I need his resume first - ask where it is, then set_resume."
    events.progress("Scanning career boards and job sites - about a minute.")
    r = find_jobs(extra_query=focus)
    if r.get("error"):
        return r["error"]
    if not r["good"]:
        return (f"Checked {r['checked']} openings, {r['matched']} were relevant and new, but none scored 70%+ for him. "
                + (job_leads(50) if r["scored"] else ""))
    return f"Checked {r['checked']} openings; {r['scored']} relevant new ones scored.\n" + job_leads(70)


@tool("job_leads", "Show the job openings JARVIS found, best fit first (numbered, for 'tell me about number 2', "
                   "'prepare an application for 1').",
      {"min_fit": {"type": "integer", "description": "Minimum fit score (default 60)"}})
def job_leads(min_fit: int = 60):
    lst = _numbered(0, "new")
    show = [(i + 1, j) for i, j in enumerate(lst) if (j.get("fit") or 0) >= min_fit][:10]
    if not show:
        return "No open job leads" + (f" with fit {min_fit}+" if min_fit else "") + ". Say 'find jobs now' to search."
    return "\n".join(f"{n}. {j['company']} - {j['title']} ({j['location'] or 'location n/a'}) - {j['fit']}% fit: "
                     f"{j.get('why', '')}" + (f" | gaps: {', '.join(j['gaps'][:3])}" if j.get("gaps") else "")
                     for n, j in show)


@tool("job_lead_details", "Details of one job lead (by number or company): description, fit reasoning, link; can open it.",
      {"lead": {"type": "string"}, "open": {"type": "boolean"}}, ["lead"])
def job_lead_details(lead: str, open: bool = False):
    j = get_lead(lead)
    if not j:
        return "No such lead."
    if open:
        from skills.browser import browser_open
        browser_open(j["url"])
    return (f"{j['company']} - {j['title']} | {j['location']} | posted {j['posted'] or '?'} | {j.get('fit')}% fit\n"
            f"Why: {j.get('why', '')}\nGaps: {', '.join(j.get('gaps', []))}\nLink: {j['url']}\n\n{j['desc'][:1500]}")


@tool("dismiss_job_lead", "Hide a job lead he's not interested in.", {"lead": {"type": "string"}}, ["lead"])
def dismiss_job_lead(lead: str):
    j = get_lead(lead)
    if not j:
        return "No such lead."
    set_lead_status(j["id"], "dismissed")
    return f"Dismissed {j['company']} - {j['title']}."


@tool("set_job_preferences", "Set job-search preferences: target roles, locations, remote, companies/keywords to "
                             "exclude, minimum CTC (LPA), or re-read the resume.",
      {"roles": {"type": "array", "items": {"type": "string"}}, "locations": {"type": "array", "items": {"type": "string"}},
       "exclude": {"type": "array", "items": {"type": "string"}}, "min_ctc_lpa": {"type": "number"},
       "add_company": {"type": "string", "description": "A company whose career board to watch"},
       "reread_resume": {"type": "boolean"}})
def set_job_preferences(roles: list | None = None, locations: list | None = None, exclude: list | None = None,
                        min_ctc_lpa: float | None = None, add_company: str | None = None, reread_resume: bool = False):
    p = profile(refresh=reread_resume)
    if roles:
        p["extra_roles"] = roles
        p["target_roles"] = list(dict.fromkeys(roles + p.get("target_roles", [])))[:10]
    if locations:
        p["locations"] = locations + (["Remote"] if p.get("remote_ok", True) and "Remote" not in locations else [])
    if exclude is not None:
        p["exclude"] = exclude
    if min_ctc_lpa is not None:
        p["min_ctc_lpa"] = min_ctc_lpa
    _save(PROFILE, p)
    msg = []
    if add_company:
        slug = re.sub(r"[^a-z0-9]", "", add_company.lower())
        found = None
        for kind, fn in (("greenhouse", _greenhouse), ("lever", _lever), ("ashby", _ashby)):
            try:
                if fn(slug):
                    found = kind
                    break
            except Exception:
                continue
        if found:
            c = _load(COMPANIES, {})
            c.setdefault(found, [])
            if slug not in c[found]:
                c[found].append(slug)
            _save(COMPANIES, c)
            msg.append(f"Now watching {add_company}'s career board ({found}).")
        else:
            msg.append(f"Couldn't find a public career board for {add_company} - I'll still catch it via job-site search.")
    return " ".join(msg + [f"Targets: {', '.join(p.get('target_roles', [])[:6])}; locations: "
                           f"{', '.join(p.get('locations', []))}" + (f"; excluding {', '.join(p['exclude'])}" if p.get("exclude") else "")])


# ---------------------------------------------------------------- opportunities
def _unstop(kind: str) -> list[dict]:
    j = httpx.get("https://unstop.com/api/public/opportunity/search-result",
                  params={"opportunity": kind, "per_page": 25, "oppstatus": "open"}, headers=UA, timeout=25).json()
    out = []
    for x in j.get("data", {}).get("data", []):
        reg = x.get("regnRequirements") or {}
        out.append({"name": x["title"], "org": (x.get("organisation") or {}).get("name", ""), "kind": kind.rstrip("s"),
                    "deadline": (reg.get("end_regn_dt") or x.get("end_date") or "")[:10], "mode": x.get("region", ""),
                    "url": "https://unstop.com/" + x["public_url"], "prize": ", ".join(
                        str(p.get("cash") or p.get("rank") or "") for p in (x.get("prizes") or [])[:2] if isinstance(p, dict)),
                    "tags": [t.get("name", "") for t in (x.get("required_skills") or [])[:6] if isinstance(t, dict)],
                    "source": "unstop"})
    return out


def _devfolio() -> list[dict]:
    j = httpx.post("https://api.devfolio.co/api/search/hackathons", json={"type": "application_open", "from": 0, "size": 30},
                   headers=UA, timeout=25).json()
    out = []
    for h in j.get("hits", {}).get("hits", []):
        s = h["_source"]
        out.append({"name": s.get("name") or "Hackathon", "org": (s.get("tagline") or "")[:80], "kind": "hackathon",
                    "deadline": (((s.get("hackathon_setting") or {}).get("reg_ends_at")) or s.get("starts_at") or "")[:10],
                    "mode": "online" if s.get("is_online") else (s.get("city") or "offline"),
                    "url": f"https://{s['slug']}.devfolio.co", "prize": "",
                    "tags": [t.get("name", "") if isinstance(t, dict) else str(t) for t in (s.get("themes") or [])[:6]],
                    "source": "devfolio"})
    return out


def _search_opps(p: dict) -> list[dict]:
    from skills.web import search
    qs = [f"Kaggle competitions open {dt.date.today():%B %Y}", f"AI ML fellowship India applications open {dt.date.today().year}",
          f"open source programs students {dt.date.today().year} applications (GSoC, LFX, MLH Fellowship)",
          f"AI hackathon India {dt.date.today():%B %Y} registration"]
    snippets = []
    for q in qs:
        try:
            snippets += [f"{r['title']} | {r['url']} | {r['snippet'][:250]}" for r in search(q, 5)]
        except Exception:
            pass
    if not snippets:
        return []
    out = _llm_json(f"Today is {dt.date.today()}. From these search results, list concrete OPEN opportunities (competitions, "
                    "fellowships, open-source programmes, hackathons) a final-year CS/AI student could apply to. Skip "
                    "anything closed or vague. JSON: {\"items\": [{\"name\": \"\", \"org\": \"\", \"kind\": "
                    "\"competition|fellowship|program|hackathon\", \"deadline\": \"YYYY-MM-DD or ''\", \"url\": \"\", "
                    "\"prize\": \"\", \"tags\": []}]}\n\n" + "\n".join(snippets))
    return [{**i, "mode": "", "source": "web"} for i in (out or {}).get("items", []) if i.get("url")]


def scan_opportunities() -> list[dict]:
    p = profile()
    found = []
    for fn in (lambda: _unstop("hackathons"), lambda: _unstop("competitions"), _devfolio, lambda: _search_opps(p)):
        try:
            found += fn()
        except Exception as e:
            print(f"  [opportunities source failed: {e}]")
    today = dt.date.today().isoformat()
    found = [o for o in found if not o.get("deadline") or o["deadline"] >= today]
    skills = {s.lower() for s in p.get("skills", [])}
    tech = re.compile(r"\b(ai|a\.i\.|ml|machine learning|llm|llms|genai|gen ai|generative|agents?|agentic|data|"
                      r"python|deep learning|nlp|vision|neural|kaggle|hack|hackathon|coding|code|developer|software|"
                      r"cloud|devops|open source|gsoc|research|fellowship|robotics|iot|blockchain|cyber|ctf)\b", re.I)
    for o in found:                                   # relevance: AI/ML/tech first; elocution/animation/etc. sink
        blob = o["name"] + " " + o.get("org", "") + " " + " ".join(o.get("tags", []))
        hits = {m.group(0).lower() for m in tech.finditer(blob)}
        o["relevance"] = len(hits) + 2 * len(hits & {"ai", "ml", "llm", "genai", "machine learning", "agents", "agentic",
                                                    "generative", "deep learning", "nlp", "data"}) + \
            sum(1 for t in o.get("tags", []) if t.lower() in skills)
    with _lock:
        cur = {o["url"]: o for o in _load(OPPS, [])}
        for o in found:
            old = cur.get(o["url"], {})
            cur[o["url"]] = {**o, "status": old.get("status", "new"), "first_seen": old.get("first_seen", today)}
        allo = [o for o in cur.values() if not o.get("deadline") or o["deadline"] >= today]
        _save(OPPS, allo)
    return found


def opportunity_reminders(once, say):
    """Proactive: weekly scan; deadline reminders for opportunities he marked interested."""
    st = _load(DATA / "job_finder_state.json", {})
    if st.get("opps_scan", "") < (dt.date.today() - dt.timedelta(days=6)).isoformat():
        st["opps_scan"] = dt.date.today().isoformat()
        _save(DATA / "job_finder_state.json", st)
        threading.Thread(target=scan_opportunities, daemon=True).start()
    for o in _load(OPPS, []):
        if o.get("status") != "interested" or not o.get("deadline"):
            continue
        days = (dt.date.fromisoformat(o["deadline"]) - dt.date.today()).days
        if days in (3, 1, 0) and once(f"opp:{o['url']}:{days}"):
            say(f"Sir, registration for {o['name']} closes {'today' if days == 0 else 'tomorrow' if days == 1 else 'in 3 days'}.")


@tool("find_opportunities", "Find open hackathons, coding/ML competitions, fellowships and open-source programmes "
                            "(Unstop, Devfolio, Kaggle, GSoC-style), AI/ML ones first, with deadlines.",
      {"kind": {"type": "string", "enum": ["all", "hackathon", "competition", "fellowship", "program"]},
       "refresh": {"type": "boolean"}})
def find_opportunities(kind: str = "all", refresh: bool = False):
    opps = _load(OPPS, [])
    if refresh or not opps:
        events.progress("Looking for hackathons and opportunities.")
        scan_opportunities()
        opps = _load(OPPS, [])
    opps = [o for o in opps if o.get("status") != "dismissed" and (kind == "all" or o.get("kind") == kind)]
    relevant = [o for o in opps if o.get("relevance", 0) > 0 or o.get("status") == "interested"]
    opps = relevant if len(relevant) >= 3 else opps                # hide non-tech contests when there's enough
    opps.sort(key=lambda o: (-o.get("relevance", 0), o.get("deadline") or "9999"))
    if not opps:
        return "No open opportunities found right now."
    return "\n".join(f"{i + 1}. [{o['kind']}] {o['name']}" + (f" by {o['org']}" if o.get("org") else "") +
                     (f" - register by {o['deadline']}" if o.get("deadline") else "") + (f" ({o['mode']})" if o.get("mode") else "")
                     + (f", prize {o['prize']}" if o.get("prize") else "") + (" ★ interested" if o.get("status") == "interested" else "")
                     for i, o in enumerate(opps[:12])) + "\n(He can say 'I'm interested in 2' for deadline reminders.)"


@tool("mark_opportunity", "Mark an opportunity (number from find_opportunities) as interested (deadline reminders), "
                          "registered, or dismissed; can open its page.",
      {"item": {"type": "string"}, "status": {"type": "string", "enum": ["interested", "registered", "dismissed"]},
       "open": {"type": "boolean"}}, ["item", "status"])
def mark_opportunity(item: str, status: str, open: bool = False):
    opps = [o for o in _load(OPPS, []) if o.get("status") != "dismissed"]
    opps.sort(key=lambda o: (-o.get("relevance", 0), o.get("deadline") or "9999"))
    o = opps[int(item) - 1] if item.strip().isdigit() and 0 < int(item) <= len(opps) else \
        next((x for x in opps if item.lower() in x["name"].lower()), None)
    if not o:
        return "No such opportunity."
    allo = _load(OPPS, [])
    for x in allo:
        if x["url"] == o["url"]:
            x["status"] = status
    _save(OPPS, allo)
    if open:
        from skills.browser import browser_open
        browser_open(o["url"])
    return f"{o['name']}: {status}." + (f" I'll remind you before registration closes on {o['deadline']}." if status == "interested" and o.get("deadline") else "")
