"""Coding agent: builds whole multi-file projects, runs them, reads the errors, fixes them, and opens the result.

  web     - HTML/CSS/JS sites and apps: tested in headless Chrome (page errors + console errors)
  python  - scripts, CLIs, tkinter/pygame apps: run with JARVIS's Python; GUI apps that keep running = success
Projects live in Documents\\JARVIS Projects\\<name>. Up to 4 fix rounds. Everything stays on the laptop.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import config
from core import events
from core.tools import tool

ROOT = Path.home() / "Documents" / "JARVIS Projects"
MAX_FIXES = 4

SPEC = """You are an expert software engineer. Build a complete, working, polished project for this request:
"{goal}"

Constraints:
- kind "web" (HTML/CSS/JS, opened as local files - no build step, no server; CDN libraries via <script src> are OK)
  or kind "python" (Python 3.11 on Windows; ONLY the standard library plus: requests, numpy, matplotlib, pillow,
  openpyxl, python-docx, psutil, pygame is NOT available - use tkinter for GUIs).
- Choose the kind that best fits. Make it genuinely good: clean structure, nice UI for anything visual, sensible
  defaults, error handling, comments where helpful. No placeholders or TODOs.
- Data files it needs must be created by the code itself or included in files.
- Include a short README.md (what it is, how to run it).
- Python programs must not wait for console input when run with no arguments (show usage or run a demo instead).

Return JSON: {{"name": "kebab-case-project-name", "kind": "web" | "python", "entry": "index.html" or "main.py",
"summary": "one spoken sentence describing what you built", "files": {{"relative/path": "full file content", ...}}}}"""

FIX = """This project has a problem. Fix it.
Request: "{goal}"
Problem found when running it:
{error}

Current files:
{files}

Return JSON with ONLY the files you change (full new content): {{"files": {{"relative/path": "content"}},
"note": "one sentence on what you fixed"}}"""


def _llm_json(prompt: str, big: bool = True) -> dict:
    """Groq's 120B model first (fast), Gemini as backup (bigger context, slower)."""
    last = None
    if config.GROQ_API_KEY:
        from groq import Groq
        g = Groq(api_key=config.GROQ_API_KEY, timeout=120.0, max_retries=0)
        for model in config.GROQ_MODELS[:2]:
            try:
                kw = {"reasoning_effort": "medium"} if "gpt-oss" in model else {}
                r = g.chat.completions.create(model=model, messages=[{"role": "user", "content": prompt}],
                                              response_format={"type": "json_object"}, temperature=0.3,
                                              max_completion_tokens=7000 if big else 4000, **kw)
                return json.loads(r.choices[0].message.content)
            except Exception as e:
                last = e
                print(f"  [project builder {model} failed: {type(e).__name__}: {str(e)[:100]}]")
    from skills.content import _gem
    try:
        return _gem(prompt, json_mode=True)
    except Exception as e:
        raise RuntimeError(f"AI unavailable ({last or e})")


def _safe_path(root: Path, rel: str) -> Path:
    p = (root / rel.replace("\\", "/").lstrip("/")).resolve()
    if root.resolve() not in p.parents and p != root.resolve():
        raise ValueError(f"unsafe path {rel}")
    return p


def _write(root: Path, files: dict):
    for rel, content in files.items():
        p = _safe_path(root, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content if isinstance(content, str) else json.dumps(content, indent=2), encoding="utf-8")


def _read_all(root: Path, limit: int = 24000) -> str:
    out, total = [], 0
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in (".py", ".html", ".css", ".js", ".json", ".md", ".txt") \
                and "__pycache__" not in p.parts and p.name != "jarvis_project.json":
            text = p.read_text(encoding="utf-8", errors="replace")
            total += len(text)
            if total > limit:
                out.append(f"--- {p.relative_to(root)} (omitted, too long)")
                continue
            out.append(f"--- {p.relative_to(root)}\n{text}")
    return "\n".join(out)


def _test_python(root: Path, entry: str) -> str | None:
    """Run it. None = worked (or a GUI that stayed open); otherwise the error text."""
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe":
        py = py.with_name("python.exe")
    try:
        p = subprocess.Popen([str(py), entry], cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, creationflags=0x08000000)
        try:
            out, err = p.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()
            out, err = p.communicate()
            return None if "Traceback" not in (err or "") else err[-3000:]       # still running = GUI/server OK
        if p.returncode != 0 or "Traceback" in (err or ""):
            return f"Exit code {p.returncode}\n{(err or '')[-3000:]}\n{(out or '')[-800:]}"
        return None
    except Exception as e:
        return f"Couldn't run it: {e}"


def _test_web(root: Path, entry: str) -> str | None:
    errors = []
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            try:
                br = pw.chromium.launch(channel="chrome", headless=True)
            except Exception:
                br = pw.chromium.launch(headless=True)
            page = br.new_page(viewport={"width": 1280, "height": 800})
            page.on("pageerror", lambda e: errors.append(f"Uncaught error: {e}"))
            page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
            page.goto(_safe_path(root, entry).as_uri(), wait_until="load", timeout=20000)
            page.wait_for_timeout(2500)
            for el in page.query_selector_all("button")[:6]:              # poke the UI a little
                try:
                    el.click(timeout=800)
                    page.wait_for_timeout(250)
                except Exception:
                    pass
            body = page.inner_text("body")[:200].strip() if page.query_selector("body") else ""
            canvas = page.query_selector("canvas")
            br.close()
        errors = [e for e in errors if "favicon" not in e.lower() and "net::ERR_INTERNET" not in e]
        if not errors and not body and not canvas:
            errors.append("The page renders blank (no visible text or canvas).")
    except Exception as e:
        return None if "Executable doesn't exist" in str(e) else f"Test harness problem: {e}"
    return "\n".join(dict.fromkeys(errors))[:3000] or None


def _test(root: Path, meta: dict) -> str | None:
    return _test_web(root, meta["entry"]) if meta["kind"] == "web" else _test_python(root, meta["entry"])


def _fix_loop(root: Path, meta: dict, goal: str) -> tuple[bool, list[str]]:
    notes = []
    for i in range(MAX_FIXES + 1):
        events.progress("Testing it now." if i == 0 else "Testing the fix.")
        err = _test(root, meta)
        if not err:
            return True, notes
        print(f"  [project test failed]\n{err[:600]}")
        if i == MAX_FIXES:
            notes.append(f"still failing: {err.splitlines()[-1][:150] if err.strip() else err[:150]}")
            return False, notes
        events.progress("Found a problem - fixing it." if i == 0 else "Still not right, another fix.")
        fix = _llm_json(FIX.format(goal=goal, error=err, files=_read_all(root)), big=True)
        if fix.get("files"):
            _write(root, fix["files"])
        notes.append(fix.get("note", "fixed an error"))
    return False, notes


def _open(root: Path, meta: dict):
    try:
        if meta["kind"] == "web":
            os.startfile(_safe_path(root, meta["entry"]))
        else:
            py = Path(sys.executable).with_name("python.exe")
            subprocess.Popen(["cmd", "/k", str(py), meta["entry"]], cwd=root, creationflags=0x00000010)
        subprocess.Popen(["explorer", str(root)])
    except Exception as e:
        print(f"  [open project failed: {e}]")


def _build_confirm(goal: str, **_):
    return (f"I'll build that as a project in Documents, JARVIS Projects, then run and test it on this laptop, "
            "fixing any errors myself")


@tool("build_project",
      "Build a complete multi-file coding project from a description - websites, web apps, games, dashboards, "
      "Python tools and GUI apps - then run it, fix errors automatically, and open it. Use for 'build me a...', "
      "'make an app that...', 'create a website for...'. (Single small scripts: write_code.)",
      {"goal": {"type": "string", "description": "What to build, with every detail the user gave"}}, ["goal"],
      confirm=_build_confirm)
def build_project(goal: str):
    t0 = time.time()
    events.progress("On it, sir. Designing the project and writing the code.")
    spec = _llm_json(SPEC.format(goal=goal))
    files = spec.get("files") or {}
    if not files:
        return "The code generator returned nothing - try again in a moment."
    name = re.sub(r"[^a-z0-9-]+", "-", (spec.get("name") or "project").lower()).strip("-")[:40] or "project"
    root = ROOT / name
    if root.exists():
        root = ROOT / f"{name}-{time.strftime('%m%d-%H%M')}"
    root.mkdir(parents=True)
    meta = {"goal": goal, "kind": spec.get("kind", "web"), "entry": spec.get("entry") or
            ("index.html" if spec.get("kind") == "web" else "main.py"), "summary": spec.get("summary", ""),
            "created": time.strftime("%Y-%m-%d %H:%M")}
    _write(root, files)
    events.progress(f"Wrote {len(files)} files.")
    ok, notes = _fix_loop(root, meta, goal)
    meta.update(ok=ok, fixes=notes)
    (root / "jarvis_project.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    _open(root, meta)
    return (f"Project '{root.name}' ({meta['kind']}, {len(files)} files) built in {time.time() - t0:.0f}s at {root}. "
            f"{meta['summary']} " + ("Tested and working" if ok else "It still has an issue") +
            (f" after fixing: {'; '.join(notes)}" if notes else " - worked first time") + ". It's open now.")


def _project_dir(name: str) -> Path | None:
    if not ROOT.exists():
        return None
    dirs = sorted([p for p in ROOT.iterdir() if p.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True)
    if not name or name.lower() in ("it", "that", "last", "latest", "the last one"):
        return dirs[0] if dirs else None
    k = re.sub(r"[^a-z0-9]", "", name.lower())
    return next((p for p in dirs if k in re.sub(r"[^a-z0-9]", "", p.name.lower())), None)


@tool("improve_project", "Change, extend or fix a project JARVIS built (add features, restyle, fix a bug), then re-test it.",
      {"project": {"type": "string", "description": "Project name, or 'last'"},
       "change": {"type": "string"}}, ["project", "change"],
      confirm=lambda project, change, **_: f"I'll update the {project} project and re-test it on this laptop")
def improve_project(project: str, change: str):
    root = _project_dir(project)
    if not root:
        return f"No project called {project}. {list_projects()}"
    meta = json.loads((root / "jarvis_project.json").read_text(encoding="utf-8"))
    events.progress("Updating the code.")
    out = _llm_json(FIX.format(goal=meta["goal"] + f"\nREQUESTED CHANGE: {change}",
                               error="(no error - implement the requested change)", files=_read_all(root)))
    if not out.get("files"):
        return "No changes came back - try describing the change differently."
    _write(root, out["files"])
    ok, notes = _fix_loop(root, meta, meta["goal"] + f"\n(Changed: {change})")
    meta.setdefault("changes", []).append(change)
    meta["ok"] = ok
    (root / "jarvis_project.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    _open(root, meta)
    return (f"Updated {root.name}: {out.get('note', change)}. " + ("Tested and working." if ok else
            f"Still an issue: {notes[-1] if notes else ''}") + " It's open now.")


@tool("list_projects", "List coding projects JARVIS has built.")
def list_projects():
    if not ROOT.exists() or not any(ROOT.iterdir()):
        return "No projects built yet."
    out = []
    for p in sorted(ROOT.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)[:10]:
        try:
            m = json.loads((p / "jarvis_project.json").read_text(encoding="utf-8"))
            out.append(f"{p.name} ({m['kind']}, {m['created']}): {m.get('summary', '')[:100]}")
        except (OSError, json.JSONDecodeError, KeyError):
            out.append(p.name)
    return "\n".join(out)
