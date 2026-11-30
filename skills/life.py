"""Life admin: file organiser, expenses, habits & goals, price watcher, package tracking."""
import csv
import datetime as dt
import json
import re
import shutil
import time
from pathlib import Path

import config
from core.tools import tool
from skills.files import _resolve

DATA = config.ROOT / "data"


def _load(name, default):
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _save(name, obj):
    DATA.mkdir(exist_ok=True)
    (DATA / name).write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")


# ================================================================ file organiser
CATEGORIES = {
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".svg", ".tiff"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".md", ".pages"},
    "Spreadsheets": {".xls", ".xlsx", ".csv", ".ods"},
    "Presentations": {".ppt", ".pptx", ".key", ".odp"},
    "Videos": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".flv"},
    "Music": {".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".iso"},
    "Installers": {".exe", ".msi", ".msix", ".appx", ".apk"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".json", ".java", ".c", ".cpp", ".ipynb", ".sql", ".sh", ".bat"},
}


def _plan(folder: Path, by: str):
    moves = []
    cutoff = time.time() - 300                 # skip files touched in the last 5 min (downloads in progress)
    for f in folder.iterdir():
        if not f.is_file() or f.name.startswith((".", "~$")) or f.suffix.lower() in (".crdownload", ".part", ".tmp"):
            continue
        if f.stat().st_mtime > cutoff:
            continue
        if by == "date":
            sub = dt.datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m %B")
        else:
            sub = next((c for c, exts in CATEGORIES.items() if f.suffix.lower() in exts), "Other")
        moves.append((f, folder / sub / f.name))
    return moves


def _organise_confirm(folder: str, by: str = "type"):
    try:
        moves = _plan(_resolve(folder), by)
    except Exception:
        return f"organise {folder}"
    counts: dict[str, int] = {}
    for _, dst in moves:
        counts[dst.parent.name] = counts.get(dst.parent.name, 0) + 1
    summary = ", ".join(f"{n} into {k}" for k, n in sorted(counts.items(), key=lambda x: -x[1])[:5])
    return (f"I'll sort {len(moves)} files in {folder} by {by}: {summary or 'nothing to move'}. You can undo it later.",
            "\n".join(f"  {s.name}  ->  {d.parent.name}\\" for s, d in moves[:40]) + ("\n  ..." if len(moves) > 40 else ""))


@tool("organise_folder", "Tidy a folder (e.g. Downloads, Desktop) by moving its loose files into sub-folders by "
                         "type (Images, Documents, Installers...) or by month. Reversible with undo_organise.",
      {"folder": {"type": "string"}, "by": {"type": "string", "enum": ["type", "date"]}}, ["folder"],
      confirm=_organise_confirm)
def organise_folder(folder: str, by: str = "type"):
    root = _resolve(folder)
    moves = _plan(root, by)
    done = []
    for src, dst in moves:
        dst.parent.mkdir(exist_ok=True)
        target = dst
        n = 1
        while target.exists():
            target = dst.with_name(f"{dst.stem} ({n}){dst.suffix}")
            n += 1
        try:
            shutil.move(str(src), str(target))
            done.append([str(target), str(src)])
        except OSError:
            continue
    history = _load("organiser_undo.json", [])
    history.append({"time": dt.datetime.now().isoformat(timespec="seconds"), "folder": str(root), "moves": done})
    _save("organiser_undo.json", history[-10:])
    return f"Moved {len(done)} files into sub-folders of {root}."


@tool("undo_organise", "Undo the most recent folder organising, moving files back where they were.",
      confirm="I'll undo the last folder clean-up and move the files back.")
def undo_organise():
    history = _load("organiser_undo.json", [])
    if not history:
        return "There's nothing to undo."
    last = history.pop()
    back = 0
    for now_at, was_at in reversed(last["moves"]):
        if Path(now_at).exists() and not Path(was_at).exists():
            shutil.move(now_at, was_at)
            back += 1
    for sub in Path(last["folder"]).iterdir():
        if sub.is_dir() and not any(sub.iterdir()):
            sub.rmdir()
    _save("organiser_undo.json", history)
    return f"Moved {back} files back to {last['folder']}."


# ================================================================ expenses
EXPENSES = DATA / "expenses.csv"
FIELDS = ["date", "amount", "category", "note"]


def _expenses() -> list[dict]:
    if not EXPENSES.exists():
        return []
    with open(EXPENSES, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write_expenses(rows):
    DATA.mkdir(exist_ok=True)
    with open(EXPENSES, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(rows)


@tool("add_expense", "Log money spent. Categories like food, transport, shopping, bills, entertainment, health, "
                     "education, other.",
      {"amount": {"type": "number"}, "category": {"type": "string"}, "note": {"type": "string"},
       "date": {"type": "string", "description": "YYYY-MM-DD, default today"}},
      ["amount", "category"],
      confirm=lambda amount, category, note="", date=None:
          f"I'll log {amount:g} {config.CURRENCY} on {category}" + (f" for {note}" if note else "") + ".")
def add_expense(amount: float, category: str, note: str = "", date: str | None = None):
    rows = _expenses()
    rows.append({"date": date or dt.date.today().isoformat(), "amount": f"{float(amount):.2f}",
                 "category": category.lower().strip(), "note": note})
    _write_expenses(rows)
    month = dt.date.today().strftime("%Y-%m")
    total = sum(float(r["amount"]) for r in rows if r["date"].startswith(month))
    return f"Logged. Spent this month so far: {total:,.2f} {config.CURRENCY}."


@tool("expense_report", "Summarise spending for a period: totals by category, biggest items.",
      {"period": {"type": "string", "enum": ["today", "week", "month", "last_month", "year", "all"]},
       "category": {"type": "string"}})
def expense_report(period: str = "month", category: str | None = None):
    today = dt.date.today()
    start = {"today": today, "week": today - dt.timedelta(days=today.weekday()), "month": today.replace(day=1),
             "year": today.replace(month=1, day=1), "all": dt.date(1970, 1, 1),
             "last_month": (today.replace(day=1) - dt.timedelta(days=1)).replace(day=1)}[period]
    end = today.replace(day=1) - dt.timedelta(days=1) if period == "last_month" else today
    rows = [r for r in _expenses() if start <= dt.date.fromisoformat(r["date"]) <= end]
    if category:
        rows = [r for r in rows if category.lower() in r["category"]]
    if not rows:
        return "No expenses logged for that period."
    by_cat: dict[str, float] = {}
    for r in rows:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + float(r["amount"])
    total = sum(by_cat.values())
    top = sorted(rows, key=lambda r: -float(r["amount"]))[:3]
    return (f"Total {total:,.2f} {config.CURRENCY} over {len(rows)} entries ({start} to {end}).\nBy category: "
            + ", ".join(f"{k} {v:,.0f}" for k, v in sorted(by_cat.items(), key=lambda x: -x[1]))
            + "\nBiggest: " + "; ".join(f"{r['amount']} {r['category']} {r['note']} ({r['date']})" for r in top))


@tool("delete_expense", "Delete the most recent expense entry (or the latest one matching words).",
      {"match": {"type": "string"}},
      confirm=lambda match=None: "I'll delete the last expense" + (f" matching '{match}'." if match else "."))
def delete_expense(match: str | None = None):
    rows = _expenses()
    for i in range(len(rows) - 1, -1, -1):
        if not match or match.lower() in (rows[i]["note"] + rows[i]["category"]).lower():
            gone = rows.pop(i)
            _write_expenses(rows)
            return f"Deleted {gone['amount']} {gone['category']} {gone['note']} ({gone['date']})."
    return "No matching expense."


# ================================================================ habits & goals
def _streak(dates: list[str]) -> int:
    done = set(dates)
    day, n = dt.date.today(), 0
    if day.isoformat() not in done:
        day -= dt.timedelta(days=1)          # today not done yet doesn't break the streak
    while day.isoformat() in done:
        n += 1
        day -= dt.timedelta(days=1)
    return n


@tool("add_habit", "Start tracking a daily habit, optionally with a daily check-in time.",
      {"name": {"type": "string"}, "remind_at": {"type": "string", "description": "HH:MM 24h, optional"}},
      ["name"],
      confirm=lambda name, remind_at=None: f"I'll track the habit '{name}'" +
                                           (f" and check in with you at {remind_at} daily." if remind_at else "."))
def add_habit(name: str, remind_at: str | None = None):
    h = _load("habits.json", {})
    h[name.lower()] = {"remind_at": remind_at, "done": h.get(name.lower(), {}).get("done", [])}
    _save("habits.json", h)
    return f"Tracking '{name}'."


@tool("log_habit", "Mark a habit as done (or not done) for today or a given date.",
      {"name": {"type": "string"}, "done": {"type": "boolean"}, "date": {"type": "string"}}, ["name"],
      confirm=lambda name, done=True, date=None: f"I'll mark '{name}' as {'done' if done else 'not done'}"
                                                 f"{' for ' + date if date else ' today'}.")
def log_habit(name: str, done: bool = True, date: str | None = None):
    h = _load("habits.json", {})
    key = next((k for k in h if name.lower() in k or k in name.lower()), None)
    if not key:
        return f"No habit called {name}. Existing: {', '.join(h) or 'none'}."
    d = date or dt.date.today().isoformat()
    days = set(h[key]["done"])
    days.add(d) if done else days.discard(d)
    h[key]["done"] = sorted(days)
    _save("habits.json", h)
    return f"'{key}' streak: {_streak(h[key]['done'])} day(s)."


@tool("habit_status", "Show habits with current streaks and whether they're done today, plus goals and progress.")
def habit_status():
    h, g = _load("habits.json", {}), _load("goals.json", [])
    today = dt.date.today().isoformat()
    lines = [f"Habit '{k}': {'done today' if today in v['done'] else 'not yet today'}, streak {_streak(v['done'])} days, "
             f"{len([d for d in v['done'] if d >= (dt.date.today() - dt.timedelta(days=29)).isoformat()])}/30 in last month"
             for k, v in h.items()]
    lines += [f"Goal: {x['goal']} - {x['progress']}%" + (f", due {x['due']}" if x.get("due") else "") for x in g]
    return "\n".join(lines) or "No habits or goals yet."


@tool("remove_habit", "Stop tracking a habit.", {"name": {"type": "string"}}, ["name"],
      confirm=lambda name: f"I'll stop tracking '{name}' and delete its history.")
def remove_habit(name: str):
    h = _load("habits.json", {})
    key = next((k for k in h if name.lower() in k), None)
    if not key:
        return "No such habit."
    del h[key]
    _save("habits.json", h)
    return "Removed."


@tool("set_goal", "Add a goal or update its progress (0-100%).",
      {"goal": {"type": "string"}, "progress": {"type": "integer"}, "due": {"type": "string", "description": "YYYY-MM-DD"}},
      ["goal"],
      confirm=lambda goal, progress=None, due=None: f"I'll {'update' if progress is not None else 'add'} the goal "
                                                    f"'{goal}'" + (f" to {progress} percent" if progress is not None else "") + ".")
def set_goal(goal: str, progress: int | None = None, due: str | None = None):
    goals = _load("goals.json", [])
    g = next((x for x in goals if goal.lower() in x["goal"].lower() or x["goal"].lower() in goal.lower()), None)
    if not g:
        g = {"goal": goal, "progress": 0, "due": due, "added": dt.date.today().isoformat()}
        goals.append(g)
    if progress is not None:
        g["progress"] = max(0, min(100, int(progress)))
    if due:
        g["due"] = due
    goals = [x for x in goals if x["progress"] < 100 or x is g]
    _save("goals.json", goals)
    return f"Goal '{g['goal']}' at {g['progress']}%." + (" Congratulations on finishing it!" if g["progress"] == 100 else "")


# ================================================================ price watcher
def _extract_price(url: str) -> tuple[float | None, str]:
    """Find the current price and product name on a shop page (JSON-LD, meta tags, common shop selectors)."""
    from skills.web import _get
    from lxml import html as H
    html_text = ""
    try:
        html_text = _get(url).text
    except Exception:
        pass
    title, price = "", None
    if html_text:
        doc = H.fromstring(html_text)
        title = (doc.findtext(".//title") or "").strip()[:90]
        for s in doc.xpath('//script[@type="application/ld+json"]/text()'):
            m = re.search(r'"price"\s*:\s*"?([\d,]+(?:\.\d+)?)', s)
            if m:
                price = float(m.group(1).replace(",", ""))
                break
        if price is None:
            m = re.search(r'"priceAmount"\s*:\s*([\d.]+)', html_text)          # Amazon embedded JSON
            if m:
                price = float(m.group(1))
        if price is None:
            for xp in ['//meta[@itemprop="price"]/@content', '//meta[@property="product:price:amount"]/@content',
                       '//*[@id="corePriceDisplay_desktop_feature_div"]//span[@class="a-offscreen"]/text()',
                       '//*[@id="corePrice_feature_div"]//span[@class="a-offscreen"]/text()',
                       '//span[contains(@class,"priceToPay")]//span[@class="a-offscreen"]/text()',
                       '//span[contains(@class,"a-price-whole")]/text()', '//div[contains(@class,"Nx9bqj")]/text()',
                       '//div[contains(@class,"_30jeq3")]/text()']:
                vals = doc.xpath(xp)
                if vals:
                    m = re.search(r"[\d,]+(?:\.\d+)?", vals[0])
                    if m:
                        price = float(m.group(0).replace(",", ""))
                        break
    if price is None and config.TAVILY_API_KEY:          # page blocked us - fetch through Tavily, read with AI
        from skills.web import _page_text
        from core.brain import quick_llm
        text = _page_text(url, 6000)
        if text:
            ans = quick_llm("From this product page text, reply with ONLY the current selling price as a plain number "
                            f"(no currency, no commas), or NONE:\n{text}")
            m = re.search(r"\d+(?:\.\d+)?", ans.replace(",", ""))
            price = float(m.group(0)) if m and "NONE" not in ans.upper() else None
            title = title or text.split("\n")[0][:90]
    return price, title


@tool("watch_price", "Watch a product page (Amazon, Flipkart, etc.) and alert when the price drops, optionally "
                     "below a target price.",
      {"url": {"type": "string"}, "target_price": {"type": "number"}, "name": {"type": "string"}}, ["url"],
      confirm=lambda url, target_price=None, name=None:
          f"I'll watch the price of {name or 'that product'}" + (f" and alert you below {target_price:g}." if target_price else "."))
def watch_price(url: str, target_price: float | None = None, name: str | None = None):
    price, title = _extract_price(url)
    if price is None:
        return ("I couldn't read a price from that page - the product may be out of stock or the shop may be "
                "blocking automated access.")
    w = _load("price_watches.json", [])
    w.append({"url": url, "name": name or title or url, "target": target_price, "start": price, "last": price,
              "lowest": price, "added": dt.date.today().isoformat()})
    _save("price_watches.json", w)
    return f"Watching '{name or title}'. Current price {price:,.2f}. I'll check every few hours."


@tool("list_price_watches", "Show products being price-watched and their latest prices.")
def list_price_watches():
    w = _load("price_watches.json", [])
    return "\n".join(f"{i + 1}. {x['name']}: now {x['last']:,.0f} (started {x['start']:,.0f}, lowest {x['lowest']:,.0f}"
                     + (f", target {x['target']:,.0f}" if x.get("target") else "") + ")" for i, x in enumerate(w)) \
        or "No price watches."


@tool("remove_price_watch", "Stop watching a product (number from list_price_watches or words in its name).",
      {"match": {"type": "string"}}, ["match"], confirm=lambda match: f"I'll stop watching '{match}'.")
def remove_price_watch(match: str):
    w = _load("price_watches.json", [])
    keep = [x for i, x in enumerate(w) if not (match == str(i + 1) or match.lower() in x["name"].lower())]
    _save("price_watches.json", keep)
    return f"Removed {len(w) - len(keep)} watch(es)."


def check_prices() -> list[str]:
    """Called by the proactive loop. Returns alert messages."""
    w = _load("price_watches.json", [])
    alerts = []
    for x in w:
        price, _ = _extract_price(x["url"])
        if price is None:
            continue
        if price < x["last"] and (not x.get("target") or price <= x["target"]):
            alerts.append(f"Price drop, sir: {x['name'][:60]} is now {price:,.0f}, down from {x['last']:,.0f}"
                          + (" - below your target." if x.get("target") else "."))
        x["last"], x["lowest"] = price, min(x["lowest"], price)
        x["checked"] = dt.datetime.now().isoformat(timespec="minutes")
    _save("price_watches.json", w)
    return alerts


# ================================================================ packages
PACKAGE_QUERY = ('newer_than:14d (subject:(shipped OR dispatched OR "out for delivery" OR delivered OR "on its way" '
                 'OR "arriving" OR "has been delivered") OR from:(amazon OR flipkart OR myntra OR meesho OR delhivery OR '
                 'bluedart OR ekart OR dtdc OR swiggy OR blinkit OR zepto))')


@tool("track_packages", "Check Gmail for shipping/delivery emails from the last two weeks and report each order's status.")
def track_packages():
    from skills import google_services as gs
    if not gs.connected():
        return gs.NOT_SET_UP
    msgs = gs._list(PACKAGE_QUERY, 15)
    if not msgs:
        return "No shipping emails in the last two weeks."
    lines = "\n".join(gs._summary_line(m) for m in msgs)
    return ("Shipping-related emails, newest first (group by order; say what's delivered, out for delivery, or on the "
            f"way, with expected dates if mentioned):\n{lines}")
