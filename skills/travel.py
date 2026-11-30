"""Travel assistant: finds flights/trains/buses in Gmail, reminds about web check-in and when to leave."""
import datetime as dt
import json

import config
from core.tools import tool

TRIPS = config.ROOT / "data" / "trips.json"
TRAVEL_QUERY = ('newer_than:120d -category:promotions (subject:(flight OR "e-ticket" OR eticket OR itinerary OR boarding '
                'OR PNR OR "booking confirmed" OR "booking confirmation" OR "web check-in" OR "check-in" OR journey OR '
                'train OR "bus ticket") OR from:(goindigo OR indigo OR airindia OR akasaair OR spicejet OR irctc OR '
                'makemytrip OR goibibo OR cleartrip OR ixigo OR redbus OR easemytrip OR yatra))')


def _load() -> list[dict]:
    try:
        return json.loads(TRIPS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


@tool("scan_travel", "Scan Gmail for flight/train/bus bookings and record upcoming trips (departure, PNR, etc.).")
def scan_travel():
    from skills import google_services as gs
    from skills.content import _gem
    from skills.gmail_tools import _ids, _meta
    if not gs.connected():
        return gs.NOT_SET_UP
    ids = _ids(TRAVEL_QUERY, 60)
    if not ids:
        return "No travel bookings found in your email."
    meta = _meta(ids, ("From", "Subject", "Date"))
    lines = [f"{gs._headers(m).get('date', '')[:16]} | {gs._headers(m).get('from', '')[:40]} | "
             f"{gs._headers(m).get('subject', '')[:100]} | {m.get('snippet', '')[:240]}" for m in meta.values()]
    found = _gem(f"Now is {dt.datetime.now():%Y-%m-%d %H:%M} (India time). Extract confirmed travel bookings (skip "
                 "offers/ads and cancelled bookings). JSON: {\"trips\": [{\"type\": \"flight|train|bus\", \"carrier\": "
                 "\"...\", \"number\": \"flight/train no or null\", \"from\": \"city\", \"to\": \"city\", \"depart\": "
                 "\"YYYY-MM-DD HH:MM or null\", \"pnr\": \"... or null\"}]}\n\n" + "\n".join(lines), json_mode=True)["trips"]
    now = dt.datetime.now()
    keep = {}
    for t in _load() + found:
        try:
            when = dt.datetime.fromisoformat(t["depart"]) if t.get("depart") else None
        except ValueError:
            when = None
        if when and when > now - dt.timedelta(hours=6):
            keep[f"{t.get('pnr')}|{t['depart']}"] = t
    TRIPS.write_text(json.dumps(sorted(keep.values(), key=lambda t: t["depart"]), indent=2), encoding="utf-8")
    return upcoming_trips()


@tool("upcoming_trips", "List upcoming flights/trains/buses.")
def upcoming_trips():
    trips = _load()
    if not trips:
        return "No upcoming trips recorded. I can scan your email for bookings."
    return "\n".join(f"- {t['type'].title()} {t.get('carrier', '')} {t.get('number') or ''}: {t['from']} to {t['to']}, "
                     f"{dt.datetime.fromisoformat(t['depart']):%a %d %b, %I:%M %p}"
                     + (f", PNR {t['pnr']}" if t.get("pnr") else "") for t in trips)


def trip_alerts() -> list[tuple[str, str]]:
    """For the proactive loop: web check-in (flights 48h/24h before) and time-to-leave reminders."""
    out, now = [], dt.datetime.now()
    for t in _load():
        try:
            dep = dt.datetime.fromisoformat(t["depart"])
        except (ValueError, TypeError):
            continue
        hrs = (dep - now).total_seconds() / 3600
        name = f"{t.get('carrier', '')} {t.get('number') or ''} to {t['to']}".strip()
        key = f"trip:{t.get('pnr')}:{t['depart']}"
        if t["type"] == "flight":
            if 46 <= hrs <= 48:
                out.append((key + ":48", f"Sir, web check-in should now be open for your {name} flight on "
                                         f"{dep:%A at %I:%M %p}."))
            elif 22 <= hrs <= 24:
                out.append((key + ":24", f"Sir, your {name} flight is tomorrow at {dep:%I:%M %p}. Have you checked in?"))
            elif 2.5 <= hrs <= 3.5:
                out.append((key + ":3", f"Sir, your {name} flight departs at {dep:%I:%M %p}. Time to leave for the "
                                        "airport soon."))
        elif 1.5 <= hrs <= 2.5:
            out.append((key + ":2", f"Sir, your {t['type']} {name} leaves at {dep:%I:%M %p}. Time to head out."))
    return out
