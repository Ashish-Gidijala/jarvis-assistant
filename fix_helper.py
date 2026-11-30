"""JARVIS code-fix helper - your free replacement for asking Claude.

Uses the free Gemini key in .env to propose precise edits to JARVIS's own code, shows you the diff,
backs up every file it touches and only applies the change after you type "y".

    python fix_helper.py                          # pick an item from IMPROVEMENTS_TODO.md, or type a problem
    python fix_helper.py "the weather reply is too long"
    python fix_helper.py "..." --files skills/web.py core/tts.py   # choose the files yourself
    python fix_helper.py --undo                   # restore the files changed by the last fix
    python fix_helper.py --dry-run "..."          # show the diff, change nothing
"""
import argparse
import ast
import datetime as dt
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import config  # noqa: E402

BACKUPS = ROOT / "data" / "fix_backups"
TODO = ROOT / "IMPROVEMENTS_TODO.md"
SKIP = {".venv", "data", "models", "__pycache__", "vendor"}
MAX_FILE_CHARS = 60_000


def code_files() -> list[Path]:
    out = []
    for p in sorted(ROOT.rglob("*")):
        if p.suffix in {".py", ".html"} and not (set(p.relative_to(ROOT).parts) & SKIP) and p.name != "fix_helper.py":
            out.append(p)
    return out


def summary(p: Path) -> str:
    text = p.read_text(encoding="utf-8", errors="ignore")
    m = re.match(r'\s*(?:"""|\'\'\')(.*?)(?:"""|\'\'\'|\n)', text, re.S)
    first = (m.group(1).strip().splitlines() or [""])[0] if m else ""
    tools = re.findall(r'@tool\(\s*"([^"]+)"', text)[:12]
    return f"{p.relative_to(ROOT).as_posix()}: {first[:110]}" + (f" | tools: {', '.join(tools)}" if tools else "")


def gemini(prompt: str, json_mode=True) -> str:
    from google import genai
    from google.genai import types
    if not config.GEMINI_API_KEY:
        sys.exit("GEMINI_API_KEY is missing from .env")
    client = genai.Client(api_key=config.GEMINI_API_KEY, http_options=types.HttpOptions(timeout=180_000))
    cfg = types.GenerateContentConfig(temperature=0.1, response_mime_type="application/json" if json_mode else None)
    last = None
    for model in config.GEMINI_RESEARCH_MODELS:
        try:
            r = client.models.generate_content(model=model, contents=prompt, config=cfg)
            if r.text:
                print(f"  (model: {model})")
                return r.text
        except Exception as e:  # rate limit / unavailable -> next model
            last = e
    sys.exit(f"Gemini unavailable: {last}")


def todo_items() -> list[str]:
    if not TODO.exists():
        return []
    parts = re.split(r"\n(?=## )", TODO.read_text(encoding="utf-8"))
    return [p.strip() for p in parts if p.strip().startswith("## ")]


def choose_files(problem: str) -> list[Path]:
    listing = "\n".join(summary(p) for p in code_files())
    raw = gemini(f"""You maintain JARVIS, a Python voice assistant. Which files must be read or edited to make this change?
CHANGE REQUEST: {problem}

FILES:
{listing}

Return JSON: {{"files": ["path/one.py", ...]}} - at most 4 files, most relevant first. Include config.py only if a
setting is involved. If a NEW tool will be added, include core/tools.py (tools must be listed in TOOL_GROUPS).""")
    names = json.loads(raw).get("files", [])
    files = [ROOT / n for n in names if (ROOT / n).is_file()]
    if not files:
        sys.exit("Couldn't work out which files to change - rerun with --files.")
    return files


EDIT_PROMPT = """You are a careful senior Python engineer maintaining JARVIS, a Windows voice assistant.
Make the SMALLEST correct change that fulfils the request. Keep the existing style. Don't refactor unrelated code.
Don't remove features. Never put API keys in code.

CHANGE REQUEST:
{problem}

{files}

Return JSON exactly like:
{{"explanation": "2-4 plain-English sentences: what was wrong and what you changed",
  "edits": [{{"file": "relative/path.py", "search": "exact existing text", "replace": "new text"}}]}}

Rules for edits:
- "search" must be copied EXACTLY from the file (same indentation, same quotes) and appear exactly ONCE in it.
  Include 2-3 surrounding lines so it is unique.
- To add code, search for a nearby line and put that line plus the new code in "replace".
- If a new tool is added, also add its name to the right group in core/tools.py TOOL_GROUPS.
- If you cannot make the change safely, return "edits": [] and explain why."""


def propose(problem: str, files: list[Path], feedback: str = "") -> dict:
    blob = ""
    for p in files:
        text = p.read_text(encoding="utf-8")
        if len(text) > MAX_FILE_CHARS:
            text = text[:MAX_FILE_CHARS] + "\n# ... (truncated)"
        blob += f"\n===== FILE: {p.relative_to(ROOT).as_posix()} =====\n{text}\n"
    prompt = EDIT_PROMPT.format(problem=problem, files=blob)
    if feedback:
        prompt += f"\n\nYOUR PREVIOUS ATTEMPT FAILED: {feedback}\nFix that and try again."
    return json.loads(gemini(prompt))


def apply_in_memory(plan: dict) -> tuple[dict[Path, tuple[str, str]], str]:
    """Returns {path: (old, new)} or an error message."""
    changed: dict[Path, tuple[str, str]] = {}
    for e in plan.get("edits", []):
        p = (ROOT / e["file"]).resolve()
        if ROOT not in p.parents or not p.is_file():
            return {}, f"file not found: {e['file']}"
        old = changed[p][1] if p in changed else p.read_text(encoding="utf-8")
        n = old.count(e["search"])
        if n != 1:
            return {}, f"the search text for {e['file']} matched {n} times (must be exactly once): {e['search'][:120]!r}"
        new = old.replace(e["search"], e["replace"], 1)
        changed[p] = (changed[p][0] if p in changed else old, new)
    for p, (_, new) in changed.items():
        if p.suffix == ".py":
            try:
                ast.parse(new)
            except SyntaxError as err:
                return {}, f"the edit to {p.name} has a syntax error on line {err.lineno}: {err.msg}"
    return changed, ""


def show_diff(changed: dict[Path, tuple[str, str]]) -> Path:
    out = []
    for p, (old, new) in changed.items():
        rel = p.relative_to(ROOT).as_posix()
        out += difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"a/{rel}", f"b/{rel}")
    diff = "".join(out)
    path = ROOT / "data" / "last_fix.diff"
    path.parent.mkdir(exist_ok=True)
    path.write_text(diff, encoding="utf-8")
    print("\n" + (diff if len(diff) < 6000 else diff[:6000] + "\n... (full diff in data/last_fix.diff)"))
    return path


def backup_and_write(changed: dict[Path, tuple[str, str]], problem: str):
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = BACKUPS / stamp
    dest.mkdir(parents=True, exist_ok=True)
    manifest = {"problem": problem, "files": []}
    for p, (old, new) in changed.items():
        rel = p.relative_to(ROOT).as_posix()
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        (dest / rel).write_text(old, encoding="utf-8")
        p.write_text(new, encoding="utf-8")
        manifest["files"].append(rel)
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(f"\nApplied. Backup saved in data/fix_backups/{stamp}. Restart JARVIS to load the change.")
    print("If anything breaks:  python fix_helper.py --undo")


def undo():
    if not BACKUPS.exists() or not any(BACKUPS.iterdir()):
        sys.exit("No backups to restore.")
    last = sorted(d for d in BACKUPS.iterdir() if d.is_dir())[-1]
    files = json.loads((last / "manifest.json").read_text(encoding="utf-8"))["files"]
    for rel in files:
        shutil.copy2(last / rel, ROOT / rel)
        print("restored", rel)
    shutil.move(str(last), str(last) + "-undone")
    print("Undo complete. Restart JARVIS.")


def check_imports(changed) -> str:
    """Byte-compile + import the changed modules in a separate process to catch obvious breakage."""
    mods = [p.relative_to(ROOT).with_suffix("").as_posix().replace("/", ".") for p in changed if p.suffix == ".py"]
    mods = [m for m in mods if m not in {"main", "make_shortcut", "setup_google"}]   # these run on import
    if not mods:
        return ""
    code = "import importlib,sys;sys.path.insert(0,'.');[importlib.import_module(m) for m in sys.argv[1:]]"
    r = subprocess.run([sys.executable, "-c", code, *mods], cwd=ROOT, capture_output=True, text=True, timeout=120)
    return (r.stderr.strip().splitlines() or ["import failed"])[-1] if r.returncode else ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("problem", nargs="*")
    ap.add_argument("--files", nargs="*")
    ap.add_argument("--undo", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.undo:
        return undo()

    problem = " ".join(a.problem).strip()
    if not problem:
        items = todo_items()
        for i, it in enumerate(items, 1):
            print(f"[{i}] {it.splitlines()[0][3:]}")
        pick = input("\nNumber from the list above, or describe the change: ").strip()
        problem = items[int(pick) - 1] if pick.isdigit() and 0 < int(pick) <= len(items) else pick
    if not problem:
        sys.exit("Nothing to do.")

    files = [ROOT / f for f in a.files] if a.files else choose_files(problem)
    print("Files:", ", ".join(p.relative_to(ROOT).as_posix() for p in files))

    feedback, changed, plan = "", {}, {}
    for attempt in range(3):
        print(f"Asking Gemini for a fix (attempt {attempt + 1})...")
        plan = propose(problem, files, feedback)
        if not plan.get("edits"):
            sys.exit("No safe change proposed: " + plan.get("explanation", ""))
        changed, feedback = apply_in_memory(plan)
        if not feedback:
            break
        print("  rejected:", feedback)
    if feedback:
        sys.exit("Couldn't get a clean edit after 3 tries. Try --files with the exact file, or rephrase.")

    print("\nWHAT IT DID:", plan.get("explanation", ""))
    show_diff(changed)
    if a.dry_run:
        return print("\n(dry run - nothing changed)")
    if input("\nApply this change? [y/N] ").strip().lower() != "y":
        return print("Cancelled - nothing changed.")
    backup_and_write(changed, problem)
    err = check_imports(changed)
    if err:
        print(f"\nWARNING: a changed module fails to import: {err}")
        if input("Undo now? [Y/n] ").strip().lower() != "n":
            undo()


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
