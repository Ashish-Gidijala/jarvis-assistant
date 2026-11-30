"""Volume, brightness, media, power, screenshots, keyboard, system status, PowerShell."""
import datetime
import os
import subprocess
import time
from pathlib import Path

import psutil

from core.tools import tool

NO_WINDOW = 0x08000000
SCREENSHOTS = Path.home() / "Pictures" / "JARVIS"


# ---------------------------------------------------------------- audio
def _endpoint():
    import comtypes
    from pycaw.pycaw import AudioUtilities
    comtypes.CoInitialize()
    return AudioUtilities.GetSpeakers().EndpointVolume


def _vol_msg(level=None, change=None, mute=None):
    if mute is True:
        return "I'll mute the sound."
    if mute is False:
        return "I'll unmute the sound."
    if level is not None:
        return f"I'll set the volume to {int(level)} percent."
    if change is not None:
        return f"I'll turn the volume {'up' if change > 0 else 'down'} by {abs(int(change))} percent."
    return "I'll adjust the volume."


@tool("set_volume", "Set, raise, lower, mute or unmute the system volume.",
      {"level": {"type": "number", "description": "Absolute volume 0-100"},
       "change": {"type": "number", "description": "Relative change, e.g. 10 or -20"},
       "mute": {"type": "boolean", "description": "true to mute, false to unmute"}},
      confirm=_vol_msg)
def set_volume(level=None, change=None, mute=None):
    v = _endpoint()
    if mute is not None:
        v.SetMute(1 if mute else 0, None)
        return "Muted." if mute else "Unmuted."
    cur = v.GetMasterVolumeLevelScalar() * 100
    new = level if level is not None else cur + (change or 0)
    new = max(0, min(100, new))
    v.SetMute(0, None)
    v.SetMasterVolumeLevelScalar(new / 100, None)
    return f"Volume set to {round(new)}%."


@tool("get_volume", "Get the current system volume level.")
def get_volume():
    v = _endpoint()
    return f"Volume is {round(v.GetMasterVolumeLevelScalar() * 100)}%{' (muted)' if v.GetMute() else ''}."


# ---------------------------------------------------------------- display
@tool("set_brightness", "Set or change the laptop screen brightness.",
      {"level": {"type": "number", "description": "Absolute 0-100"},
       "change": {"type": "number", "description": "Relative change, e.g. 20 or -10"}},
      confirm=lambda level=None, change=None: (
          f"I'll set the brightness to {int(level)} percent." if level is not None
          else f"I'll turn the brightness {'up' if (change or 0) > 0 else 'down'} by {abs(int(change or 0))} percent."))
def set_brightness(level=None, change=None):
    import screen_brightness_control as sbc
    cur = sbc.get_brightness(display=0)[0]
    new = max(5, min(100, level if level is not None else cur + (change or 0)))
    sbc.set_brightness(new, display=0)
    return f"Brightness set to {round(new)}%."


# ---------------------------------------------------------------- media
@tool("media_control", "Control music/video playback (works with Spotify, YouTube in browser, etc.).",
      {"action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop"]}}, ["action"],
      confirm=lambda action: {"play_pause": "I'll play or pause the media.", "next": "I'll skip to the next track.",
                              "previous": "I'll go back to the previous track.", "stop": "I'll stop playback."}[action])
def media_control(action: str):
    import pyautogui
    key = {"play_pause": "playpause", "next": "nexttrack", "previous": "prevtrack", "stop": "stop"}[action]
    pyautogui.press(key)
    return f"Sent {action.replace('_', '/')}."


# ---------------------------------------------------------------- power
@tool("power_action", "Lock, sleep, shut down or restart the laptop, or cancel a pending shutdown.",
      {"action": {"type": "string", "enum": ["lock", "sleep", "shutdown", "restart", "cancel_shutdown"]},
       "delay_minutes": {"type": "number", "description": "For shutdown/restart: minutes to wait (default 1)"}},
      ["action"],
      confirm=lambda action, delay_minutes=1: {
          "lock": None,                       # harmless - just happens
          "cancel_shutdown": None,
          "sleep": "I'll put the laptop to sleep.",
          "shutdown": f"I'll shut down the laptop in {delay_minutes:g} minute{'s' if delay_minutes != 1 else ''}. Save your work first.",
          "restart": f"I'll restart the laptop in {delay_minutes:g} minute{'s' if delay_minutes != 1 else ''}. Save your work first."}[action])
def power_action(action: str, delay_minutes: float = 1):
    secs = str(max(0, int(delay_minutes * 60)))
    if action == "lock":
        subprocess.run("rundll32.exe user32.dll,LockWorkStation")
        return "Locked."
    if action == "sleep":
        subprocess.Popen("rundll32.exe powrprof.dll,SetSuspendState 0,1,0")
        return "Going to sleep."
    if action == "shutdown":
        subprocess.run(["shutdown", "/s", "/t", secs], creationflags=NO_WINDOW)
        return f"Shutdown scheduled in {delay_minutes:g} min. Say 'cancel shutdown' to stop it."
    if action == "restart":
        subprocess.run(["shutdown", "/r", "/t", secs], creationflags=NO_WINDOW)
        return f"Restart scheduled in {delay_minutes:g} min."
    subprocess.run(["shutdown", "/a"], creationflags=NO_WINDOW)
    return "Pending shutdown cancelled."


# ---------------------------------------------------------------- screen / keyboard
@tool("take_screenshot", "Take a screenshot and save it to Pictures\\JARVIS.", confirm="I'll take a screenshot.")
def take_screenshot():
    from PIL import ImageGrab
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    path = SCREENSHOTS / f"screenshot_{datetime.datetime.now():%Y%m%d_%H%M%S}.png"
    ImageGrab.grab(all_screens=True).save(path)
    return f"Saved to {path}"


@tool("type_text", "Type text into whatever window is currently focused.",
      {"text": {"type": "string"}}, ["text"],
      confirm=lambda text: (f"I'll type that text into the active window.", f"Text: {text}"))
def type_text(text: str):
    import pyautogui
    import pyperclip
    time.sleep(0.5)
    old = pyperclip.paste()
    pyperclip.copy(text)                 # paste handles any characters, unlike simulated typing
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.3)
    pyperclip.copy(old)
    return "Typed."


@tool("press_keys", "Press a keyboard shortcut in the focused window, e.g. 'ctrl+s', 'alt+tab', 'win+d', 'enter'.",
      {"keys": {"type": "string"}}, ["keys"],
      confirm=lambda keys: f"I'll press {keys.replace('+', ' plus ')}.")
def press_keys(keys: str):
    import pyautogui
    parts = [k.strip().lower().replace("windows", "win") for k in keys.split("+")]
    pyautogui.hotkey(*parts)
    return f"Pressed {keys}."


# ---------------------------------------------------------------- status
def _gpu_temp():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu,utilization.gpu", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=3, creationflags=NO_WINDOW).stdout.strip()
        t, u = [x.strip() for x in out.split(",")]
        return f"GPU {t}°C at {u}% load"
    except Exception:
        return None


@tool("system_status", "Report laptop health: battery, CPU, memory, disk space, GPU temperature, uptime.")
def system_status():
    parts = []
    b = psutil.sensors_battery()
    if b:
        mins = b.secsleft // 60 if b.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN) else None
        parts.append(f"Battery {b.percent:.0f}% ({'charging' if b.power_plugged else 'on battery'}"
                     + (f", about {mins // 60}h {mins % 60}m left" if mins and not b.power_plugged else "") + ")")
    parts.append(f"CPU {psutil.cpu_percent(interval=0.5):.0f}%")
    m = psutil.virtual_memory()
    parts.append(f"RAM {m.percent:.0f}% used ({m.available / 2**30:.1f} GB free)")
    d = psutil.disk_usage("C:\\")
    parts.append(f"C: drive {d.free / 2**30:.0f} GB free of {d.total / 2**30:.0f} GB")
    g = _gpu_temp()
    if g:
        parts.append(g)
    up = datetime.timedelta(seconds=int(time.time() - psutil.boot_time()))
    parts.append(f"uptime {up.days}d {up.seconds // 3600}h {(up.seconds // 60) % 60}m")
    return "; ".join(parts)


@tool("top_processes", "List the programs using the most CPU or memory right now.",
      {"by": {"type": "string", "enum": ["cpu", "memory"]}})
def top_processes(by: str = "memory"):
    procs = list(psutil.process_iter(["name", "memory_info"]))
    if by == "cpu":
        for p in procs:
            try:
                p.cpu_percent(None)
            except psutil.Error:
                pass
        time.sleep(0.7)
        rows = []
        for p in procs:
            try:
                rows.append((p.cpu_percent(None) / psutil.cpu_count(), p.info["name"]))
            except psutil.Error:
                pass
        rows.sort(reverse=True)
        return "; ".join(f"{n} {c:.0f}% CPU" for c, n in rows[:8])
    agg: dict[str, float] = {}
    for p in procs:
        if p.info["memory_info"]:
            agg[p.info["name"]] = agg.get(p.info["name"], 0) + p.info["memory_info"].rss
    top = sorted(agg.items(), key=lambda x: -x[1])[:8]
    return "; ".join(f"{n} {v / 2**20:.0f} MB" for n, v in top)


# ---------------------------------------------------------------- anything else
@tool("run_powershell",
      "Run a PowerShell command for any task no other tool covers (e.g. Wi-Fi info, Bluetooth, "
      "installed programs, network, settings). Use carefully; prefer read-only commands.",
      {"command": {"type": "string", "description": "The PowerShell command"},
       "purpose": {"type": "string", "description": "Plain-English description of what it does, spoken to the user"}},
      ["command", "purpose"],
      confirm=lambda command, purpose="run a system command": (
          f"I'll {purpose[:1].lower() + purpose[1:].rstrip('.')}.", f"Command: {command}"))
def run_powershell(command: str, purpose: str = ""):
    r = subprocess.run(["powershell", "-NoProfile", "-Command", command],
                       capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    return (out or "(no output)") + (f"\nErrors: {err[:800]}" if err else "")
