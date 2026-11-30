"""'Run a diagnostic': full laptop health scan with an animated readout window - temperatures, power cell, storage,
memory hogs / runaway processes, startup bloat, driver faults, defences, network, uptime. It explains what it found;
fixes (disabling a startup app, ending a process, clearing temp files) each ask first."""
import json
import re
import threading
import time
import winreg

import psutil

import config
from core.events import progress
from core.tools import tool
from skills.extras import _battery_health, _network, _ps

LAST = config.ROOT / "data" / "last_diagnostic.json"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
HEAVY = re.compile(r"steam|riot|epic|discord|spotify|teams|skype|zoom|onedrive|dropbox|adobe|creative cloud|overwolf|"
                   r"utorrent|bittorrent|edgeautolaunch|msedge|lists|ccleaner|origin|ubisoft|battle\.net|whatsapp|"
                   r"telegram|opera|brave|google ?drive|icloud", re.I)
ESSENTIAL = re.compile(r"securityhealth|rtkaud|realtek|nvidia|igfx|intel|synaptics|elan|windows defender|"
                       r"cloudflare|vanguard|audio|touchpad|bluetooth", re.I)
SYSTEM_PROCS = {"system", "system idle process", "registry", "memory compression", "csrss.exe", "wininit.exe",
                "services.exe", "lsass.exe", "smss.exe", "svchost.exe", "dwm.exe", "msmpeng.exe", "explorer.exe",
                "fontdrvhost.exe", "winlogon.exe", "audiodg.exe", "searchhost.exe", "msedgewebview2.exe",
                "memcompression", "secure system", "vmmem", "vmmemwsl"}

_win = {"w": None}


# ---------------------------------------------------------------- readout window
def _open_window():
    from core import ui
    if ui.window is None:                     # console mode: voice-only readout
        return
    try:
        import webview
        if _win["w"] is not None:
            try:
                _win["w"].destroy()
            except Exception:
                pass
        class Api:
            def close(self):
                threading.Thread(target=lambda: _win["w"] and _win["w"].destroy(), daemon=True).start()

        w = webview.create_window("J.A.R.V.I.S. Diagnostic", str(config.ROOT / "ui" / "diag.html"), width=900,
                                  height=640, frameless=True, on_top=True, easy_drag=True, background_color="#02070b",
                                  js_api=Api())
        _win["w"] = w
        w.events.closed += lambda: _win.__setitem__("w", None)
        time.sleep(1.2)
    except Exception as e:
        print(f"  [diagnostic window unavailable: {e}]")


def _push(fn: str, *args):
    w = _win["w"]
    if w is None:
        return
    try:
        w.evaluate_js(f"window.diag && diag.{fn}({','.join(json.dumps(a, default=str) for a in args)})")
    except Exception:
        pass


def _close_later(seconds: int = 90):
    def run():
        time.sleep(seconds)
        w, _win["w"] = _win["w"], None
        if w is not None:
            try:
                w.destroy()
            except Exception:
                pass
    threading.Thread(target=run, daemon=True).start()


# ---------------------------------------------------------------- checks (each returns status, summary, details)
def check_core():
    vm = psutil.virtual_memory()
    psutil.cpu_percent(None)
    procs = list(psutil.process_iter(["pid", "name", "memory_info"]))
    for p in procs:
        try:
            p.cpu_percent(None)
        except Exception:
            pass
    time.sleep(2.5)
    cpu = psutil.cpu_percent(None)
    rows = []
    own = psutil.Process().pid
    for p in procs:
        try:
            name = (p.info["name"] or "?")
            if p.pid in (0, 4, own) or name.lower() in SYSTEM_PROCS:
                continue
            rows.append((name, p.pid, p.cpu_percent(None) / psutil.cpu_count(), p.info["memory_info"].rss / 2**20))
        except Exception:
            continue
    # group by app name (Chrome = many processes)
    agg = {}
    for name, pid, c, m in rows:
        a = agg.setdefault(name, {"cpu": 0.0, "mb": 0.0, "n": 0, "pids": []})
        a["cpu"] += c
        a["mb"] += m
        a["n"] += 1
        a["pids"].append(pid)
    top_ram = sorted(agg.items(), key=lambda kv: -kv[1]["mb"])[:5]
    top_cpu = sorted(agg.items(), key=lambda kv: -kv[1]["cpu"])[:3]
    runaway = [f"{n} ({v['cpu']:.0f}% CPU)" for n, v in top_cpu if v["cpu"] >= 25]
    hogs = [f"{n} ({v['mb'] / 1024:.1f} GB)" for n, v in top_ram if v["mb"] >= 1500]
    status = "bad" if vm.percent >= 92 or runaway else ("warn" if vm.percent >= 85 or (hogs and vm.percent >= 75) else "ok")
    lines = [f"CPU {cpu:.0f}%, RAM {vm.percent:.0f}% ({vm.used / 2**30:.1f} of {vm.total / 2**30:.1f} GB)",
             "Top memory: " + ", ".join(f"{n} {v['mb'] / 1024:.1f} GB" + (f" x{v['n']}" if v["n"] > 1 else "")
                                        for n, v in top_ram)]
    if runaway:
        lines.append("RUNAWAY CPU: " + ", ".join(runaway))
    if hogs:
        lines.append("Memory hogs: " + ", ".join(hogs))
    return status, f"CPU {cpu:.0f}% · RAM {vm.percent:.0f}%", lines


def check_thermal():
    from core.ui import _gpu
    g = _gpu()
    lines, status = [], "ok"
    if g:
        lines.append(f"GPU {g['gpu_temp']}°C at {g['gpu']}% load")
        if g["gpu_temp"] >= 87:
            status = "bad"
        elif g["gpu_temp"] >= 80:
            status = "warn"
    # CPU temperature isn't exposed to non-admin apps on this laptop; infer throttling from clock speed instead
    f = psutil.cpu_freq()
    if f and f.max:
        ratio = f.current / f.max
        lines.append(f"CPU clock {f.current / 1000:.2f} of {f.max / 1000:.2f} GHz")
        if ratio < 0.45 and psutil.cpu_percent(0.5) > 60:
            status = "warn"
            lines.append("CPU looks thermally throttled (low clock under load)")
    lines.append("(CPU temperature sensor needs admin rights - not read)")
    summary = f"GPU {g['gpu_temp']}°C" if g else "GPU sensor unavailable"
    return status, summary, lines


def check_power():
    b = psutil.sensors_battery()
    health = _battery_health()
    m = re.search(r"health (\d+)%", health)
    pct = int(m.group(1)) if m else None
    status = "bad" if pct is not None and pct < 50 else ("warn" if pct is not None and pct < 80 else "ok")
    lines = [health]
    if b:
        lines.insert(0, f"Charge {b.percent:.0f}%, {'plugged in' if b.power_plugged else 'on battery'}")
    return status, (f"Battery health {pct}%" if pct else "Battery"), lines


def check_storage():
    disks = _ps("Get-PhysicalDisk | ForEach-Object { \"$($_.FriendlyName) [$($_.MediaType)]: $($_.HealthStatus), "
                "$([math]::Round($_.Size/1GB)) GB\" }")
    lines = [d for d in disks.splitlines() if d.strip()]
    status = "ok" if lines and all("Healthy" in d for d in lines) else ("bad" if lines else "warn")
    parts = [p for p in psutil.disk_partitions() if "fixed" in p.opts or p.fstype]
    free_c = None
    for p in parts:
        try:
            u = psutil.disk_usage(p.mountpoint)
        except Exception:
            continue
        lines.append(f"{p.mountpoint} {u.free / 2**30:.0f} GB free of {u.total / 2**30:.0f} GB ({u.percent:.0f}% used)")
        if p.mountpoint.upper().startswith("C"):
            free_c = u.free / 2**30
    try:
        from skills.files import _temp_size, _size
        lines.append(f"Temp files: {_size(_temp_size())} (can be cleared)")
    except Exception:
        pass
    if free_c is not None and free_c < 15:
        status = "bad" if free_c < 5 else ("warn" if status == "ok" else status)
    return status, (f"C: {free_c:.0f} GB free" if free_c is not None else "Storage"), lines


def startup_items() -> list[dict]:
    """Startup apps with their enabled state, read the way Task Manager does (StartupApproved)."""
    raw = _ps("Get-CimInstance Win32_StartupCommand | ForEach-Object { \"$($_.Name)|$($_.Location)|$($_.Command)\" }")
    items = []
    for line in raw.splitlines():
        if line.count("|") < 2:
            continue
        name, loc, cmd = line.split("|", 2)
        hive = "HKLM" if loc.startswith("HKLM") else ("folder" if loc.lower().startswith("startup") or
                                                      "common startup" in loc.lower() else "HKCU")
        sub = "StartupFolder" if hive == "folder" else "Run"
        key_name = cmd if hive == "folder" else name                    # folder entries are keyed by .lnk file name
        enabled = True
        root = winreg.HKEY_LOCAL_MACHINE if hive == "HKLM" else winreg.HKEY_CURRENT_USER
        try:
            with winreg.OpenKey(root, rf"{APPROVED}\{sub}") as k:
                val, _ = winreg.QueryValueEx(k, key_name)
                enabled = not (val and val[0] & 1)                     # 02 = on, 03 = off
        except OSError:
            pass
        items.append({"name": name, "hive": hive, "key": key_name, "sub": sub, "enabled": enabled, "command": cmd,
                      "heavy": bool(HEAVY.search(name + " " + cmd)), "essential": bool(ESSENTIAL.search(name + cmd))})
    return items


def check_startup():
    items = startup_items()
    on = [i for i in items if i["enabled"]]
    bloat = [i["name"] for i in on if i["heavy"] and not i["essential"]]
    status = "warn" if len(bloat) >= 2 else "ok"
    lines = [f"{len(on)} apps start with Windows ({len(items) - len(on)} already disabled)",
             "Enabled: " + ", ".join(i["name"][:30] for i in on)]
    if bloat:
        lines.append("Bloat you could disable: " + ", ".join(b[:30] for b in bloat))
    return status, f"{len(on)} startup apps", lines


def check_drivers():
    bad = _ps("Get-PnpDevice -PresentOnly | Where-Object { $_.Status -in 'Error','Degraded' } | "
              "ForEach-Object { \"$($_.FriendlyName) [$($_.Status), $($_.Class)]\" }")
    lines = [b for b in bad.splitlines() if b.strip() and "unavailable" not in b]
    return ("bad" if lines else "ok"), (f"{len(lines)} faulty device(s)" if lines else "All drivers OK"), (
        lines or ["No devices reporting errors"])


def check_defences():
    av = _ps("$s = Get-MpComputerStatus; \"$($s.AntivirusEnabled)|$($s.RealTimeProtectionEnabled)|"
             "$([int]((Get-Date) - $s.AntivirusSignatureLastUpdated).TotalDays)|"
             "$([int]((Get-Date) - $s.QuickScanEndTime).TotalDays)\"")
    fw = _ps("(Get-NetFirewallProfile | ForEach-Object { \"$($_.Name) $($_.Enabled)\" }) -join ', '")
    status, lines = "ok", []
    try:
        on, rt, sig, scan = av.split("|")
        lines.append(f"Defender: antivirus {'on' if on == 'True' else 'OFF'}, real-time "
                     f"{'on' if rt == 'True' else 'OFF'}, signatures {sig} days old, last quick scan {scan} days ago")
        if on != "True" or rt != "True":
            status = "bad"
        elif int(sig) > 7 or int(scan) > 14:
            status = "warn"
    except Exception:
        lines.append(f"Defender: {av or 'unknown'}")
    lines.append(f"Firewall: {fw}")
    if "False" in fw:
        status = "bad"
    return status, "Protected" if status == "ok" else "Check defences", lines


def check_network():
    n = _network()
    status = "bad" if "OFFLINE" in n else "ok"
    m = re.search(r"latency (\d+) ms", n)
    if m and int(m.group(1)) > 150:
        status = "warn"
    return status, n.replace("network ", "").split(",")[0], [n]


def check_uptime():
    up = (time.time() - psutil.boot_time()) / 3600
    reboot = _ps("Test-Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\WindowsUpdate\\Auto Update\\"
                 "RebootRequired'") == "True"
    lines = [f"Up {up / 24:.1f} days" if up >= 24 else f"Up {up:.0f} hours"]
    if reboot:
        lines.append("Windows Update is waiting for a restart")
    status = "warn" if up > 24 * 5 or reboot else "ok"
    return status, lines[0], lines


CHECKS = [("CORE", "Processor & memory", check_core), ("THERMAL", "Temperatures", check_thermal),
          ("POWER CELL", "Battery", check_power), ("STORAGE", "Disks", check_storage),
          ("STARTUP", "Boot load", check_startup), ("DRIVERS", "Devices", check_drivers),
          ("DEFENCES", "Security", check_defences), ("COMMS", "Network", check_network),
          ("UPTIME", "Session", check_uptime)]


def run_all(on_result=None) -> list[dict]:
    """Run every check in parallel; call on_result(result) as each one lands."""
    results, lock = [], threading.Lock()

    def one(code, label, fn):
        try:
            status, summary, lines = fn()
        except Exception as e:
            status, summary, lines = "warn", "check failed", [f"{type(e).__name__}: {str(e)[:100]}"]
        r = {"code": code, "label": label, "status": status, "summary": summary, "lines": lines}
        with lock:
            results.append(r)
        if on_result:
            on_result(r)

    threads = [threading.Thread(target=one, args=c, daemon=True) for c in CHECKS]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    order = [c[0] for c in CHECKS]
    return sorted(results, key=lambda r: order.index(r["code"]))


# ---------------------------------------------------------------- tools
@tool("run_diagnostics",
      "Run a full laptop diagnostic with an animated readout: CPU/RAM and runaway processes, temperatures, battery "
      "health, disk health & space, startup bloat, driver faults, antivirus/firewall, network speed, uptime. Use for "
      "'run a diagnostic', 'health check', 'why is my laptop slow', 'scan my system'.")
def run_diagnostics():
    progress("Running full diagnostics, sir. Stand by.")
    _open_window()
    _push("start", [[c[0], c[1]] for c in CHECKS])
    results = run_all(lambda r: _push("result", r))
    order = {"bad": 0, "warn": 1, "ok": 2}
    overall = min((r["status"] for r in results), key=lambda s: order[s], default="ok")
    score = round(100 - 18 * sum(r["status"] == "bad" for r in results) - 7 * sum(r["status"] == "warn" for r in results))
    _push("done", {"overall": overall, "score": max(score, 5)})
    _close_later(120)
    LAST.write_text(json.dumps({"t": time.time(), "results": results}, indent=1, ensure_ascii=False), encoding="utf-8")
    report = "\n".join(f"[{r['status'].upper()}] {r['code']}: " + " | ".join(r["lines"]) for r in results)
    return (f"DIAGNOSTIC (system score {max(score, 5)}/100):\n{report}\n\n"
            "Deliver it as a crisp, dramatic J.A.R.V.I.S. diagnostic readout (6-9 short spoken sentences): overall "
            "verdict first, then only what matters - flag every BAD/WARN item with a concrete recommendation. "
            "Available fixes (offer them; each asks permission when used): disable_startup_app for bloat, "
            "end_process for runaway/hog processes, clear_temp_files for temp space. Don't run any fix unasked. "
            "Never claim a fix was done.")


@tool("disable_startup_app", "Stop an app from starting with Windows (reversible - same as Task Manager > Startup).",
      {"name": {"type": "string"}}, ["name"],
      confirm=lambda name: f"I'll stop {name} from starting with Windows. You can turn it back on any time.")
def disable_startup_app(name: str):
    return _set_startup(name, False)


@tool("enable_startup_app", "Let an app start with Windows again.", {"name": {"type": "string"}}, ["name"],
      confirm=lambda name: f"I'll let {name} start with Windows again.")
def enable_startup_app(name: str):
    return _set_startup(name, True)


def _set_startup(name: str, on: bool) -> str:
    items = startup_items()
    q = name.lower().replace(" ", "")
    match = next((i for i in items if i["name"].lower().replace(" ", "") == q), None) or next(
        (i for i in items if q in (i["name"] + i["command"]).lower().replace(" ", "")), None)
    if not match:
        return f"No startup app matching '{name}'. Startup apps: {', '.join(i['name'] for i in items)}."
    if match["essential"] and not on:
        return (f"{match['name']} looks like a driver or security component - disabling it could break audio, "
                "touchpad or protection, so I've left it alone, sir.")
    root = winreg.HKEY_LOCAL_MACHINE if match["hive"] == "HKLM" else winreg.HKEY_CURRENT_USER
    data = bytes([2 if on else 3]) + bytes(11)
    try:
        with winreg.CreateKeyEx(root, rf"{APPROVED}\{match['sub']}", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, match["key"], 0, winreg.REG_BINARY, data)
    except PermissionError:
        return (f"{match['name']} is a system-wide startup entry; changing it needs administrator rights. "
                "Open Task Manager > Startup apps to do it with admin.")
    ok = next((i for i in startup_items() if i["key"] == match["key"]), {}).get("enabled") == on
    return (f"{match['name']} will {'now' if on else 'no longer'} start with Windows." if ok else
            f"I changed the setting but couldn't verify it for {match['name']}.")


@tool("end_process", "End a runaway or memory-hogging process by name or PID (unsaved work in it will be lost).",
      {"name_or_pid": {"type": "string"}}, ["name_or_pid"],
      confirm=lambda name_or_pid: f"I'll force-close {name_or_pid}. Any unsaved work in it will be lost.")
def end_process(name_or_pid: str):
    s = str(name_or_pid).strip()
    targets = []
    for p in psutil.process_iter(["pid", "name"]):
        n = (p.info["name"] or "").lower()
        if (s.isdigit() and p.pid == int(s)) or (not s.isdigit() and s.lower().removesuffix(".exe") in n):
            if n in SYSTEM_PROCS or p.pid == psutil.Process().pid:
                return f"{p.info['name']} is a core Windows/JARVIS process - I won't end that."
            targets.append(p)
    if not targets:
        return f"No running process matches '{s}'."
    for p in targets:
        try:
            p.terminate()
        except Exception:
            pass
    gone, alive = psutil.wait_procs(targets, timeout=4)
    for p in alive:
        try:
            p.kill()
        except Exception:
            pass
    return f"Ended {len(targets)} process(es) named {targets[0].info['name']}."
