"""Sky watch: live situational awareness on the dashboard globe.

  flights overhead   OpenSky (free, anonymous; ~every 4 min) - callsign, airline, altitude, heading
  ISS                position + ground track + visible passes, computed LOCALLY from its orbit (TLE via CelesTrak)
  earthquakes        USGS feed (every 10 min) - alerts for strong quakes near India
  rain               Open-Meteo precipitation grid around you (every 15 min)
The globe shows the world (ISS, quakes); click it for LOCAL RADAR (flights, rain, range rings, sweep).
"""
import datetime as dt
import json
import math
import threading
import time

import numpy as np

import config
from core.tools import tool

DATA = {"flights": [], "iss": {}, "quakes": [], "rain": [], "passes": [], "updated": {}}
_tle = {"lines": None, "t": 0.0}
R_EARTH = 6371.0
AIRLINES = {"IGO": "IndiGo", "AIC": "Air India", "AXB": "Air India Express", "AKJ": "Akasa Air", "SEJ": "SpiceJet",
            "VTI": "Vistara", "IAD": "AIX Connect", "UAE": "Emirates", "QTR": "Qatar Airways", "ETD": "Etihad",
            "SIA": "Singapore Airlines", "BAW": "British Airways", "DLH": "Lufthansa", "AFR": "Air France",
            "THA": "Thai Airways", "MAS": "Malaysia Airlines", "CPA": "Cathay Pacific", "FDB": "flydubai",
            "ABY": "Air Arabia", "OMA": "Oman Air", "GFA": "Gulf Air", "KLM": "KLM", "SVA": "Saudia", "ALK": "SriLankan",
            "FIN": "Finnair", "JAI": "Jet Airways", "LLR": "Alliance Air", "BDA": "Blue Dart", "QFA": "Qantas"}


def _home():
    from skills.web import my_location
    loc = my_location()
    return loc["lat"], loc["lon"], loc.get("name", "")


def _dist_bearing(lat1, lon1, lat2, lon2):
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    d = 2 * R_EARTH * math.asin(math.sqrt(a))
    b = math.degrees(math.atan2(math.sin(dl) * math.cos(p2), math.cos(p1) * math.sin(p2) -
                                math.sin(p1) * math.cos(p2) * math.cos(dl))) % 360
    return d, b


def _compass(b):
    return ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"][int((b + 22.5) // 45) % 8]


# ---------------------------------------------------------------- ISS orbit (local computation)
def _sat():
    from sgp4.api import Satrec
    from skills.web import _get
    if _tle["lines"] is None or time.time() - _tle["t"] > 12 * 3600:
        try:
            lines = [l.strip() for l in _get("https://celestrak.org/NORAD/elements/gp.php",
                                             params={"CATNR": 25544, "FORMAT": "TLE"}).text.splitlines() if l.strip()]
            _tle.update(lines=lines[-2:], t=time.time())
            (config.ROOT / "data" / "iss_tle.txt").write_text("\n".join(lines[-2:]))
        except Exception:
            p = config.ROOT / "data" / "iss_tle.txt"
            if _tle["lines"] is None and p.exists():
                _tle["lines"] = p.read_text().splitlines()
    return Satrec.twoline2rv(*_tle["lines"])


def _jd(t: dt.datetime):
    from sgp4.api import jday
    return jday(t.year, t.month, t.day, t.hour, t.minute, t.second + t.microsecond / 1e6)


def _gmst(jd, fr):
    t = (jd - 2451545.0 + fr) / 36525.0
    g = 67310.54841 + (876600 * 3600 + 8640184.812866) * t + 0.093104 * t * t - 6.2e-6 * t ** 3
    return math.radians((g % 86400) / 240.0)


def _sun_eci(jd, fr):
    n = jd - 2451545.0 + fr
    L = math.radians((280.460 + 0.9856474 * n) % 360)
    g = math.radians((357.528 + 0.9856003 * n) % 360)
    lam = L + math.radians(1.915) * math.sin(g) + math.radians(0.020) * math.sin(2 * g)
    eps = math.radians(23.439 - 4e-7 * n)
    return np.array([math.cos(lam), math.cos(eps) * math.sin(lam), math.sin(eps) * math.sin(lam)])


def _observer_eci(lat, lon, gmst, alt_km=0.9):
    la, th = math.radians(lat), gmst + math.radians(lon)
    r = R_EARTH + alt_km
    return np.array([r * math.cos(la) * math.cos(th), r * math.cos(la) * math.sin(th), r * math.sin(la)])


def _look(sat_r, obs_r, lat, lon, gmst):
    """Elevation/azimuth (deg) of the satellite from the observer."""
    la, th = math.radians(lat), gmst + math.radians(lon)
    rho = sat_r - obs_r
    s = (math.sin(la) * math.cos(th) * rho[0] + math.sin(la) * math.sin(th) * rho[1] - math.cos(la) * rho[2])
    e = -math.sin(th) * rho[0] + math.cos(th) * rho[1]
    z = math.cos(la) * math.cos(th) * rho[0] + math.cos(la) * math.sin(th) * rho[1] + math.sin(la) * rho[2]
    rng = float(np.linalg.norm(rho))
    return math.degrees(math.asin(z / rng)), (math.degrees(math.atan2(e, -s)) % 360), rng


def iss_position(t: dt.datetime | None = None) -> dict:
    t = t or dt.datetime.now(dt.timezone.utc)
    sat = _sat()
    jd, fr = _jd(t)
    e, r, v = sat.sgp4(jd, fr)
    g = _gmst(jd, fr)
    x, y, z = r
    lon = math.degrees(math.atan2(y, x) - g)
    lon = (lon + 180) % 360 - 180
    lat = math.degrees(math.atan2(z, math.hypot(x, y)))
    sun = _sun_eci(jd, fr)
    rv = np.array(r)
    proj = rv @ sun
    lit = not (proj < 0 and np.linalg.norm(rv - proj * sun) < R_EARTH)
    return {"lat": lat, "lon": lon, "alt": float(np.linalg.norm(rv) - R_EARTH), "sunlit": lit}


def iss_track(minutes: int = 45, step: int = 2) -> list[list[float]]:
    now = dt.datetime.now(dt.timezone.utc)
    pts = []
    for m in range(-minutes, minutes + 1, step):
        p = iss_position(now + dt.timedelta(minutes=m))
        pts.append([round(p["lat"], 2), round(p["lon"], 2)])
    return pts


def predict_passes(days: float = 3, min_el: float = 10.0) -> list[dict]:
    """Visible ISS passes: ISS above min_el, sunlit, while it's dark at the observer."""
    lat, lon, _ = _home()
    sat = _sat()
    now = dt.datetime.now(dt.timezone.utc)
    passes, cur = [], None
    for k in range(int(days * 86400 / 20)):
        t = now + dt.timedelta(seconds=20 * k)
        jd, fr = _jd(t)
        e, r, v = sat.sgp4(jd, fr)
        if e:
            continue
        g = _gmst(jd, fr)
        obs = _observer_eci(lat, lon, g)
        el, az, rng = _look(np.array(r), obs, lat, lon, g)
        if el >= min_el:
            sun = _sun_eci(jd, fr)
            sun_el = math.degrees(math.asin(np.dot(obs / np.linalg.norm(obs), sun)))
            rv = np.array(r)
            proj = rv @ sun
            lit = not (proj < 0 and np.linalg.norm(rv - proj * sun) < R_EARTH)
            if cur is None:
                cur = {"start": t, "start_az": az, "max_el": el, "visible": False, "end": t}
            cur["end"], cur["end_az"] = t, az
            if el > cur["max_el"]:
                cur["max_el"], cur["max_az"] = el, az
            if lit and sun_el < -6:
                cur["visible"] = True
        elif cur is not None:
            passes.append(cur)
            cur = None
    out = []
    for p in passes:
        if not p["visible"]:
            continue
        out.append({"start": p["start"].astimezone().isoformat(timespec="minutes"),
                    "minutes": max(1, round((p["end"] - p["start"]).total_seconds() / 60)),
                    "max_el": round(p["max_el"]), "from": _compass(p["start_az"]), "to": _compass(p.get("end_az", 0)),
                    "brightness": "bright" if p["max_el"] > 45 else "good" if p["max_el"] > 25 else "low"})
    return out


# ---------------------------------------------------------------- feeds
def _flights():
    from skills.web import _get
    lat, lon, _ = _home()
    j = _get("https://opensky-network.org/api/states/all",
             params={"lamin": lat - 1.5, "lomin": lon - 1.5, "lamax": lat + 1.5, "lomax": lon + 1.5}).json()
    out = []
    for s in j.get("states") or []:
        if s[5] is None or s[6] is None or s[8]:            # no position / on the ground
            continue
        cs = (s[1] or "").strip()
        d, b = _dist_bearing(lat, lon, s[6], s[5])
        out.append({"cs": cs, "airline": AIRLINES.get(cs[:3], ""), "country": s[2], "lat": s[6], "lon": s[5],
                    "alt_ft": round((s[7] or s[13] or 0) * 3.281), "kmh": round((s[9] or 0) * 3.6),
                    "hdg": round(s[10] or 0), "climb": round(s[11] or 0, 1), "km": round(d), "dir": _compass(b)})
    out.sort(key=lambda f: f["km"])
    return out


def _quakes():
    from skills.web import _get
    lat, lon, _ = _home()
    j = _get("https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_week.geojson").json()
    out = []
    for f in j["features"]:
        qlon, qlat = f["geometry"]["coordinates"][:2]
        d, b = _dist_bearing(lat, lon, qlat, qlon)
        p = f["properties"]
        out.append({"id": f["id"], "lat": qlat, "lon": qlon, "mag": p["mag"], "place": p["place"],
                    "time": dt.datetime.fromtimestamp(p["time"] / 1000).isoformat(timespec="minutes"), "km": round(d),
                    "tsunami": bool(p.get("tsunami"))})
    return sorted(out, key=lambda q: q["time"], reverse=True)


def _rain():
    from skills.web import _get
    lat, lon, _ = _home()
    offs = np.linspace(-1.2, 1.2, 7)
    lats = [round(lat + a, 2) for a in offs for _ in offs]
    lons = [round(lon + b, 2) for _ in offs for b in offs]
    j = _get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": ",".join(map(str, lats)), "longitude": ",".join(map(str, lons)),
        "current": "precipitation,cloud_cover"}).json()
    return [{"lat": la, "lon": lo, "mm": x["current"]["precipitation"], "cloud": x["current"]["cloud_cover"]}
            for la, lo, x in zip(lats, lons, j)]


def _push():
    from core import ui
    ui._js("sky", {k: v for k, v in DATA.items() if k != "updated"})


def _loop():
    last = {"flights": 0, "quakes": 0, "rain": 0, "passes": 0}
    every = {"flights": 240, "quakes": 600, "rain": 900, "passes": 6 * 3600}
    fns = {"flights": _flights, "quakes": _quakes, "rain": _rain, "passes": lambda: predict_passes(3)}
    time.sleep(15)
    while True:
        for k, fn in fns.items():
            if time.time() - last[k] >= every[k]:
                try:
                    DATA[k] = fn()
                    DATA["updated"][k] = time.time()
                except Exception as e:
                    print(f"  [skywatch {k} failed: {type(e).__name__}: {str(e)[:80]}]")
                last[k] = time.time()
        try:
            p = iss_position()
            DATA["iss"] = {**{k: round(v, 3) if isinstance(v, float) else v for k, v in p.items()},
                           "track": iss_track()}
        except Exception as e:
            print(f"  [skywatch iss failed: {e}]")
        _push()
        time.sleep(10)


def start():
    threading.Thread(target=_loop, daemon=True, name="skywatch").start()


def alerts(once, say):
    """Proactive: ISS visible pass coming up, strong earthquake nearby."""
    now = dt.datetime.now().astimezone()
    for p in DATA.get("passes", []):
        t = dt.datetime.fromisoformat(p["start"])
        mins = (t - now).total_seconds() / 60
        if 0 < mins <= 10 and once(f"iss:{p['start']}"):
            say(f"Sir, the International Space Station will be visible in about {round(mins)} minutes - look "
                f"{p['from']}, it rises to {p['max_el']} degrees and crosses to the {p['to']} over {p['minutes']} "
                f"minutes. A {p['brightness']} pass.")
    for q in DATA.get("quakes", []):
        age = (now.replace(tzinfo=None) - dt.datetime.fromisoformat(q["time"])).total_seconds() / 3600
        if age < 3 and ((q["mag"] >= 5.0 and q["km"] <= 1500) or q["mag"] >= 7.0) and once(f"quake:{q['id']}"):
            say(f"Sir, a magnitude {q['mag']:.1f} earthquake struck {q['place']}, about {q['km']:,} kilometres "
                f"away{', with a tsunami warning flagged' if q['tsunami'] else ''}.")


# ---------------------------------------------------------------- tools
@tool("whats_overhead", "What's in the sky right now: planes flying overhead/nearby (airline, altitude, direction), "
                        "where the International Space Station is, and the next time it's visible.")
def whats_overhead():
    lat, lon, place = _home()
    fl = DATA["flights"] if time.time() - DATA["updated"].get("flights", 0) < 600 else _flights()
    lines = []
    if fl:
        lines.append(f"{len(fl)} aircraft within ~150 km of {place}. Closest:")
        for f in fl[:5]:
            name = f"{f['airline']} {f['cs']}".strip() or f["cs"] or "unknown"
            lines.append(f"- {name}: {f['km']} km {f['dir']}, {f['alt_ft']:,} ft, {f['kmh']} km/h, heading {f['hdg']}°"
                         + (" (climbing)" if f["climb"] > 2 else " (descending)" if f["climb"] < -2 else ""))
    else:
        lines.append("No aircraft data right now.")
    p = iss_position()
    d, b = _dist_bearing(lat, lon, p["lat"], p["lon"])
    lines.append(f"ISS: over {p['lat']:.1f}°, {p['lon']:.1f}° at {p['alt']:.0f} km altitude, {d:,.0f} km from you, "
                 f"{'in sunlight' if p['sunlit'] else 'in Earth shadow'}.")
    nxt = (DATA["passes"] or predict_passes(3))[:1]
    if nxt:
        n = nxt[0]
        lines.append(f"Next visible ISS pass: {dt.datetime.fromisoformat(n['start']):%A %I:%M %p}, {n['brightness']}, "
                     f"from the {n['from']} to the {n['to']}, max {n['max_el']}°.")
    else:
        lines.append("No visible ISS passes in the next 3 days.")
    return "\n".join(lines)


@tool("iss_passes", "Upcoming times the International Space Station is visible from the user's location.",
      {"days": {"type": "integer", "description": "How many days ahead (default 5)"}})
def iss_passes(days: int = 5):
    ps = predict_passes(min(10, days))
    DATA["passes"] = ps if days <= 3 else DATA["passes"]
    if not ps:
        return f"No visible ISS passes in the next {days} days (it has to be dark here while the station is sunlit)."
    return "Visible ISS passes:\n" + "\n".join(
        f"- {dt.datetime.fromisoformat(p['start']):%a %d %b %I:%M %p}: {p['minutes']} min, max {p['max_el']}°, "
        f"{p['from']} to {p['to']} ({p['brightness']})" for p in ps[:8])


@tool("recent_earthquakes", "Recent significant earthquakes (M4.5+, last 7 days) - worldwide or near the user.",
      {"near_me": {"type": "boolean"}})
def recent_earthquakes(near_me: bool = False):
    qs = DATA["quakes"] if time.time() - DATA["updated"].get("quakes", 0) < 1200 else _quakes()
    if near_me:
        qs = [q for q in qs if q["km"] <= 2500]
    if not qs:
        return "No significant earthquakes " + ("within 2,500 km " if near_me else "") + "this week."
    big = sorted(qs, key=lambda q: -q["mag"])[:6]
    return "\n".join(f"- M{q['mag']:.1f} {q['place']} ({q['time'][:16].replace('T', ' ')}, {q['km']:,} km away)"
                     + (" TSUNAMI FLAG" if q["tsunami"] else "") for q in big)
