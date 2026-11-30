"""Computer control for ANY app: JARVIS looks at the screen (Gemini vision), decides the next mouse/keyboard
action, does it, and repeats until the task is done.

Permission: the task is approved once up front; any risky step (send, delete, submit, pay, passwords...)
asks again. Safety stop: slam the mouse into any screen corner (pyautogui failsafe) to abort instantly.
"""
import io
import json
import time

import config
from core.events import confirm, progress
from core.tools import tool

MAX_STEPS = 18
PROMPT = """You are controlling a Windows 11 computer to accomplish this task for the user:
TASK: {goal}

Steps done so far:
{history}

Look at the current screenshot and choose the SINGLE next action. Coordinates are normalised 0-1000
(x from left, y from top) pointing at the exact centre of the target.
Reply with JSON only:
{{"thought": "short reasoning", "action": "click|double_click|right_click|type|hotkey|press|scroll|open_app|wait|done|fail",
  "x": 0-1000, "y": 0-1000, "text": "text to type / app name to open", "keys": "e.g. ctrl+s or enter",
  "amount": scroll clicks (+ up, - down),
  "risky": true if this step sends, posts, deletes, submits, pays, purchases, installs, changes passwords or
           security settings, or can't easily be undone,
  "summary": "when done/fail: what was achieved or what blocked you"}}
Rules: prefer keyboard shortcuts when reliable; to open an app use open_app; after typing in a search box you
usually need press 'enter'; never enter passwords or payment details; if a login or CAPTCHA blocks you, fail and say so."""


def _screenshot() -> tuple[bytes, tuple[int, int]]:
    from PIL import ImageGrab
    img = ImageGrab.grab()
    size = img.size
    img.thumbnail((1366, 1366))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=80)
    return buf.getvalue(), size


def _decide(goal: str, history: list[str], shot: bytes) -> dict:
    from google.genai import types
    from skills.study import _client
    last = None
    client = _client()          # keep a reference - a temporary client is closed before the request finishes
    for model in config.GEMINI_VISION_MODELS:
        try:
            r = client.models.generate_content(
                model=model, contents=[types.Part.from_bytes(data=shot, mime_type="image/jpeg"),
                                       PROMPT.format(goal=goal, history="\n".join(history) or "(none yet)")],
                config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.1))
            return json.loads(r.text)
        except Exception as e:
            last = e
    raise RuntimeError(f"Vision model unavailable: {last}")


def _do(a: dict):
    import pyautogui
    import pyperclip
    pyautogui.FAILSAFE = True                       # mouse into a corner = emergency stop
    W, H = pyautogui.size()
    x = int(a.get("x", 500) / 1000 * W)
    y = int(a.get("y", 500) / 1000 * H)
    act = a["action"]
    if act in ("click", "double_click", "right_click"):
        pyautogui.moveTo(x, y, duration=0.25)
        {"click": pyautogui.click, "double_click": pyautogui.doubleClick, "right_click": pyautogui.rightClick}[act]()
    elif act == "type":
        old = pyperclip.paste()
        pyperclip.copy(a.get("text", ""))
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.2)
        pyperclip.copy(old)
    elif act in ("hotkey", "press"):
        keys = [k.strip().lower().replace("windows", "win") for k in str(a.get("keys", "")).split("+") if k.strip()]
        pyautogui.hotkey(*keys) if len(keys) > 1 else pyautogui.press(keys[0])
    elif act == "scroll":
        pyautogui.moveTo(x, y, duration=0.15)
        pyautogui.scroll(int(a.get("amount", -5)) * 120)
    elif act == "open_app":
        from skills.apps import open_app
        open_app(a.get("text", ""))
        time.sleep(2.5)
    elif act == "wait":
        time.sleep(2)


@tool("computer_task",
      "Operate ANY desktop app by looking at the screen and using mouse/keyboard - for tasks no specific tool covers, "
      "e.g. 'in Excel, make row 1 bold', 'change the wallpaper', 'rename these files in Explorer', 'export this as PDF'. "
      "For websites prefer the browser_* tools.",
      {"goal": {"type": "string", "description": "The task, described completely"}}, ["goal"],
      confirm=lambda goal: (f"I'll take control of the mouse and keyboard to: {goal}. I'll ask again before anything "
                            "risky. Move the mouse to a screen corner to stop me instantly.", f"Task: {goal}"))
def computer_task(goal: str):
    import pyautogui
    history: list[str] = []
    progress("Taking the controls, sir.")
    try:
        for step in range(1, MAX_STEPS + 1):
            shot, _ = _screenshot()
            a = _decide(goal, history, shot)
            act = a.get("action", "fail")
            print(f"  [computer step {step}] {act}: {a.get('thought', '')[:100]}")
            if act == "done":
                return f"Task complete: {a.get('summary', '')} ({step - 1} actions)."
            if act == "fail":
                return f"I couldn't finish: {a.get('summary', a.get('thought', ''))}"
            if a.get("risky") and not confirm(f"Next step: {a.get('thought', act)}. This one matters. Shall I go ahead?",
                                              json.dumps(a, ensure_ascii=False)):
                return f"Stopped before a risky step, as you asked. Done so far: {'; '.join(history) or 'nothing'}."
            _do(a)
            history.append(f"{step}. {act} {a.get('text') or a.get('keys') or ''} - {a.get('thought', '')[:80]}")
            time.sleep(1.2)
        return f"I ran out of steps. Done so far: {'; '.join(history[-5:])}"
    except pyautogui.FailSafeException:
        return "Emergency stop - you moved the mouse to a corner. I've let go of the controls."
