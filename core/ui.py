"""Bridge between the assistant and the dashboard window. Every function is a safe no-op without a window."""
import json
import queue
import subprocess
import threading
import time

import psutil

window = None                                   # the main dashboard window, set by main.py
mini = None                                     # the small floating arc-reactor window
overlay = None                                  # see-through, click-through HUD overlay (top-right of the screen)
commands: "queue.Queue[str]" = queue.Queue()    # commands typed into the dashboard
answer: dict = {"value": None}                  # Yes/No clicked on a permission prompt
pending = threading.Event()                     # a permission prompt is waiting (gestures can answer it)
mic_paused = threading.Event()
shutdown_hook = None                            # set by main.py: shuts JARVIS down completely


_outbox: "queue.Queue[str]" = queue.Queue()
_latest_level = {"v": None}


def _sender():
    """Deliver dashboard updates on a background thread, so callers (like the voice) never wait for the window.
    Voice levels are coalesced: only the newest is sent, at most ~15 times a second."""
    while True:
        try:
            code = _outbox.get(timeout=0.066)
        except queue.Empty:
            code = None
        lvl, _latest_level["v"] = _latest_level["v"], None
        for c in ([code] if code else []) + ([f"window.hud && hud.level && hud.level({lvl})"] if lvl is not None else []):
            for w in (window, mini, overlay):
                if w is None:
                    continue
                try:
                    w.evaluate_js(c)
                except Exception:
                    pass


threading.Thread(target=_sender, daemon=True).start()


def _js(fn: str, *args):
    if window is None and mini is None and overlay is None:
        return
    _outbox.put(f"window.hud && hud.{fn} && hud.{fn}({','.join(json.dumps(a, default=str) for a in args)})")


MINI_TITLE = "J.A.R.V.I.S. mini"


def glass_mini():
    """See-through background for the floating arc-reactor logo (it stays clickable)."""
    import ctypes
    for _ in range(20):
        hwnd = ctypes.windll.user32.FindWindowW(None, MINI_TITLE)
        if hwnd:
            _make_glass(hwnd, mini, click_through=False)
            return True
        time.sleep(0.25)
    return False


def show_mini(on: bool):
    """Switch between the full dashboard and the mini floating HUD."""
    if window is None or mini is None:
        return False
    if on:
        window.hide()
        mini.show()
        glass_mini()
    else:
        mini.hide()
        window.show()
        window.restore()
    return True


OVERLAY_TITLE = "J.A.R.V.I.S. HUD"
_overlay_on = threading.Event()


def _overlay_hwnd():
    import ctypes
    return ctypes.windll.user32.FindWindowW(None, OVERLAY_TITLE)


def _make_glass(hwnd, win=None, click_through=True) -> None:
    """True see-through: WebView2 draws on a GPU surface, so the window is turned into a DWM 'sheet of glass' and its
    form painted pure black (= fully transparent to DWM). Only the HUD panels remain visible. It never takes focus and
    stays out of Alt+Tab and the taskbar."""
    import ctypes
    u, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
    try:
        from System import Action
        from System.Drawing import Color
        form = (win or overlay).native

        def blacken(c):
            c.BackColor = Color.Black
            for ch in c.Controls:
                blacken(ch)
        form.Invoke(Action(lambda: blacken(form)))
    except Exception as e:
        print(f"  [overlay glass: {e}]")

    class MARGINS(ctypes.Structure):
        _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int), ("t", ctypes.c_int), ("b", ctypes.c_int)]
    dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(MARGINS(-1, -1, -1, -1)))
    for attr in (38, 33):                                  # no Mica backdrop, no rounded corners
        v = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), 4)
    style = u.GetWindowLongW(hwnd, -20)
    flags = 0x80 | (0x08000000 if click_through else 0)                      # TOOLWINDOW (+NOACTIVATE for the HUD)
    u.SetWindowLongW(hwnd, -20, (style | flags) & ~0x40000)                  # and not APPWINDOW (no taskbar button)
    u.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0020)  # topmost, no activate


def _hover_loop():
    """Get out of the way: while the mouse is over the HUD it vanishes (empty window region = clicks go straight
    through to what's underneath), and it comes back when the mouse leaves."""
    import ctypes
    import ctypes.wintypes as wt
    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    hidden = False
    while True:
        time.sleep(0.05)
        if not _overlay_on.is_set():
            hidden = False
            continue
        hwnd = _overlay_hwnd()
        if not hwnd:
            continue
        pt, r = wt.POINT(), wt.RECT()
        u.GetCursorPos(ctypes.byref(pt))
        u.GetWindowRect(hwnd, ctypes.byref(r))
        pad = 12 if hidden else 0                          # small margin so it doesn't flicker at the edge
        inside = r.left - pad <= pt.x < r.right + pad and r.top - pad <= pt.y < r.bottom + pad
        if inside and not hidden:
            u.SetWindowRgn(hwnd, g.CreateRectRgn(0, 0, 0, 0), True)
            hidden = True
        elif not inside and hidden:
            u.SetWindowRgn(hwnd, None, True)
            hidden = False


threading.Thread(target=_hover_loop, daemon=True, name="overlay-hover").start()


def show_overlay(on: bool) -> bool:
    """Show/hide the see-through HUD overlay. Returns False when there's no window system (console mode)."""
    if overlay is None:
        return False
    if on:
        overlay.show()
        for _ in range(20):
            hwnd = _overlay_hwnd()
            if hwnd:
                _make_glass(hwnd)
                break
            time.sleep(0.25)
        _overlay_on.set()
    else:
        _overlay_on.clear()
        overlay.hide()
    return True

def boot(line: str):              _js("boot", line)
def ready():                      _js("ready")
def state(s: str):                _js("state", s)          # idle | listening | thinking | speaking
def level(x: float):              _latest_level.__setitem__("v", round(min(1.0, x), 3))
def say(persona: str, text: str): _js("say", persona, text)
def user(text: str):              _js("user", text)
def persona(name: str):           _js("persona", name)
def tool(name: str, detail: str): _js("tool", name, detail)
def notice(text: str):            _js("notice", text)
def ptt():                        _js("ptt")
def ask(text: str):               answer["value"] = None; pending.set(); _js("ask", text)
def asked_done():                 pending.clear(); _js("askDone")


class Api:
    """Methods callable from the dashboard's JavaScript (window.pywebview.api.*)."""

    def send(self, text):
        if text and text.strip():
            commands.put(text.strip())

    def answer(self, yes):
        answer["value"] = bool(yes)

    def show_full(self):
        show_mini(False)

    def go_mini(self):
        show_mini(True)

    def shutdown(self):
        """The dashboard's power button: quit JARVIS completely (not just hide to the tray)."""
        if shutdown_hook:
            threading.Thread(target=shutdown_hook, daemon=True).start()
        else:
            import os
            os._exit(0)

    def toggle_mic(self):
        if mic_paused.is_set():
            mic_paused.clear()
        else:
            mic_paused.set()
        return not mic_paused.is_set()


def _gpu():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu,utilization.gpu", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=3, creationflags=0x08000000).stdout.strip()
        t, u = out.split(",")
        return {"gpu_temp": round(float(t)), "gpu": round(float(u))}     # some drivers report 52.56
    except Exception:
        return {}


def start_feeds():
    """Live system stats + weather for the HUD panels."""
    def stats():
        gpu, n = {}, 0
        psutil.cpu_percent(None)
        while True:
            if n % 5 == 0:
                gpu = _gpu()
            b = psutil.sensors_battery()
            d = {"cpu": psutil.cpu_percent(None), "ram": psutil.virtual_memory().percent,
                 "disk": round(psutil.disk_usage("C:\\").free / 2**30), **gpu}
            if b:
                d.update(battery=round(b.percent), plugged=b.power_plugged)
            _js("stats", d)
            n += 1
            time.sleep(2)

    def weather():
        from skills.web import my_location, _get, WMO
        import datetime as dt
        while True:
            try:
                loc = my_location()
                _js("location", loc["lat"], loc["lon"], loc.get("name", ""))
                j = _get("https://api.open-meteo.com/v1/forecast", params={
                    "latitude": loc["lat"], "longitude": loc["lon"], "timezone": "auto", "forecast_days": 4,
                    "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"}).json()
                c, d = j["current"], j["daily"]
                _js("weather", {
                    "place": loc.get("name", ""), "temp": round(c["temperature_2m"]),
                    "feels": round(c["apparent_temperature"]), "humidity": c["relative_humidity_2m"],
                    "wind": round(c["wind_speed_10m"]), "desc": WMO.get(c["weather_code"], ""), "code": c["weather_code"],
                    "days": [{"day": "Today" if i == 0 else dt.date.fromisoformat(t).strftime("%a"),
                              "max": round(d["temperature_2m_max"][i]), "min": round(d["temperature_2m_min"][i]),
                              "rain": d["precipitation_probability_max"][i], "code": d["weather_code"][i]}
                             for i, t in enumerate(d["time"][:4])]})
            except Exception as e:
                print(f"  [dashboard weather failed: {e}]")
            time.sleep(1800)

    def ticker():
        """Ambient ticker: next event, markets, portfolio, bills, trips, headlines - refreshed every 5 minutes."""
        import datetime as dt
        time.sleep(20)
        while True:
            items = []
            try:
                from skills import google_services as gs
                if gs.connected():
                    now = dt.datetime.now().astimezone()
                    ev = gs._svc("calendar", "v3").events().list(
                        calendarId="primary", timeMin=now.isoformat(), maxResults=1, singleEvents=True,
                        orderBy="startTime", timeMax=(now + dt.timedelta(days=2)).isoformat()).execute().get("items", [])
                    if ev and "dateTime" in ev[0]["start"]:
                        t = gs._parse(ev[0]["start"]["dateTime"]).astimezone()
                        items.append(f"NEXT: {ev[0].get('summary', 'Event')} · {t:%a %I:%M %p}")
            except Exception:
                pass
            try:
                from skills.web import quote
                for sym, name in (("^NSEI", "NIFTY"), ("^BSESN", "SENSEX")):
                    q = quote(sym)
                    items.append(f"{name} {q['price']:,.0f} {'▲' if q['change_pct'] >= 0 else '▼'}{abs(q['change_pct']):.2f}%")
            except Exception:
                pass
            try:
                from skills.finance import snapshot, _load
                if _load():
                    _, t = snapshot()
                    items.append(f"PORTFOLIO {t['value']:,.0f} · today {t['day']:+,.0f}")
            except Exception:
                pass
            try:
                from skills.gmail_tools import bills_due_soon
                for b in bills_due_soon(7)[:2]:
                    items.append(f"BILL: {b['name']} · due {dt.date.fromisoformat(b['due_date']):%a %d %b}")
            except Exception:
                pass
            try:
                from skills.travel import _load as trips
                for tr in trips()[:1]:
                    items.append(f"TRIP: {tr['from']} → {tr['to']} · "
                                 f"{dt.datetime.fromisoformat(tr['depart']):%a %d %b %I:%M %p}")
            except Exception:
                pass
            try:
                from skills.web import get_news
                items += [f"NEWS: {h.lstrip('- ').rsplit(' (', 1)[0]}" for h in get_news(None, 4).splitlines()[:4]]
            except Exception:
                pass
            if items:
                _js("ticker", items)
            time.sleep(300)

    threading.Thread(target=stats, daemon=True).start()
    threading.Thread(target=weather, daemon=True).start()
    threading.Thread(target=ticker, daemon=True).start()
