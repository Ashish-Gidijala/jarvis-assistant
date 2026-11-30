"""Proactive JARVIS: speaks up on its own - upcoming meetings, new emails, deliveries, rain, breaks,
habit check-ins, lesson reminders and price drops. Quiet hours are respected."""
import ctypes
import datetime as dt
import json
import threading
import time

import config
from core.events import announce

STATE = config.ROOT / "data" / "proactive_state.json"


def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save(s: dict):
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(s, indent=1), encoding="utf-8")


def quiet_now() -> bool:
    start, end = config.QUIET_HOURS
    h = dt.datetime.now().hour
    return (h >= start or h < end) if start > end else (start <= h < end)


def idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input (Windows)."""
    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    li = LASTINPUTINFO()
    li.cbSize = ctypes.sizeof(li)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li))
    return (ctypes.windll.kernel32.GetTickCount() - li.dwTime) / 1000.0


class Proactive:
    def __init__(self):
        self.s = _state()
        self.s.setdefault("seen_emails", [])
        self.s.setdefault("announced", [])         # ids of things already mentioned
        self.last = {}                             # check name -> last run time
        self.active_since = self.eyes_since = time.time()

    def due(self, name: str, every_s: int) -> bool:
        if time.time() - self.last.get(name, 0) >= every_s:
            self.last[name] = time.time()
            return True
        return False

    def once(self, key: str) -> bool:
        """True the first time a key is seen (so each thing is only announced once)."""
        if key in self.s["announced"]:
            return False
        self.s["announced"] = (self.s["announced"] + [key])[-400:]
        return True

    def say(self, text: str):
        if not quiet_now():
            announce(text)

    # ------------------------------------------------------------ checks
    def calendar(self):
        from skills import google_services as gs
        if not gs.connected():
            return
        now = dt.datetime.now().astimezone()
        cal = gs._svc("calendar", "v3")
        items = cal.events().list(calendarId="primary", timeMin=now.isoformat(),
                                  timeMax=(now + dt.timedelta(minutes=config.MEETING_HEADS_UP + 5)).isoformat(),
                                  singleEvents=True, orderBy="startTime").execute().get("items", [])
        for e in items:
            if "dateTime" not in e["start"]:
                continue
            mins = (gs._parse(e["start"]["dateTime"]) - now).total_seconds() / 60
            if 0 <= mins <= config.MEETING_HEADS_UP and self.once("cal:" + e["id"] + e["start"]["dateTime"]):
                where = f" at {e['location']}" if e.get("location") else ""
                self.say(f"Sir, {e.get('summary', 'an event')}{where} starts in {round(mins)} minutes.")

    def email(self):
        from skills import google_services as gs
        if not gs.connected():
            return
        msgs = gs._list("is:unread in:inbox category:primary newer_than:1d", 10)
        first_run = not self.s["seen_emails"]
        new = [m for m in msgs if m["id"] not in self.s["seen_emails"]]
        self.s["seen_emails"] = ([m["id"] for m in msgs] + self.s["seen_emails"])[:300]
        if first_run or not new:
            return
        from email.utils import parseaddr
        senders = []
        for m in new[:3]:
            h = gs._headers(m)
            name, addr = parseaddr(h.get("from", ""))
            senders.append(f"{name or addr} about {h.get('subject', 'no subject')}")
        extra = f", and {len(new) - 3} more" if len(new) > 3 else ""
        self.say(f"Sir, new email from {'; '.join(senders)}{extra}.")

    def packages(self):
        from skills import google_services as gs
        if not gs.connected():
            return
        for m in gs._list('newer_than:1d subject:("out for delivery" OR "arriving today" OR "has been delivered")', 5):
            if self.once("pkg:" + m["id"]):
                subj = gs._headers(m).get("subject", "a package update")
                self.say(f"Delivery update, sir: {subj}.")

    def weather(self):
        from skills.web import my_location, _get
        loc = my_location()
        j = _get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": loc["lat"], "longitude": loc["lon"], "timezone": "auto", "forecast_hours": 3,
            "hourly": "precipitation_probability"}).json()
        probs = (j.get("hourly", {}).get("precipitation_probability") or [])[:3]
        if probs and max(probs) >= 60 and self.once("rain:" + dt.datetime.now().strftime("%Y-%m-%d-%H")[:13]):
            if time.time() - self.s.get("last_rain", 0) > 6 * 3600:
                self.s["last_rain"] = time.time()
                self.say(f"Sir, rain is likely in the next couple of hours, around {max(probs)} percent chance. "
                         "You may want an umbrella.")

    def breaks(self):
        if idle_seconds() > 300:                  # away for 5+ minutes counts as a break
            self.active_since = self.eyes_since = time.time()
            return
        if time.time() - self.active_since >= config.BREAK_REMINDER_MINUTES * 60:
            self.active_since = self.eyes_since = time.time()
            self.say(f"Sir, you've been at it for over {config.BREAK_REMINDER_MINUTES // 60} hours. "
                     "A short break and some water might be in order.")
        elif time.time() - self.eyes_since >= config.EYE_BREAK_MINUTES * 60:
            self.eyes_since = time.time()
            self.say("Eye break, sir: look at something twenty feet away for twenty seconds.")

    def bills(self):
        from skills.gmail_tools import bills_due_soon
        for b in bills_due_soon(3):
            if self.once(f"bill:{b['name']}:{b['due_date']}"):
                amt = f" of {b['amount']:,.0f} rupees" if b.get("amount") else ""
                self.say(f"Sir, reminder: your {b['name']} payment{amt} is due on "
                         f"{dt.date.fromisoformat(b['due_date']):%A}.")

    def career(self):
        from skills.career import jobs_due_soon
        for item in jobs_due_soon():
            key, msg = item.split("|", 1)
            if self.once(key):
                self.say(msg)

    def stocks(self):
        from skills.finance import big_moves, market_open, _load
        if not _load() or not market_open():
            return
        for key, msg in big_moves():
            if self.once(key):
                self.say(msg)

    def trips(self):
        from skills.travel import trip_alerts
        for key, msg in trip_alerts():
            if self.once(key):
                announce(msg)                          # travel reminders matter even in quiet hours

    def battery_care(self):
        if not config.BATTERY_CARE:
            return
        from skills.wellbeing import battery_check, record_battery_health
        msg = battery_check()
        if msg:
            self.say(msg)
        if self.due("battery_monthly", 24 * 3600):
            msg = record_battery_health()
            if msg:
                self.say(msg)

    def follow_ups(self):
        from skills.productivity2 import check_follow_ups
        for msg in check_follow_ups():
            self.say(msg)

    def weekly(self):
        now = dt.datetime.now()
        if now.weekday() != 6 or now.hour < config.WEEKLY_REPORT_HOUR:
            return
        if self.once(f"weekly:{now.isocalendar()[0]}-{now.isocalendar()[1]}"):
            from skills.productivity2 import weekly_report
            out = weekly_report()
            summary = out.split("Summary:", 1)[-1].strip()[:400]
            self.say(f"Sir, your weekly review is ready and saved in Documents. {summary}")

    def evening_check_in(self):
        from skills.journal import done_today, check_in_active
        now = dt.datetime.now()
        if now.strftime("%H:%M") < config.CHECK_IN_TIME or done_today() or check_in_active():
            return
        if idle_seconds() < 300 and self.once(f"checkin:{now.date().isoformat()}"):
            self.say("Sir, ready for your end-of-day check-in? Just say: Jarvis, let's check in.")

    def routines(self):
        from skills.routines import check, analyse
        if self.due("routine_analysis", 6 * 3600):
            analyse()
        check(self.say)

    def people(self):
        from skills.people import learn_from_email
        n = learn_from_email()
        if n:
            print(f"  [people: {n} updates from email]")

    def sky(self):
        from skills.skywatch import alerts
        alerts(self.once, self.say)                # respects quiet hours

    def job_hunt(self):
        from skills import job_finder, job_guard, applications
        job_finder.daily_check()
        job_finder.opportunity_reminders(self.once, self.say)
        job_guard.periodic(self.once, self.say)
        applications.outreach_followups(self.once, self.say)

    def goals(self):
        from skills.goals_agent import daily_check
        daily_check()

    def self_review(self):
        from skills.self_review import nightly_check
        nightly_check()

    def cricket(self):
        from skills.extras import check_cricket
        check_cricket(announce)                    # live sport isn't held back by quiet hours

    def focus(self):
        from skills.focus import check_focus
        check_focus(announce)

    def check_ins(self):
        from skills.life import _load
        now = dt.datetime.now()
        hm, today = now.strftime("%H:%M"), now.date().isoformat()
        for name, h in _load("habits.json", {}).items():
            t = h.get("remind_at")
            if t and t <= hm and today not in h["done"] and self.once(f"habit:{name}:{today}"):
                self.say(f"Sir, quick check-in: did you {name} today?")
        from skills.study import _courses
        for c in _courses().values():
            t = c.get("remind_at")
            if (t and t <= hm and c.get("last_done") != today and c["current"] < len(c["lessons"])
                    and self.once(f"course:{c['topic']}:{today}")):
                self.say(f"Sir, ready for today's {c['topic']} lesson? It's about {c['minutes']} minutes.")

    def prices(self):
        from skills.life import check_prices
        for alert in check_prices():
            self.say(alert)

    # ------------------------------------------------------------ loop
    def run(self):
        time.sleep(90)                             # let startup (and the morning briefing) finish first
        checks = [("calendar", 60, self.calendar), ("email", 300, self.email), ("packages", 1800, self.packages),
                  ("weather", 3600, self.weather), ("breaks", 60, self.breaks), ("check_ins", 60, self.check_ins),
                  ("prices", 6 * 3600, self.prices), ("bills", 6 * 3600, self.bills),
                  ("cricket", 60, self.cricket), ("focus", 60, self.focus), ("career", 1800, self.career),
                  ("stocks", 1800, self.stocks), ("trips", 900, self.trips), ("battery_care", 120, self.battery_care),
                  ("follow_ups", 3600, self.follow_ups), ("weekly", 1800, self.weekly),
                  ("evening_check_in", 300, self.evening_check_in), ("routines", 120, self.routines),
                  ("people", 3 * 3600, self.people), ("goals", 600, self.goals),
                  ("self_review", 1800, self.self_review), ("sky", 60, self.sky), ("job_hunt", 600, self.job_hunt)]
        while True:
            for name, every, fn in checks:
                if name in config.PROACTIVE_OFF or not self.due(name, every):
                    continue
                try:
                    fn()
                except Exception as e:
                    print(f"  [proactive {name} failed: {type(e).__name__}: {str(e)[:80]}]")
            _save(self.s)
            time.sleep(30)


def start_proactive():
    if config.PROACTIVE:
        threading.Thread(target=Proactive().run, daemon=True).start()
    try:
        from skills import error_watch
        error_watch.start()                        # has its own faster loop; respects quiet hours / focus itself
    except Exception as e:
        print(f"  [error watch unavailable: {e}]")
