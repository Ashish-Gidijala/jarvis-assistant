"""JARVIS writes his own skills.

"Jarvis, learn how to check my college portal" -> Gemini writes a new skill module, it is checked for safety
problems, the code is opened in Notepad for review, and it is installed ONLY if the user says yes.
Installed skills live in skills/custom/ and load at every startup (a broken one is skipped, never fatal).
"""
import ast
import datetime as dt
import importlib
import json
import re
import subprocess
import sys
import traceback

import config
from core import events, tools
from core.tools import tool

CUSTOM = config.ROOT / "skills" / "custom"
DRAFTS = config.ROOT / "data" / "custom_skills"
INDEX = DRAFTS / "index.json"

BANNED_CALLS = {"eval", "exec", "compile", "__import__", "breakpoint"}
# Calls that change things on the laptop or outside it: any tool that uses one must ask permission (confirm=).
RISKY = re.compile(r"(os\.remove|os\.unlink|\.unlink\(|os\.rmdir|shutil\.(rmtree|move|copy\w*)|send2trash|"
                   r"subprocess\.|os\.system|os\.popen|winreg\.|ctypes\.|smtplib|"
                   r"requests\.(post|put|delete|patch)|httpx\.(post|put|delete|patch)|\.post\(|pyautogui\.|"
                   r"keyboard\.|send_email|send_whatsapp)")

API = '''
Write ONE Python 3.11 module for a Windows 11 laptop assistant ("JARVIS"). It is imported as skills.custom.<module_name>.

Register each ability with the decorator (it is already defined - just import it):
    from core.tools import tool
    @tool("custom_<verb_noun>", "<when to use it - written for an AI that picks tools>",
          {"param": {"type": "string", "description": "..."}},   # JSON-schema properties (may be {})
          ["param"],                                             # required params
          confirm="<spoken description of the action>")          # ONLY for risky tools (see rules)
    def custom_verb_noun(param: str) -> str:
        ...return a short plain-text result (it is read by an AI and then spoken)

Helpers you may use:
    import config                                  # config.ROOT = project folder (pathlib.Path), config.USER_NAME
    from skills.content import _gem                # _gem(prompt) -> str (Gemini); _gem(prompt, json_mode=True) -> dict/list
    from skills.web import web_search, read_webpage   # web_search(query) -> str, read_webpage(url) -> str
    from core.events import announce, progress     # announce(text): speak later; progress(text): speak a status now
    from skills import google_services as gs       # gs.connected(); gs.search_email(query, count) -> str;
                                                   # gs.check_email(count) -> str; gs.list_events() -> str
Installed packages you may import: requests, httpx, lxml, trafilatura, feedparser, psutil, pyautogui, pyperclip,
openpyxl, docx (python-docx), pypdf, dateparser, send2trash, numpy, PIL, pytz, the standard library. NOTHING else.
Store any data in: config.ROOT / "data" / "custom" / "<module_name>.json" (create the folder if needed).

Rules (strict):
- Tool names start with "custom_". 1-4 tools. Keep it under ~150 lines, clean and readable, with a module docstring.
- No eval/exec/compile/__import__, no pip installs, never read .env or API keys, no background threads or loops
  unless the request clearly needs a recurring check.
- Deleting files: use send2trash (Recycle Bin), never permanent deletion.
- Writing to its own data file needs no permission. Writing anywhere else must ask (confirm=).
- RISKY tools MUST pass confirm=: deleting/moving/overwriting files, sending messages or emails, posting data to
  websites, running programs or shell commands, controlling the mouse/keyboard, changing system settings.
  Read-only tools (fetching, reading, calculating) must NOT have confirm.
- Never buy, pay, book or enter passwords. If a login is needed, open the page for the user instead.
- Network calls: timeout=15 and a browser-like User-Agent. Catch exceptions and return a helpful message.
- Module-level KEYWORDS = [5-15 lowercase words/phrases the user would say that should make these tools available].

Reply as JSON: {"module_name": "snake_case_name", "summary": "one spoken sentence starting with 'It': what the skill does",
"example": "an example of what the user can say", "code": "<the full module source>"}
'''


def _load_index() -> dict:
    try:
        return json.loads(INDEX.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_index(idx: dict):
    DRAFTS.mkdir(parents=True, exist_ok=True)
    INDEX.write_text(json.dumps(idx, indent=2, ensure_ascii=False), encoding="utf-8")


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9_]", "_", (name or "").lower()).strip("_")
    s = re.sub(r"_+", "_", s)[:40] or "skill"
    return s if not s[0].isdigit() else "s_" + s


# ---------------------------------------------------------------- checking the code
def _check(code: str, slug: str, replacing: set[str] = frozenset()) -> tuple[list[str], list[str], list[str]]:
    """Returns (problems that block installing, risk notes for the user, tool names)."""
    problems, risks, names = [], [], []
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"syntax error on line {e.lineno}: {e.msg}"], [], []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in BANNED_CALLS:
            problems.append(f"uses {node.func.id}() which isn't allowed")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and (
                ".env" in node.value or re.search(r"(?i)api[_ ]?key", node.value)):
            problems.append("touches the .env file / API keys, which isn't allowed")
        if isinstance(node, ast.Attribute) and node.attr.endswith("_API_KEY"):
            problems.append("reads an API key directly, which isn't allowed")
    if not any(isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "KEYWORDS" for t in n.targets)
               for n in tree.body):
        problems.append("missing the module-level KEYWORDS list")

    for fn in [n for n in tree.body if isinstance(n, ast.FunctionDef)]:
        for dec in fn.decorator_list:
            if not (isinstance(dec, ast.Call) and getattr(dec.func, "id", "") == "tool"):
                continue
            if not (dec.args and isinstance(dec.args[0], ast.Constant)):
                problems.append(f"{fn.name}: tool name must be a plain string")
                continue
            name = dec.args[0].value
            names.append(name)
            if not name.startswith("custom_"):
                problems.append(f"tool name {name} must start with custom_")
            if name in tools.TOOLS and name not in replacing:
                problems.append(f"tool name {name} is already taken")
            has_confirm = any(k.arg == "confirm" and not (isinstance(k.value, ast.Constant) and k.value.value is None)
                              for k in dec.keywords)
            body = ast.get_source_segment(code, fn) or ""
            hits = sorted({m.group(0).strip("(.") for m in RISKY.finditer(body)})
            if hits and not has_confirm:
                problems.append(f"{name} does something risky ({', '.join(hits)}) without asking permission (confirm=)")
            elif hits:
                risks.append(f"{name} can {', '.join(hits)} - it will ask you first each time")
    if not names:
        problems.append("no @tool functions found")
    return list(dict.fromkeys(problems)), risks, names


def _generate(request: str, previous: str | None = None, feedback: str | None = None) -> dict:
    from skills.content import _gem
    prompt = API + f"\nUSER'S REQUEST: {request}\n"
    if previous:
        prompt += f"\nCURRENT CODE (modify it, keep what works, keep the module_name):\n{previous}\n"
    if feedback:
        prompt += f"\nFIX THESE PROBLEMS:\n{feedback}\n"
    out = None
    if config.GROQ_API_KEY:                     # Groq writes this in ~3 s; Gemini as the fallback
        from groq import Groq
        g = Groq(api_key=config.GROQ_API_KEY, timeout=60.0, max_retries=0)
        for model in config.GROQ_MODELS:
            try:
                kw = {"reasoning_effort": "medium"} if "gpt-oss" in model else {}
                r = g.chat.completions.create(model=model, messages=[{"role": "user", "content": prompt}],
                                              response_format={"type": "json_object"}, max_completion_tokens=6000,
                                              temperature=0.3, **kw)
                out = json.loads(r.choices[0].message.content)
                break
            except Exception as e:
                print(f"  [skill writer {model} failed: {type(e).__name__}: {str(e)[:100]}]")
    if out is None:
        out = _gem(prompt, json_mode=True)
    if isinstance(out, list):
        out = out[0]
    code = (out.get("code") or "").replace("\r\n", "\n").strip()
    code = re.sub(r"^```(?:python)?\s*\n|\n?```$", "", code).strip()
    m = re.match(r"^('''|\"\"\")(?=('''|\"\"\"|\s*(import|from|#)))", code)
    if m:                                        # the whole module came wrapped in an extra string quote
        q = m.group(1)
        code = code[3:]
        if code.rstrip().endswith(q) and code.count(q) % 2 == 1:
            code = code.rstrip()[:-3]
    if not code:
        raise RuntimeError("the AI returned no code")
    out["code"] = code.strip() + "\n"
    return out


# ---------------------------------------------------------------- loading
def _register(slug: str, mod, new_tools: list[str]):
    group = f"custom_{slug}"
    for name in new_tools:
        tools.TOOL_GROUPS[name] = group
    words = [w.lower() for w in getattr(mod, "KEYWORDS", []) if isinstance(w, str) and w.strip()]
    if words:
        tools.GROUP_KEYWORDS[group] = words
        tools._GROUP_RE[group] = re.compile(r"\b(" + "|".join(re.escape(w) for w in words) + r")", re.I)


def _unregister(slug: str):
    group = f"custom_{slug}"
    for name in [n for n, g in tools.TOOL_GROUPS.items() if g == group]:
        tools.TOOL_GROUPS.pop(name, None)
        tools.TOOLS.pop(name, None)
    tools.GROUP_KEYWORDS.pop(group, None)
    tools._GROUP_RE.pop(group, None)
    sys.modules.pop(f"skills.custom.{slug}", None)


def _load(slug: str):
    """Import one custom skill and register its tools. Raises on error (and leaves nothing half-registered)."""
    _unregister(slug)
    before = set(tools.TOOLS)
    try:
        mod = importlib.import_module(f"skills.custom.{slug}")
    except BaseException:
        for name in set(tools.TOOLS) - before:
            tools.TOOLS.pop(name, None)
        sys.modules.pop(f"skills.custom.{slug}", None)
        raise
    new = sorted(set(tools.TOOLS) - before)
    _register(slug, mod, new)
    return new


def load_all():
    """Called at startup: load every installed custom skill, skipping broken ones."""
    CUSTOM.mkdir(parents=True, exist_ok=True)
    (CUSTOM / "__init__.py").touch(exist_ok=True)
    for path in sorted(CUSTOM.glob("*.py")):
        if path.stem == "__init__":
            continue
        try:
            _load(path.stem)
        except BaseException as e:
            print(f"  [custom skill {path.stem} failed to load: {type(e).__name__}: {e}]")


# ---------------------------------------------------------------- write / review / install
def _review_and_install(slug: str, spec: dict, request: str, names: list[str], risks: list[str],
                        verb: str = "written") -> str:
    DRAFTS.mkdir(parents=True, exist_ok=True)
    draft = DRAFTS / f"{slug}.py"
    draft.write_text(spec["code"], encoding="utf-8")
    try:
        subprocess.Popen(["notepad.exe", str(draft)])
    except OSError:
        pass
    lines = spec["code"].count("\n")
    summary = (spec.get("summary") or "It does what you asked").strip().rstrip(".")
    spoken = (f"I've {verb} the new skill. {summary[0].upper() + summary[1:]}. "
              f"It's {lines} lines, open in Notepad for you to review."
              + (" Note: " + "; ".join(risks) + "." if risks else " It only reads information, nothing risky.")
              + " Shall I install it?")
    detail = f"Tools: {', '.join(names)}\nCode: {draft}"
    if not events.confirm(spoken, detail):
        return f"The user declined. The skill was NOT installed (draft kept at {draft}). Acknowledge briefly."

    target = CUSTOM / f"{slug}.py"
    backup = target.read_text(encoding="utf-8") if target.exists() else None
    CUSTOM.mkdir(parents=True, exist_ok=True)
    (CUSTOM / "__init__.py").touch(exist_ok=True)
    target.write_text(spec["code"], encoding="utf-8")
    try:
        loaded = _load(slug)
    except BaseException as e:
        err = "".join(traceback.format_exception_only(type(e), e)).strip()
        if backup is not None:                        # roll back to the version that worked
            target.write_text(backup, encoding="utf-8")
            try:
                _load(slug)
            except BaseException:
                pass
        else:
            target.unlink(missing_ok=True)
        return (f"Installing failed while loading the code: {err[:300]}. Nothing was changed. Tell the user and offer "
                f"to fix it with improve_skill (name '{slug}').")

    idx = _load_index()
    old = idx.get(slug, {})
    idx[slug] = {"summary": spec.get("summary", ""), "example": spec.get("example", ""), "tools": loaded,
                 "request": old.get("request", request), "changes": old.get("changes", []) + ([request] if old else []),
                 "created": old.get("created", dt.date.today().isoformat()), "updated": dt.date.today().isoformat()}
    _save_index(idx)
    return (f"Installed and active now: skill '{slug}' with tools {', '.join(loaded)}. "
            f"Tell the user it's ready and how to use it, e.g. \"{spec.get('example', '')}\".")


def _build(request: str, previous: str | None = None, slug: str | None = None, verb: str = "written") -> str:
    events.progress("Right away, sir. Writing the code now - this takes a few seconds.")
    feedback, spec, names, risks = None, None, [], []
    replacing = set(_load_index().get(slug, {}).get("tools", [])) if slug else set()
    for _ in range(3):
        spec = _generate(request, previous, feedback)
        s = slug or _slug(spec.get("module_name"))
        if not slug and (CUSTOM / f"{s}.py").exists():
            s = f"{s}_{dt.datetime.now():%H%M%S}"
        problems, risks, names = _check(spec["code"], s, replacing)
        if not problems:
            slug = s
            break
        feedback = "\n".join(f"- {p}" for p in problems)
    else:
        return f"I couldn't produce safe, working code for that after three tries ({feedback.strip()}). Nothing installed."
    return _review_and_install(slug, spec, request, names, risks, verb)


@tool("learn_new_skill",
      "Give JARVIS a brand-new ability by writing and installing a new skill (Python code) - use when the user says "
      "'learn how to...', 'teach yourself to...', 'add a skill that...', or asks for something no existing tool can do "
      "and wants JARVIS to be able to do it from now on. The user reviews the code and approves before it's installed. "
      "(Not for teaching the USER a subject - that's start_course.)",
      {"request": {"type": "string", "description": "What the new skill should do, in detail, in the user's words"}},
      ["request"])
def learn_new_skill(request: str):
    return _build(request)


@tool("improve_skill", "Change, fix or extend one of JARVIS's self-written custom skills.",
      {"name": {"type": "string", "description": "The custom skill's name (see list_custom_skills)"},
       "change": {"type": "string", "description": "What to change or the error to fix"}}, ["name", "change"])
def improve_skill(name: str, change: str):
    slug = _match(name)
    if not slug:
        return f"No custom skill called {name}. {list_custom_skills()}"
    code = (CUSTOM / f"{slug}.py").read_text(encoding="utf-8")
    original = _load_index().get(slug, {}).get("request", "")
    return _build(f"{original}\nREQUESTED CHANGE: {change}", previous=code, slug=slug, verb="updated")


@tool("list_custom_skills", "List the skills JARVIS has written for himself.")
def list_custom_skills():
    idx = _load_index()
    live = {p.stem for p in CUSTOM.glob("*.py") if p.stem != "__init__"}
    if not live:
        return "No self-written skills yet. Say 'learn how to ...' to teach me one."
    return "Read these to the user briefly:\n" + "\n".join(f"- {s}: {idx.get(s, {}).get('summary', '(no description)')} "
                     f"(e.g. \"{idx.get(s, {}).get('example', '')}\")" for s in sorted(live))


def _match(name: str) -> str | None:
    live = [p.stem for p in CUSTOM.glob("*.py") if p.stem != "__init__"]
    want = _slug(name)
    for s in live:
        if s == want:
            return s
    for s in live:
        if want in s or s in want or name.lower() in _load_index().get(s, {}).get("summary", "").lower():
            return s
    return None


@tool("remove_custom_skill", "Uninstall one of JARVIS's self-written skills.", {"name": {"type": "string"}}, ["name"],
      confirm=lambda name: f"uninstall the custom skill '{name}'")
def remove_custom_skill(name: str):
    slug = _match(name)
    if not slug:
        return f"No custom skill called {name}."
    _unregister(slug)
    DRAFTS.mkdir(parents=True, exist_ok=True)
    src = CUSTOM / f"{slug}.py"
    (DRAFTS / f"{slug}.removed.py").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    src.unlink()
    idx = _load_index()
    idx.pop(slug, None)
    _save_index(idx)
    return f"Removed the '{slug}' skill (a copy of the code is kept in data/custom_skills)."
