"""Gmail cleanup (storage report, newsletters, unsubscribe, bulk archive/trash) + bill & subscription tracker.

Safety: starred and important emails are never archived or trashed; 'trash' is recoverable for 30 days;
nothing is ever permanently deleted (JARVIS doesn't even have that permission).
"""
import datetime as dt
import json
import re
import time
from email.utils import parseaddr

import config
from core.tools import tool
from skills import google_services as gs

PROTECT = " -is:starred -is:important"
BILLS = config.ROOT / "data" / "bills.json"


def _users():
    return gs._svc("gmail", "v1").users()


def _ids(query: str, cap: int = 5000) -> list[str]:
    ids, token = [], None
    while len(ids) < cap:
        r = _users().messages().list(userId="me", q=query, maxResults=500, pageToken=token).execute()
        ids += [m["id"] for m in r.get("messages", [])]
        token = r.get("nextPageToken")
        if not token:
            break
    return ids[:cap]


def _meta(ids: list[str], headers=("From", "Subject", "Date", "List-Unsubscribe", "List-Unsubscribe-Post")) -> dict:
    """Fetch message metadata in batches of 50 (much faster than one request per email)."""
    svc, out = gs._svc("gmail", "v1"), {}

    def cb(rid, resp, exc):
        if exc is None:
            out[rid] = resp
    for i in range(0, len(ids), 50):
        batch = svc.new_batch_http_request(callback=cb)
        for mid in ids[i:i + 50]:
            batch.add(svc.users().messages().get(userId="me", id=mid, format="metadata",
                                                 metadataHeaders=list(headers)), request_id=mid)
        batch.execute()
        time.sleep(0.25)                       # stay under Gmail's per-second quota
    return out


def _mb(n: float) -> str:
    return f"{n / 2**20:.1f} MB" if n < 2**30 else f"{n / 2**30:.2f} GB"


# ================================================================ cleanup
@tool("gmail_storage_report", "Analyse what's taking space in Gmail: biggest emails, attachment-heavy mail, "
                              "promotions/social counts, unread count. Use for 'clean up my inbox', 'free up email space'.")
@gs._guard
def gmail_storage_report():
    prof = _users().getProfile(userId="me").execute()
    big_ids = _ids("larger:5M", 400)
    big = _meta(big_ids, ("From", "Subject", "Date"))
    sizes = sorted(((m.get("sizeEstimate", 0), m) for m in big.values()), key=lambda x: -x[0])
    total_big = sum(s for s, _ in sizes)
    counts = {name: len(_ids(q, 5000)) for name, q in [
        ("unread", "is:unread"), ("promotions", "category:promotions"), ("social", "category:social"),
        ("updates", "category:updates"), ("promotions older than 1 year", "category:promotions older_than:1y"),
        ("with attachments over 1 MB", "has:attachment larger:1M")]}
    lines = [f"Mailbox: {prof.get('messagesTotal')} emails.",
             f"Emails over 5 MB: {len(sizes)}, together about {_mb(total_big)}."]
    lines += [f"  {i + 1}. {_mb(s)} - {gs._headers(m).get('from', '')[:40]} - {gs._headers(m).get('subject', '')[:60]}"
              for i, (s, m) in enumerate(sizes[:8])]
    lines += [f"{k}: {v}" for k, v in counts.items()]
    lines.append("Note: Google storage is shared with Drive and Photos, which I can't see. Biggest wins are usually "
                 "trashing large old attachments and old promotions. Trash empties itself after 30 days (or the user "
                 "can empty it in Gmail to free space immediately).")
    return "\n".join(lines)


@tool("find_newsletters", "Find newsletters and marketing senders (emails with an unsubscribe option), ranked by how "
                          "many they've sent recently.",
      {"limit": {"type": "integer", "description": "How many senders to list (default 12)"}})
@gs._guard
def find_newsletters(limit: int = 12):
    meta = _meta(_ids("unsubscribe newer_than:180d", 400))
    senders: dict[str, dict] = {}
    for m in meta.values():
        h = gs._headers(m)
        if "list-unsubscribe" not in h:
            continue
        name, addr = parseaddr(h.get("from", ""))
        s = senders.setdefault(addr.lower(), {"name": name or addr, "count": 0, "unread": 0,
                                              "one_click": "one-click" in h.get("list-unsubscribe-post", "").lower()})
        s["count"] += 1
        s["unread"] += "UNREAD" in m.get("labelIds", [])
    top = sorted(senders.items(), key=lambda x: -x[1]["count"])[:limit]
    if not top:
        return "No newsletters found in the last six months."
    return "Newsletters by volume (last 6 months):\n" + "\n".join(
        f"{i + 1}. {v['name']} <{a}>: {v['count']} emails ({v['unread']} unread)"
        + (" - one-click unsubscribe" if v["one_click"] else "") for i, (a, v) in enumerate(top))


def _unsub_header(sender: str):
    ids = _ids(f"from:{sender} unsubscribe", 5)
    for mid, m in _meta(ids).items():
        h = gs._headers(m)
        if "list-unsubscribe" in h:
            links = re.findall(r"<([^>]+)>", h["list-unsubscribe"])
            return links, "one-click" in h.get("list-unsubscribe-post", "").lower()
    return [], False


@tool("gmail_unsubscribe", "Unsubscribe from a newsletter/sender (uses the email's official unsubscribe link). "
                           "Optionally archive everything they've already sent.",
      {"sender": {"type": "string", "description": "Sender email address or name"},
       "archive_existing": {"type": "boolean"}}, ["sender"],
      confirm=lambda sender, archive_existing=False:
          f"I'll unsubscribe you from {sender}" + (" and archive their existing emails." if archive_existing else "."))
@gs._guard
def gmail_unsubscribe(sender: str, archive_existing: bool = False):
    import httpx
    links, one_click = _unsub_header(sender)
    https = next((l for l in links if l.startswith("https://")), None)
    result = ""
    if https and one_click:
        r = httpx.post(https, data={"List-Unsubscribe": "One-Click"}, timeout=20, follow_redirects=True)
        result = "Unsubscribed (one-click)." if r.status_code < 400 else f"The sender's server returned {r.status_code}."
    elif https:
        from skills.browser import browser_open
        browser_open(https)
        result = "Opened their unsubscribe page in Chrome - it may need one click to confirm."
    elif links and links[0].startswith("mailto:"):
        addr = links[0][7:].split("?")[0]
        try:
            gs._send(addr, "unsubscribe", "Please unsubscribe me from this list.")
            result = "Sent an unsubscribe email."
        except Exception as e:
            result = f"Couldn't send the unsubscribe email (Gmail may be over its storage limit): {e}"
    else:
        result = "That sender doesn't offer an unsubscribe link."
    if archive_existing:
        ids = _ids(f"from:{sender} in:inbox" + PROTECT, 5000)
        for i in range(0, len(ids), 1000):
            _users().messages().batchModify(userId="me", body={"ids": ids[i:i + 1000], "removeLabelIds": ["INBOX"]}).execute()
        result += f" Archived {len(ids)} existing emails."
    return result


def _bulk_confirm(query: str, action: str = "archive", limit: int = 2000):
    try:
        n = len(_ids(query + PROTECT, limit))
    except Exception:
        n = "matching"
    verb = {"archive": "archive", "trash": "move to Trash (recoverable for 30 days)", "mark_read": "mark as read"}[action]
    return (f"I'll {verb} {n} emails matching '{query}'. Starred and important emails are excluded.",
            f"Gmail search: {query}{PROTECT}")


@tool("gmail_bulk_action", "Archive, trash (recoverable 30 days) or mark-as-read many emails at once using a Gmail "
                           "search, e.g. 'category:promotions older_than:6m', 'from:swiggy', 'larger:10M older_than:2y'. "
                           "Starred/important emails are always excluded.",
      {"query": {"type": "string"}, "action": {"type": "string", "enum": ["archive", "trash", "mark_read"]},
       "limit": {"type": "integer", "description": "Max emails (default 2000)"}},
      ["query", "action"], confirm=_bulk_confirm)
@gs._guard
def gmail_bulk_action(query: str, action: str = "archive", limit: int = 2000):
    if not query.strip() or query.strip() in ("*", "in:anywhere", "in:inbox"):
        return "That search is too broad - please narrow it (e.g. by category, sender or age)."
    ids = _ids(query + PROTECT, min(limit, 5000))
    if not ids:
        return "No matching emails."
    u = _users()
    for i in range(0, len(ids), 1000):
        chunk = ids[i:i + 1000]
        if action == "archive":
            u.messages().batchModify(userId="me", body={"ids": chunk, "removeLabelIds": ["INBOX"]}).execute()
        elif action == "mark_read":
            u.messages().batchModify(userId="me", body={"ids": chunk, "removeLabelIds": ["UNREAD"]}).execute()
        else:
            svc = gs._svc("gmail", "v1")
            for j in range(0, len(chunk), 50):        # messages.trash (recoverable), 50 per batch request
                batch = svc.new_batch_http_request()
                for mid in chunk[j:j + 50]:
                    batch.add(svc.users().messages().trash(userId="me", id=mid))
                batch.execute()
                time.sleep(0.3)
    done = {"archive": "Archived", "mark_read": "Marked as read", "trash": "Moved to Trash"}[action]
    return f"{done} {len(ids)} emails." + (" Empty the Trash in Gmail to free the space right away." if action == "trash" else "")


# ================================================================ bills & subscriptions
BILL_QUERY = ('newer_than:{days}d -category:promotions -category:social (subject:(bill OR invoice OR statement OR '
              '"payment due" OR "due date" OR "due on" OR renewal OR renew OR subscription OR "auto-debit" OR autopay OR '
              '"payment reminder" OR premium OR EMI OR recharge) OR from:(netflix OR spotify OR "prime video" OR hotstar '
              'OR youtube OR airtel OR jio OR vodafone OR bescom OR hdfc OR icici OR sbi OR axis OR kotak OR lic OR '
              'apple OR google))')


def _bills() -> list[dict]:
    try:
        return json.loads(BILLS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _save_bills(b: list[dict]):
    BILLS.parent.mkdir(exist_ok=True)
    BILLS.write_text(json.dumps(b, indent=2, ensure_ascii=False), encoding="utf-8")


def roll_forward(b: dict) -> dict:
    """Move a recurring bill's due date into the future once it has passed."""
    if not b.get("due_date") or b.get("recurring") not in ("monthly", "yearly"):
        return b
    d = dt.date.fromisoformat(b["due_date"])
    while d < dt.date.today():
        if b["recurring"] == "monthly":
            d = (d.replace(day=1) + dt.timedelta(days=32)).replace(day=min(d.day, 28))
        else:
            d = d.replace(year=d.year + 1)
    b["due_date"] = d.isoformat()
    return b


@tool("scan_bills", "Scan Gmail for bills, statements, subscriptions and renewals and record due dates and amounts.",
      {"days": {"type": "integer", "description": "How far back to look (default 60)"}})
@gs._guard
def scan_bills(days: int = 60):
    from google.genai import types
    from skills.study import _client
    ids = _ids(BILL_QUERY.format(days=days), 80)
    if not ids:
        return "No bill-like emails found."
    meta = _meta(ids, ("From", "Subject", "Date"))
    lines = [f"[{mid}] {gs._headers(m).get('date', '')[:16]} | {gs._headers(m).get('from', '')[:50]} | "
             f"{gs._headers(m).get('subject', '')[:90]} | {m.get('snippet', '')[:200]}" for mid, m in meta.items()]
    prompt = (f"Today is {dt.date.today()}. From these emails, extract bills, credit card statements and subscriptions "
              "the user must pay or that will auto-renew. Skip marketing and payment confirmations that are already "
              'settled. JSON: {"bills": [{"name": "...", "amount": number or null, "currency": "INR", '
              '"due_date": "YYYY-MM-DD" or null, "recurring": "monthly"|"yearly"|null, "kind": "bill"|"subscription"|'
              '"card statement", "email_id": "..."}]}. One entry per bill (latest email only).\n\n' + "\n".join(lines))
    last = None
    client = _client()          # keep a reference - a temporary client is closed before the request finishes
    for model in config.GEMINI_RESEARCH_MODELS:
        try:
            r = client.models.generate_content(model=model, contents=prompt, config=types.GenerateContentConfig(
                response_mime_type="application/json", temperature=0.2))
            found = json.loads(r.text).get("bills", [])
            break
        except Exception as e:
            last, found = e, None
    if found is None:
        return f"Couldn't analyse the emails: {last}"
    existing = {(b["name"].lower(), b.get("due_date")): b for b in _bills()}
    for b in found:
        existing[(b["name"].lower(), b.get("due_date"))] = roll_forward(b | {"source": "gmail"})
    bills = list(existing.values())
    _save_bills(bills)
    return f"Found {len(found)} bills/subscriptions.\n" + list_bills(90)


@tool("list_bills", "List upcoming bills, statements and subscription renewals.",
      {"days": {"type": "integer", "description": "Look-ahead window in days (default 30)"}})
def list_bills(days: int = 30):
    today = dt.date.today()
    rows = []
    for b in [roll_forward(x) for x in _bills()]:
        due = dt.date.fromisoformat(b["due_date"]) if b.get("due_date") else None
        if due and not (today <= due <= today + dt.timedelta(days=days)):
            continue
        amt = f"{b['amount']:,.0f} {b.get('currency', 'INR')}" if b.get("amount") else "amount unknown"
        rows.append((due or dt.date.max, f"- {b['name']} ({b.get('kind', 'bill')}): {amt}, "
                                         + (f"due {due:%a %d %b}" if due else "no due date found")
                                         + (f", {b['recurring']}" if b.get("recurring") else "")))
    rows.sort()
    return "\n".join(r for _, r in rows) or f"No bills due in the next {days} days."


@tool("add_bill", "Manually add a bill or subscription to track.",
      {"name": {"type": "string"}, "amount": {"type": "number"}, "due_date": {"type": "string", "description": "YYYY-MM-DD"},
       "recurring": {"type": "string", "enum": ["monthly", "yearly", "none"]}}, ["name", "due_date"],
      confirm=lambda name, due_date, amount=None, recurring="none": f"I'll track {name}, due {due_date}"
                                                                      + (f", {recurring}." if recurring != "none" else "."))
def add_bill(name: str, due_date: str, amount: float | None = None, recurring: str = "none"):
    b = _bills()
    b.append({"name": name, "amount": amount, "currency": config.CURRENCY, "due_date": due_date,
              "recurring": None if recurring == "none" else recurring, "kind": "bill", "source": "manual"})
    _save_bills(b)
    return "Tracking it. I'll remind you three days before it's due."


@tool("remove_bill", "Stop tracking a bill/subscription.", {"name": {"type": "string"}}, ["name"],
      confirm=lambda name: f"I'll stop tracking {name}.")
def remove_bill(name: str):
    b = _bills()
    keep = [x for x in b if name.lower() not in x["name"].lower()]
    _save_bills(keep)
    return f"Removed {len(b) - len(keep)}."


def bills_due_soon(days: int = 3) -> list[dict]:
    today = dt.date.today()
    b = [roll_forward(x) for x in _bills()]
    _save_bills(b)
    return [x for x in b if x.get("due_date") and today <= dt.date.fromisoformat(x["due_date"]) <= today + dt.timedelta(days=days)]
