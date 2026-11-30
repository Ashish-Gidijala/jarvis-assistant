"""Open / close applications and websites."""
import difflib
import json
import os
import subprocess
import time
import urllib.parse
import webbrowser

import psutil

from core.tools import tool

NO_WINDOW = 0x08000000

ALIASES = {
    "chrome": "google chrome", "google": "google chrome", "edge": "microsoft edge",
    "vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code",
    "word": "word", "excel": "excel", "powerpoint": "powerpoint", "outlook": "outlook",
    "explorer": "file explorer", "files": "file explorer", "cmd": "command prompt",
    "store": "microsoft store", "camera app": "camera",
}
BUILTIN = {
    "task manager": "taskmgr", "notepad": "notepad", "calculator": "calc",
    "command prompt": "cmd", "paint": "mspaint", "control panel": "control",
    "file explorer": "explorer", "settings": "ms-settings:", "powershell": "powershell",
}
PROCESS_NAMES = {
    "google chrome": ["chrome"], "chrome": ["chrome"], "microsoft edge": ["msedge"], "edge": ["msedge"],
    "visual studio code": ["code"], "vs code": ["code"], "word": ["winword"], "excel": ["excel"],
    "powerpoint": ["powerpnt"], "outlook": ["outlook", "olk"], "spotify": ["spotify"],
    "notepad": ["notepad"], "calculator": ["calculatorapp", "calc"], "whatsapp": ["whatsapp"],
    "discord": ["discord"], "telegram": ["telegram"], "vlc": ["vlc"], "firefox": ["firefox"],
    "task manager": ["taskmgr"], "teams": ["ms-teams", "teams"], "zoom": ["zoom"],
}
PROTECTED = {"explorer", "svchost", "csrss", "winlogon", "lsass", "services", "system", "smss",
             "wininit", "dwm", "python", "pythonw", "fontdrvhost", "registry"}

_apps: list[dict] | None = None


def _start_apps() -> list[dict]:
    global _apps
    if _apps is None:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-StartApps | ConvertTo-Json -Compress"],
            capture_output=True, text=True, creationflags=NO_WINDOW,
        ).stdout
        try:
            data = json.loads(out)
            _apps = data if isinstance(data, list) else [data]
        except json.JSONDecodeError:
            _apps = []
    return _apps


def _find_app(name: str) -> dict | None:
    n = ALIASES.get(name.lower().strip(), name.lower().strip())
    apps = _start_apps()
    names = [a["Name"].lower() for a in apps]
    for test in (lambda x: x == n, lambda x: x.startswith(n), lambda x: n in x):
        for a, low in zip(apps, names):
            if test(low):
                return a
    close = difflib.get_close_matches(n, names, n=1, cutoff=0.6)
    return apps[names.index(close[0])] if close else None


@tool("open_app", "Open/launch an application installed on the laptop, e.g. Chrome, Spotify, VS Code, Calculator.",
      {"name": {"type": "string", "description": "App name as the user said it"}}, ["name"],
      confirm=lambda name: f"I'll open {name}.")
def open_app(name: str):
    low = ALIASES.get(name.lower().strip(), name.lower().strip())
    app = _find_app(name)
    if app:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app['AppID']}"])
        return f"Opened {app['Name']}."
    if low in BUILTIN:
        os.startfile(BUILTIN[low]) if BUILTIN[low].endswith(":") else subprocess.Popen(BUILTIN[low], shell=True)
        return f"Opened {name}."
    return f"Could not find an installed app called '{name}'."


def _matching_procs(name: str):
    low = name.lower().strip()
    targets = PROCESS_NAMES.get(low) or PROCESS_NAMES.get(ALIASES.get(low, "")) or [low.replace(" ", "")]
    found = []
    for p in psutil.process_iter(["name", "pid"]):
        pname = (p.info["name"] or "").lower().removesuffix(".exe")
        if pname in PROTECTED:
            continue
        if any(pname == t or pname.startswith(t) for t in targets):
            found.append(p)
    return found


@tool("close_app", "Close a running application (asks it to close gracefully so unsaved work prompts appear).",
      {"name": {"type": "string"}}, ["name"],
      confirm=lambda name: f"I'll close {name}. Any unsaved work there may prompt you.")
def close_app(name: str):
    procs = _matching_procs(name)
    if not procs:
        return f"{name} doesn't appear to be running."
    exe_names = sorted({p.info["name"] for p in procs})
    for exe in exe_names:
        subprocess.run(["taskkill", "/IM", exe], capture_output=True, creationflags=NO_WINDOW)
    time.sleep(2)
    still = _matching_procs(name)
    if still:
        return (f"Asked {name} to close, but {len(still)} process(es) are still running "
                f"(it may be waiting on a save prompt, or runs in the background).")
    return f"Closed {name}."


@tool("list_running_apps", "List the applications that currently have open windows.")
def list_running_apps():
    import pygetwindow as gw
    titles = sorted({t for t in gw.getAllTitles() if t.strip()})
    return "Open windows: " + "; ".join(titles[:40])


@tool("open_website", "Open a website or run a Google/YouTube search in the default browser.",
      {"target": {"type": "string", "description": "A URL/domain (e.g. youtube.com) or search words"},
       "site": {"type": "string", "enum": ["web", "youtube"], "description": "Where to search if target is not a URL"}},
      ["target"],
      confirm=lambda target, site="web": f"I'll open {target}" + (" on YouTube." if site == "youtube" else " in your browser."))
def open_website(target: str, site: str = "web"):
    import config
    if config.BROWSER_CONTROL:          # open in JARVIS's Chrome window so follow-ups (search, click) work
        from skills.browser import browser_open, SEARCH_URLS
        if site == "youtube" and not ("." in target and " " not in target):
            url = SEARCH_URLS["youtube"].format(q=urllib.parse.quote_plus(target))
            return browser_open(url)
        return browser_open(target)
    t = target.strip()
    if " " not in t and "." in t:
        url = t if t.startswith("http") else "https://" + t
    elif site == "youtube":
        url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(t)
    else:
        url = "https://www.google.com/search?q=" + urllib.parse.quote_plus(t)
    webbrowser.open(url)
    return f"Opened {url}"
