"""Window layouts + notifications for protocols: save/restore where every app sits, snap apps into positions
('Chrome left, VS Code right'), minimise everything, and mute/unmute notification banners."""
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import subprocess
import time
import winreg

import psutil

import config
from core.tools import tool

LAYOUTS = config.ROOT / "data" / "window_layouts.json"
u32 = ctypes.windll.user32
dwm = ctypes.windll.dwmapi
OWN_PREFIX = ("J.A.R.V.I.S", "F.R.I.D.A.Y")
SKIP_TITLES = {"Program Manager", "Windows Input Experience", "Settings", "Microsoft Text Input Application",
               "NVIDIA GeForce Overlay", "Task Switching", "Start", "Search", "Task View"}
SKIP_APPS = {"textinputhost.exe", "shellexperiencehost.exe", "searchhost.exe", "startmenuexperiencehost.exe",
             "lockapp.exe", "systemsettings.exe", "nvidia overlay.exe", "python.exe", "pythonw.exe",
             "msedgewebview2.exe"}
ALIASES = {"vs code": "code", "vscode": "code", "visual studio code": "code", "chrome": "chrome", "google chrome": "chrome",
           "edge": "msedge", "terminal": "windowsterminal", "powershell": "windowsterminal", "cmd": "windowsterminal",
           "file explorer": "explorer", "explorer": "explorer", "files": "explorer", "word": "winword", "excel": "excel",
           "powerpoint": "powerpnt", "notepad": "notepad", "spotify": "spotify", "whatsapp": "whatsapp",
           "discord": "discord", "teams": "teams", "outlook": "outlook", "pycharm": "pycharm64", "cursor": "cursor"}


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [("length", wt.UINT), ("flags", wt.UINT), ("showCmd", wt.UINT), ("ptMinPosition", wt.POINT),
                ("ptMaxPosition", wt.POINT), ("rcNormalPosition", wt.RECT)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


# ---------------------------------------------------------------- window helpers
def _title(hwnd) -> str:
    n = u32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    u32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _proc(hwnd) -> tuple[str, str]:
    pid = wt.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        p = psutil.Process(pid.value)
        return p.name(), p.exe()
    except Exception:
        return "?", ""


def _cloaked(hwnd) -> bool:
    v = ctypes.c_int(0)
    dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(v), ctypes.sizeof(v))     # DWMWA_CLOAKED
    return bool(v.value)


def windows() -> list[dict]:
    """Real, visible app windows, top of the z-order first."""
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if not u32.IsWindowVisible(hwnd) or _cloaked(hwnd) or u32.GetWindow(hwnd, 4):     # GW_OWNER = owned popup
            return True
        ex = u32.GetWindowLongW(hwnd, -20)
        if ex & 0x80 and not ex & 0x40000:                                              # tool window
            return True
        title = _title(hwnd)
        if not title or title in SKIP_TITLES or title.startswith(OWN_PREFIX):
            return True
        name, exe = _proc(hwnd)
        if name.lower() in SKIP_APPS:
            return True
        out.append({"hwnd": hwnd, "title": title, "app": name, "exe": exe})
        return True

    u32.EnumWindows(cb, 0)
    return out


def _placement(hwnd) -> WINDOWPLACEMENT:
    wp = WINDOWPLACEMENT()
    wp.length = ctypes.sizeof(wp)
    u32.GetWindowPlacement(hwnd, ctypes.byref(wp))
    return wp


def _border(hwnd) -> tuple[int, int, int, int]:
    """Invisible resize borders (Win10/11) so snapped windows sit flush."""
    r, f = wt.RECT(), wt.RECT()
    u32.GetWindowRect(hwnd, ctypes.byref(r))
    if dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(f), ctypes.sizeof(f)) != 0:        # EXTENDED_FRAME_BOUNDS
        return 0, 0, 0, 0
    return f.left - r.left, f.top - r.top, r.right - f.right, r.bottom - f.bottom


def _work_area(hwnd=None) -> tuple[int, int, int, int]:
    mon = u32.MonitorFromWindow(hwnd, 2) if hwnd else u32.MonitorFromPoint(wt.POINT(0, 0), 1)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    u32.GetMonitorInfoW(mon, ctypes.byref(mi))
    w = mi.rcWork
    return w.left, w.top, w.right, w.bottom


def _move(hwnd, x, y, w, h):
    wp = _placement(hwnd)
    if wp.showCmd in (2, 3):                                                          # minimised / maximised
        u32.ShowWindow(hwnd, 9)                                                       # SW_RESTORE
        time.sleep(0.25)                                                              # let the restore animation end
    bl, bt, br, bb = _border(hwnd)
    ox, oy, ow, oh = x - bl, y - bt, w + bl + br, h + bt + bb          # outer rect incl. invisible borders
    for _ in range(8):              # Windows sometimes adjusts the size (snap state, app limits): measure + correct
        u32.SetWindowPos(hwnd, 0, ox, oy, ow, oh, 0x0004 | 0x0040)   # NOZORDER|SHOWWINDOW
        time.sleep(0.12)
        f = wt.RECT()
        dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(f), ctypes.sizeof(f))
        el, et, er, eb = f.left - x, f.top - y, f.right - (x + w), f.bottom - (y + h)
        if max(abs(el), abs(et), abs(er), abs(eb)) <= 2:
            break
        ox, oy, ow, oh = ox - el, oy - et, ow - (er - el), oh - (eb - et)


def _key(name: str) -> str:
    n = name.lower().strip().removesuffix(".exe")
    return ALIASES.get(n, n)


def find_window(app: str, wins: list | None = None, used: set | None = None) -> dict | None:
    k = _key(app)
    used = used or set()
    wins = wins if wins is not None else windows()
    for test in (lambda w: w["app"].lower().removesuffix(".exe") == k,
                 lambda w: k in w["app"].lower(),
                 lambda w: k in w["title"].lower() or app.lower() in w["title"].lower()):
        for w in wins:
            if w["hwnd"] not in used and test(w):
                return w
    return None


def _launch(app: str, exe: str = "") -> bool:
    if exe and os.path.exists(exe) and "windowsapps" not in exe.lower() and "applicationframehost" not in exe.lower():
        subprocess.Popen([exe], creationflags=0x00000008)                              # DETACHED_PROCESS
        return True
    try:
        from skills.apps import open_app
        return "couldn't" not in str(open_app(app)).lower()
    except Exception:
        return False


def _wait_for(app: str, used: set, timeout: float = 12) -> dict | None:
    end = time.time() + timeout
    while time.time() < end:
        w = find_window(app, used=used)
        if w:
            time.sleep(0.6)                                                           # let it finish drawing
            return w
        time.sleep(0.5)
    return None


POSITIONS = {   # fraction of the work area: x, y, w, h
    "left": (0, 0, .5, 1), "right": (.5, 0, .5, 1), "top": (0, 0, 1, .5), "bottom": (0, .5, 1, .5),
    "top-left": (0, 0, .5, .5), "top-right": (.5, 0, .5, .5), "bottom-left": (0, .5, .5, .5),
    "bottom-right": (.5, .5, .5, .5), "left-third": (0, 0, 1 / 3, 1), "center-third": (1 / 3, 0, 1 / 3, 1),
    "right-third": (2 / 3, 0, 1 / 3, 1), "left-two-thirds": (0, 0, 2 / 3, 1), "right-two-thirds": (1 / 3, 0, 2 / 3, 1),
    "center": (.15, .1, .7, .8),
}


def _norm_pos(p: str) -> str:
    p = p.lower().strip().replace(" ", "-").replace("_", "-").replace("centre", "center")
    p = {"left-half": "left", "right-half": "right", "full": "maximize", "fullscreen": "maximize",
         "full-screen": "maximize", "maximise": "maximize", "max": "maximize", "minimise": "minimize",
         "middle": "center", "top-half": "top", "bottom-half": "bottom", "upper-left": "top-left",
         "upper-right": "top-right", "lower-left": "bottom-left", "lower-right": "bottom-right"}.get(p, p)
    return p


def arrange(items: list[dict]) -> str:
    used, done, missing = set(), [], []
    for it in items:
        app, pos = str(it.get("app", "")), _norm_pos(str(it.get("position", "maximize")))
        if pos not in POSITIONS and pos not in ("maximize", "minimize"):
            missing.append(f"{app} (unknown position '{pos}')")
            continue
        w = find_window(app, used=used)
        if not w:
            if _launch(app):
                w = _wait_for(app, used)
        if not w:
            missing.append(app)
            continue
        used.add(w["hwnd"])
        if pos == "maximize":
            u32.ShowWindow(w["hwnd"], 3)
        elif pos == "minimize":
            u32.ShowWindow(w["hwnd"], 6)
        else:
            l, t, r, b = _work_area(w["hwnd"])
            fx, fy, fw, fh = POSITIONS[pos]
            W, H = r - l, b - t
            _move(w["hwnd"], int(l + fx * W), int(t + fy * H), int(fw * W), int(fh * H))
        done.append(f"{w['app'].removesuffix('.exe')} {pos}")
    msg = ("Arranged: " + ", ".join(done) + ".") if done else "Nothing arranged."
    return msg + (f" Couldn't find or open: {', '.join(missing)}." if missing else "")


def _layouts() -> dict:
    try:
        return json.loads(LAYOUTS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_layout(name: str) -> str:
    entries = []
    for w in windows()[:14]:
        wp = _placement(w["hwnd"])
        if wp.showCmd == 2:                                    # minimised windows aren't part of the layout
            continue
        r = wp.rcNormalPosition
        f = wt.RECT()                                          # the visible frame (what you actually see)
        dwm.DwmGetWindowAttribute(w["hwnd"], 9, ctypes.byref(f), ctypes.sizeof(f))
        entries.append({"app": w["app"], "exe": w["exe"], "title": w["title"][:120],
                        "rect": [r.left, r.top, r.right, r.bottom], "frame": [f.left, f.top, f.right, f.bottom],
                        "max": wp.showCmd == 3})
    if not entries:
        return "There are no open windows to save."
    entries.reverse()                                         # restore bottom-most first, so the top one ends on top
    d = _layouts()
    d[name.lower().strip()] = {"saved": time.strftime("%Y-%m-%d %H:%M"), "windows": entries}
    LAYOUTS.parent.mkdir(exist_ok=True)
    LAYOUTS.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    apps = sorted({e["app"].removesuffix(".exe") for e in entries})
    return f"Saved the '{name}' layout: {len(entries)} windows ({', '.join(apps)})."


def restore_layout(name: str) -> str:
    d = _layouts()
    key = name.lower().strip()
    lay = d.get(key) or next((v for k, v in d.items() if key in k or k in key), None)
    if not lay:
        return f"No layout called '{name}'. Saved layouts: {', '.join(d) or 'none'}."
    used, placed, missing = set(), [], []
    wins = windows()
    for e in lay["windows"]:
        # prefer the window whose title matches best, then any window of that app
        cands = [w for w in wins if w["hwnd"] not in used and w["app"].lower() == e["app"].lower()]
        w = next((c for c in cands if c["title"] == e["title"]), None) or (cands[0] if cands else None)
        if not w and _launch(e["app"].removesuffix(".exe"), e["exe"]):
            w = _wait_for(e["app"].removesuffix(".exe"), used)
            wins = windows()
        if not w:
            missing.append(e["app"].removesuffix(".exe"))
            continue
        used.add(w["hwnd"])
        if e["max"]:
            u32.ShowWindow(w["hwnd"], 3)                                         # SW_MAXIMIZE
        elif e.get("frame"):
            l, t, r, b = e["frame"]
            _move(w["hwnd"], l, t, r - l, b - t)                                 # self-correcting placement
        else:                                                                    # layouts saved by older versions
            wp = _placement(w["hwnd"])
            wp.rcNormalPosition, wp.showCmd, wp.flags = wt.RECT(*e["rect"]), 1, 0
            u32.SetWindowPlacement(w["hwnd"], ctypes.byref(wp))
        u32.SetWindowPos(w["hwnd"], 0, 0, 0, 0, 0, 0x0001 | 0x0002)            # bring to top, keep size/pos
        placed.append(w["app"].removesuffix(".exe"))
    msg = f"Restored the '{key}' layout ({len(placed)} windows)."
    return msg + (f" Couldn't open: {', '.join(sorted(set(missing)))}." if missing else "")


def minimize_all() -> str:
    n = 0
    for w in windows():
        u32.ShowWindow(w["hwnd"], 6)                                            # SW_MINIMIZE
        n += 1
    return f"Minimised {n} windows."


# ---------------------------------------------------------------- notifications
NOTIF_KEY = r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings"


def notifications_muted() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, NOTIF_KEY) as k:
            return winreg.QueryValueEx(k, "NOC_GLOBAL_SETTING_TOASTS_ENABLED")[0] == 0
    except OSError:
        return False


def set_notifications(muted: bool) -> str:
    """Mute/unmute notification banners (the master switch in Settings > System > Notifications)."""
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, NOTIF_KEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "NOC_GLOBAL_SETTING_TOASTS_ENABLED", 0, winreg.REG_DWORD, 0 if muted else 1)
    ok = notifications_muted() == muted
    if not ok:
        return "I couldn't change the notification setting."
    return ("Notifications muted - no banners until you turn them back on." if muted else "Notifications are back on.")


# ---------------------------------------------------------------- tools
@tool("arrange_windows",
      "Snap app windows into positions, opening apps that aren't running. Positions: left, right, top, bottom, "
      "top-left, top-right, bottom-left, bottom-right, left-third, center-third, right-third, left-two-thirds, "
      "right-two-thirds, center, maximize, minimize. E.g. 'Chrome on the left and VS Code on the right'.",
      {"arrangement": {"type": "array", "items": {"type": "object", "properties": {
          "app": {"type": "string"}, "position": {"type": "string"}}, "required": ["app", "position"]}}},
      ["arrangement"])
def arrange_windows(arrangement: list):
    return arrange(arrangement)


@tool("save_window_layout", "Remember where every open window is right now, under a name (e.g. 'coding').",
      {"name": {"type": "string"}}, ["name"])
def save_window_layout(name: str):
    return save_layout(name)


@tool("restore_window_layout", "Put windows back into a saved layout, opening any apps that are closed.",
      {"name": {"type": "string"}}, ["name"])
def restore_window_layout(name: str):
    return restore_layout(name)


@tool("list_window_layouts", "List saved window layouts.")
def list_window_layouts():
    d = _layouts()
    if not d:
        return "No saved layouts yet. Arrange your windows and say 'save this layout as coding'."
    return "\n".join(f"{k}: {', '.join(sorted({w['app'].removesuffix('.exe') for w in v['windows']}))} "
                     f"(saved {v['saved']})" for k, v in d.items())


@tool("minimize_all_windows", "Minimise every window (clear the desktop).")
def minimize_all_windows():
    return minimize_all()


@tool("do_not_disturb", "Mute (on=true) or unmute (on=false) Windows notification banners.",
      {"on": {"type": "boolean"}}, ["on"])
def do_not_disturb(on: bool):
    return set_notifications(bool(on))
