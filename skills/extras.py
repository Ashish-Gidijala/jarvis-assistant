"""'Run diagnostics' (full system report) and live cricket scores / match following."""
import json
import re
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import config
from core.events import progress
from core.tools import tool

NO_WINDOW = 0x08000000
FOLLOW = config.ROOT / "data" / "cricket_follow.json"


def _ps(cmd: str, timeout: int = 25) -> str:
    try:
        return subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                              timeout=timeout, creationflags=NO_WINDOW).stdout.strip()
    except Exception as e:
        return f"(unavailable: {e})"


def _battery_health() -> str:
    out = Path(tempfile.gettempdir()) / "jarvis_battery.xml"
    subprocess.run(["powercfg", "/batteryreport", "/xml", "/output", str(out)], capture_output=True,
                   creationflags=NO_WINDOW, timeout=30)
    try:
        x = out.read_text(encoding="utf-8", errors="ignore")
        design = int(re.search(r"<DesignCapacity>(\d+)", x).group(1))
        full = int(re.search(r"<FullChargeCapacity>(\d+)", x).group(1))
        cycles = re.search(r"<CycleCount>(\d+)", x)
        return (f"battery health {full / design * 100:.0f}% of original capacity ({full:,} of {design:,} mWh)"
                + (f", {cycles.group(1)} charge cycles" if cycles and cycles.group(1) != "0" else ""))
    except Exception:
        return "battery health unavailable"


def _network() -> str:
    import httpx
    lat = []
    for _ in range(3):
        t = time.time()
        try:
            socket.create_connection(("1.1.1.1", 443), timeout=3).close()
            lat.append((time.time() - t) * 1000)
        except OSError:
            pass
    if not lat:
        return "network: OFFLINE"
    mbps = None
    for url in ("https://speed.cloudflare.com/__down?bytes=15000000", "https://proof.ovh.net/files/10Mb.dat",
                "http://speedtest.tele2.net/10MB.zip"):
        t, n = time.time(), 0
        try:
            with httpx.stream("GET", url, timeout=20, follow_redirects=True,
                              headers={"User-Agent": "Mozilla/5.0"}) as r:
                if r.status_code != 200:
                    continue
                for chunk in r.iter_bytes():
                    n += len(chunk)
                    if time.time() - t > 8:
                        break
            if n > 500_000:                       # enough data to be a meaningful measurement
                mbps = n * 8 / (time.time() - t) / 1e6
                break
        except Exception:
            continue
    speed = f"download about {mbps:.0f} Mbps" if mbps else "speed test unavailable"
    return f"network latency {min(lat):.0f} ms, {speed}"


# run_diagnostics moved to skills/diagnostics.py (uses the helpers above)


# ================================================================ cricket
def _matches() -> list[dict]:
    import feedparser
    from skills.web import _get
    feed = feedparser.parse(_get("https://static.cricinfo.com/rss/livescores.xml").text)
    out = []
    for e in feed.entries:
        mid = re.search(r"/match/(\d+)", e.get("link", ""))
        out.append({"id": mid.group(1) if mid else e.title, "title": " ".join(e.title.split())})
    return out


def _parse(title: str) -> dict:
    """'India 245/3 * v Australia 200/10' -> batting side, runs, wickets for each side's latest innings."""
    sides = {}
    for part in title.split(" v "):
        # scores look like 245/3, 339/10, 412/7d, or just 41 (= no wickets down yet)
        m = re.match(r"(.+?)\s+((?:\d+(?:/\d+)?d?\s*&?\s*)*)(\*)?\s*$", part.strip())
        if not m or not re.search(r"\d", m.group(2) or ""):
            name = re.sub(r"\s*\*$", "", part.strip())
            sides[name] = {"runs": None, "wkts": None, "batting": part.strip().endswith("*")}
            continue
        scores = re.findall(r"(\d+)(?:/(\d+))?", m.group(2))
        r, w = int(scores[-1][0]), int(scores[-1][1] or 0)
        sides[m.group(1).strip()] = {"runs": r, "wkts": w, "batting": bool(m.group(3)), "innings": len(scores)}
    return sides


@tool("cricket_scores", "Live cricket scores (all current matches, or those involving a team). Report only what the "
                        "feed shows; if the asked-for team isn't playing, say so.",
      {"team": {"type": "string", "description": "Optional team/country, e.g. 'India'"}})
def cricket_scores(team: str | None = None):
    ms = _matches()
    if team:
        ms = [m for m in ms if team.lower() in m["title"].lower()]
    if not ms:
        return f"No live or recent matches{' for ' + team if team else ''} right now."
    return "Live/recent matches (* = batting now):\n" + "\n".join(f"- {m['title']}" for m in ms[:12])


@tool("follow_match", "Follow a live cricket match and announce wickets, every 50 runs, and innings changes. ONLY use "
                      "when the user explicitly asks to follow/track/keep them updated on a match - never just "
                      "because they asked for the score.",
      {"team": {"type": "string"}}, ["team"],
      confirm=lambda team: f"I'll follow the {team} match and call out wickets and milestones.")
def follow_match(team: str):
    ms = [m for m in _matches() if team.lower() in m["title"].lower()]
    if not ms:
        return f"There's no live {team} match right now."
    m = ms[0]
    FOLLOW.write_text(json.dumps({"id": m["id"], "title": m["title"], "state": _parse(m["title"])}), encoding="utf-8")
    return f"Following: {m['title']}."


@tool("stop_following_match", "Stop cricket match announcements.", confirm="I'll stop the cricket updates.")
def stop_following_match():
    FOLLOW.unlink(missing_ok=True)
    return "Stopped following the match."


def check_cricket(say):
    """Proactive loop: compare the followed match with last time and announce what changed."""
    if not FOLLOW.exists():
        return
    f = json.loads(FOLLOW.read_text(encoding="utf-8"))
    m = next((x for x in _matches() if x["id"] == f["id"]), None)
    if not m:
        say(f"Sir, the match {f['title']} is no longer live. I've stopped following it.")
        FOLLOW.unlink(missing_ok=True)
        return
    new, old = _parse(m["title"]), f["state"]
    for side, s in new.items():
        o = old.get(side, {})
        if s.get("runs") is None:
            continue
        if s.get("innings", 0) > o.get("innings", 0) and o.get("innings") is not None:
            say(f"New innings: {side} are batting.")
        elif o.get("wkts") is not None and s["wkts"] > o["wkts"]:
            say(f"Wicket, sir! {side} are {s['runs']} for {s['wkts']}.")
        elif o.get("runs") is not None and s["runs"] // 50 > o["runs"] // 50:
            say(f"{side} reach {s['runs'] // 50 * 50}. They're {s['runs']} for {s['wkts']}.")
    f["state"], f["title"] = new, m["title"]
    FOLLOW.write_text(json.dumps(f), encoding="utf-8")
