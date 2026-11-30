"""Deep Research agent (free, multi-round): plans the investigation, searches many angles, READS dozens of sources,
takes notes on each, finds gaps and contradictions, searches again, then writes a long cited report.

  standard: ~2 rounds, ~20-30 sources, ~3-5 minutes        deep: ~3 rounds, ~40-60 sources, ~6-10 minutes
Runs in the background (shown on the dashboard), announces when done. Report: Documents\\JARVIS Research (.md + .docx).
"""
import datetime as dt
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import config
from core import events
from core.tools import tool

OUT = Path.home() / "Documents" / "JARVIS Research"


# ---------------------------------------------------------------- model helpers (spread load across free tiers)
_rr = {"i": 0}
_rr_lock = threading.Lock()


def _llm(prompt: str, json_mode: bool = False, big: bool = False, max_tokens: int = 1800) -> str | dict:
    """Small jobs rotate between Groq models and Gemini Flash-Lite; big jobs (synthesis) prefer Gemini's long context."""
    from groq import Groq
    order = []
    groq = [("groq", m) for m in ("openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b")] if config.GROQ_API_KEY else []
    gem = [("gemini", m) for m in (config.GEMINI_MODELS if big else list(reversed(config.GEMINI_MODELS)))] if config.GEMINI_API_KEY else []
    if big:
        order = gem + groq[::-1]
    else:
        with _rr_lock:
            _rr["i"] += 1
            k = _rr["i"]
        pool = groq + gem[:1]
        order = pool[k % len(pool):] + pool[:k % len(pool)] + gem[1:]
    last = None
    for attempt in range(2):
        for prov, model in order:
            try:
                if prov == "groq":
                    g = Groq(api_key=config.GROQ_API_KEY, timeout=60.0, max_retries=0)
                    kw = {"reasoning_effort": "low"} if "gpt-oss" in model else {}
                    if json_mode:
                        kw["response_format"] = {"type": "json_object"}
                    r = g.chat.completions.create(model=model, messages=[{"role": "user", "content": prompt}],
                                                  temperature=0.2, max_completion_tokens=max_tokens, **kw)
                    text = r.choices[0].message.content or ""
                else:
                    from skills.content import _gem
                    out = _gem(prompt, json_mode=json_mode, models=[model])
                    if json_mode:
                        return out
                    text = out
                text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
                if text:
                    return json.loads(text) if json_mode else text
            except Exception as e:
                last = e
        time.sleep(15)                                   # everything rate-limited: wait for the minute to roll over
    raise RuntimeError(f"AI services busy ({type(last).__name__})")


# ---------------------------------------------------------------- steps
def _plan(topic: str, depth: str) -> dict:
    n = 6 if depth == "standard" else 9
    return _llm(f"You are planning a rigorous research investigation. Today is {dt.date.today()}.\nTOPIC: {topic}\n"
                f"Break it into {n} sub-questions that together fully answer it (facts, numbers, comparisons, "
                "expert views, risks/criticism, recent developments). For each give 1-2 precise web search queries. "
                'Return JSON: {"title": "report title", "audience_need": "what the reader wants to decide/know", '
                '"questions": [{"q": "...", "searches": ["...", "..."]}]}', json_mode=True)


def _search_all(queries: list[str], seen: set[str], per: int = 5) -> list[dict]:
    from skills.web import search
    found = []

    def one(q):
        try:
            return search(q, per)
        except Exception:
            return []
    with ThreadPoolExecutor(4) as ex:
        for res in ex.map(one, queries):
            for r in res:
                u = r.get("url", "").split("#")[0]
                host = urlparse(u).netloc
                if not u or u in seen or any(b in host for b in ("youtube.com", "facebook.com", "instagram.com",
                                                                  "tiktok.com", "pinterest.")):
                    continue
                seen.add(u)
                found.append(r)
    return found


def _read_and_note(sources: list[dict], topic: str, questions: list[str], start_id: int) -> list[dict]:
    from skills.web import _page_text
    qtxt = "\n".join(f"- {q}" for q in questions)

    def work(args):
        i, s = args
        text = _page_text(s["url"], 9000) or s.get("snippet", "")
        if len(text) < 200:
            return None
        try:
            n = _llm(f"Extract research notes from this source for the topic '{topic}'.\nSub-questions:\n{qtxt}\n\n"
                     f"SOURCE: {s.get('title', '')} ({s['url']})\n{text[:7000]}\n\n"
                     "Return JSON: {\"relevance\": 0-10, \"notes\": [\"specific fact/number/claim with context\"], "
                     "\"quotes\": [\"short exact quote worth citing\"], \"date\": \"publication date if visible\", "
                     "\"credibility\": \"high|medium|low (why)\"}. Only facts actually in the source. Max 8 notes.",
                     json_mode=True, max_tokens=1200)
        except Exception:
            return None
        if not isinstance(n, dict) or (n.get("relevance") or 0) < 4 or not n.get("notes"):
            return None
        return {"id": i, "title": s.get("title", "")[:150], "url": s["url"], **n}

    with ThreadPoolExecutor(4) as ex:
        out = [x for x in ex.map(work, enumerate(sources, start_id)) if x]
    return out


def _gaps(topic: str, plan: dict, notes: list[dict]) -> list[str]:
    digest = "\n".join(f"[{n['id']}] " + " | ".join(n["notes"][:4]) for n in notes)[:12000]
    out = _llm(f"Research topic: {topic}\nSub-questions: {json.dumps([q['q'] for q in plan.get('questions', [])])}\n\n"
               f"Notes gathered so far:\n{digest}\n\nWhat important gaps, unverified claims, contradictions or missing "
               "recent data remain? Give 3-6 NEW, precise web search queries to close them. "
               'Return JSON: {"gaps": ["..."], "searches": ["..."]}', json_mode=True)
    return (out or {}).get("searches", [])[:6] if isinstance(out, dict) else []


def _write(topic: str, plan: dict, notes: list[dict], depth: str) -> str:
    notes = sorted(notes, key=lambda n: -(n.get("relevance") or 0))[:60 if depth == "deep" else 40]
    src = "\n\n".join(f"[{n['id']}] {n['title']} ({urlparse(n['url']).netloc}; {n.get('date') or 'undated'}; "
                      f"credibility {n.get('credibility', '?')})\n- " + "\n- ".join(n["notes"]) +
                      ("\nQuotes: " + " / ".join(n.get("quotes", [])[:2]) if n.get("quotes") else "") for n in notes)
    prompt = (f"Write a professional deep-research report in Markdown. Today is {dt.date.today():%d %B %Y}.\n"
              f"TOPIC: {topic}\nREADER'S NEED: {plan.get('audience_need', '')}\n\n"
              "Structure: '# Title', '## Executive summary' (5-7 sentences with the bottom line first), "
              "'## Key findings' (bullets with numbers), then one section per major theme with analysis (compare, "
              "explain why, give numbers and dates), '## Disagreements & uncertainties', '## What this means / "
              "recommendations', '## Sources' (numbered list: [n] Title - domain).\n"
              "Rules: cite EVERY factual claim with [n] matching the source ids below; prefer recent and "
              "high-credibility sources; never invent facts or numbers not in the notes; flag when sources conflict. "
              f"Length: {'2000-3000' if depth == 'deep' else '1200-1800'} words.\n\nSOURCE NOTES:\n{src}")
    report = _llm(prompt, big=True, max_tokens=8000)
    links = "\n".join(f"[{n['id']}] {n['title']} - {n['url']}" for n in sorted(notes, key=lambda n: n["id"]))
    report = report.split("## Sources")[0].rstrip() + "\n\n## Sources\n" + links      # real links, in order
    return report


def _save(title: str, report: str) -> tuple[Path, Path | None]:
    OUT.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w\- ]", "", title)[:70].strip() or "Research"
    md = OUT / f"{dt.date.today()} {safe}.md"
    md.write_text(report, encoding="utf-8")
    docx_path = None
    try:
        import docx
        d = docx.Document()
        for line in report.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith("# "):
                d.add_heading(s[2:], 0)
            elif s.startswith("## "):
                d.add_heading(s[3:], 1)
            elif s.startswith("### "):
                d.add_heading(s[4:], 2)
            elif s.startswith(("- ", "* ")):
                d.add_paragraph(re.sub(r"\*\*(.+?)\*\*", r"\1", s[2:]), style="List Bullet")
            else:
                d.add_paragraph(re.sub(r"\*\*(.+?)\*\*", r"\1", s))
        docx_path = md.with_suffix(".docx")
        d.save(docx_path)
    except Exception as e:
        print(f"  [research docx failed: {e}]")
    return md, docx_path


def run_research(topic: str, depth: str, task: dict | None = None) -> dict:
    t0 = time.time()

    def step(s):
        print(f"  [research] {s}")
        if task is not None:
            task["steps"].append(s)
            try:
                from skills.tasks import _publish
                _publish()
            except Exception:
                pass

    step("planning")
    plan = _plan(topic, depth)
    questions = [q["q"] for q in plan.get("questions", [])]
    queries = [s for q in plan.get("questions", []) for s in q.get("searches", [])][:16]
    seen: set[str] = set()
    notes: list[dict] = []
    rounds = 2 if depth == "standard" else 3
    for r in range(rounds):
        if task and task["cancel"].is_set():
            raise RuntimeError("cancelled")
        step(f"round {r + 1}: searching {len(queries)} queries")
        srcs = _search_all(queries, seen, per=5 if r == 0 else 4)
        cap = (30 if depth == "deep" else 18) if r == 0 else (15 if depth == "deep" else 10)
        step(f"round {r + 1}: reading {min(cap, len(srcs))} sources")
        notes += _read_and_note(srcs[:cap], topic, questions, start_id=len(seen) + 1 - len(srcs) + 1000 * r)
        if r < rounds - 1:
            step("finding gaps")
            queries = _gaps(topic, plan, notes)
            if not queries:
                break
    for i, n in enumerate(sorted(notes, key=lambda n: n["id"]), 1):        # renumber sources 1..N
        n["id"] = i
    step(f"writing the report from {len(notes)} sources")
    report = _write(topic, plan, notes, depth)
    md, docx_path = _save(plan.get("title") or topic, report)
    summary = report.split("## Executive summary", 1)[-1].split("##", 1)[0].strip()
    summary = re.sub(r"\[\d+(?:,\s*\d+)*\]", "", summary)
    return {"md": str(md), "docx": str(docx_path) if docx_path else None, "sources": len(notes),
            "minutes": round((time.time() - t0) / 60, 1), "summary": re.sub(r"\s+", " ", summary)[:900],
            "title": plan.get("title") or topic}


@tool("deep_research_report",
      "Run an expert-level DEEP RESEARCH investigation in the background: multi-round web research reading 20-60 "
      "sources, then a long, fully cited report (Markdown + Word) in Documents\\JARVIS Research. Takes 3-10 minutes; "
      "JARVIS announces the result. Use for 'do deep research on', 'write me a report on', 'investigate thoroughly', "
      "market/technology/career/product research. (Quick answers: web_search; ~1 minute summaries: deep_research.)",
      {"topic": {"type": "string", "description": "The research question with all details/constraints"},
       "depth": {"type": "string", "enum": ["standard", "deep"], "description": "deep = more rounds and sources"}},
      ["topic"])
def deep_research_report(topic: str, depth: str = "standard"):
    import itertools
    from skills import tasks
    tid = f"t{next(tasks._ids)}"
    task = {"id": tid, "goal": f"Deep research: {topic}", "status": "running", "started": time.time(), "steps": [],
            "denied": [], "cancel": threading.Event()}
    tasks.TASKS[tid] = task

    def work():
        try:
            out = run_research(topic, depth, task)
            task.update(status="done", result=json.dumps(out), summary=out["summary"][:600], file=out["md"])
            try:
                import os
                os.startfile(out["docx"] or out["md"])
            except Exception:
                pass
            events.announce(f"Sir, your deep research on '{out['title']}' is ready - {out['sources']} sources in "
                            f"{out['minutes']} minutes. The bottom line: {out['summary'][:500]} The full report is open "
                            "and saved in Documents, JARVIS Research.")
        except Exception as e:
            task.update(status="failed" if "cancel" not in str(e) else "cancelled", result=str(e))
            if "cancel" not in str(e):
                events.announce(f"Sir, the deep research on '{topic[:60]}' failed: {e}")
        finally:
            task["finished"] = time.time()
            tasks._publish()
    threading.Thread(target=work, daemon=True, name=f"research-{tid}").start()
    tasks._publish()
    mins = "3 to 5" if depth == "standard" else "6 to 10"
    return (f"Deep research started in the background (task {tid}). Tell him briefly it'll take about {mins} minutes "
            "and you'll announce the findings.")
