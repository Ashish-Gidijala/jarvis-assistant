"""Stock portfolio tracker: holdings, live P&L, daily move alerts."""
import datetime as dt
import json

import config
from core.tools import tool

PORTFOLIO = config.ROOT / "data" / "portfolio.json"


def _load() -> list[dict]:
    try:
        return json.loads(PORTFOLIO.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _save(h: list[dict]):
    PORTFOLIO.parent.mkdir(exist_ok=True)
    PORTFOLIO.write_text(json.dumps(h, indent=2, ensure_ascii=False), encoding="utf-8")


@tool("add_holding", "Add shares to the portfolio (or more of an existing holding - average price is recalculated).",
      {"company": {"type": "string"}, "quantity": {"type": "number"},
       "avg_price": {"type": "number", "description": "Average buy price per share"}},
      ["company", "quantity", "avg_price"])
def add_holding(company: str, quantity: float, avg_price: float):
    from skills.web import resolve_symbol
    found = resolve_symbol(company)
    if not found:
        return f"Couldn't find a listed stock called {company}."
    sym, name = found
    h = _load()
    cur = next((x for x in h if x["symbol"] == sym), None)
    if cur:
        total = cur["qty"] + quantity
        cur["avg"] = (cur["qty"] * cur["avg"] + quantity * avg_price) / total
        cur["qty"] = total
    else:
        h.append({"symbol": sym, "name": name, "qty": quantity, "avg": avg_price})
    _save(h)
    return f"Portfolio: {name} ({sym}) - {cur['qty'] if cur else quantity:g} shares."


@tool("remove_holding", "Remove a holding, or reduce it by a number of shares sold.",
      {"company": {"type": "string"}, "quantity": {"type": "number", "description": "Shares sold (omit = remove all)"}},
      ["company"], confirm=lambda company, quantity=None: None if quantity else f"I'll remove {company} from your portfolio.")
def remove_holding(company: str, quantity: float | None = None):
    h = _load()
    cur = next((x for x in h if company.lower() in x["name"].lower() or company.upper() in x["symbol"]), None)
    if not cur:
        return f"{company} isn't in your portfolio."
    if quantity and quantity < cur["qty"]:
        cur["qty"] -= quantity
        msg = f"{cur['name']}: {cur['qty']:g} shares left."
    else:
        h.remove(cur)
        msg = f"Removed {cur['name']}."
    _save(h)
    return msg


def snapshot() -> tuple[list[dict], dict]:
    from skills.web import quote
    rows, tot = [], {"value": 0.0, "cost": 0.0, "day": 0.0}
    for x in _load():
        try:
            q = quote(x["symbol"])
        except Exception:
            continue
        value, cost = q["price"] * x["qty"], x["avg"] * x["qty"]
        day = (q["price"] - (q["prev"] or q["price"])) * x["qty"]
        rows.append({**x, **q, "value": value, "pnl": value - cost, "pnl_pct": (value - cost) / cost * 100 if cost else 0,
                     "day": day})
        tot["value"] += value
        tot["cost"] += cost
        tot["day"] += day
    return rows, tot


@tool("portfolio_status", "Show the stock portfolio: current value, today's change, total profit/loss per holding.")
def portfolio_status():
    rows, t = snapshot()
    if not rows:
        return "Your portfolio is empty. Tell me what you hold (company, shares, average price)."
    lines = [f"- {r['name']} ({r['symbol']}): {r['qty']:g} @ {r['price']:,.2f}, today {r['change_pct']:+.2f}%, "
             f"P&L {r['pnl']:+,.0f} ({r['pnl_pct']:+.1f}%)" for r in sorted(rows, key=lambda r: -r["value"])]
    pnl = t["value"] - t["cost"]
    return (f"Portfolio value {t['value']:,.0f} {config.CURRENCY}; today {t['day']:+,.0f}; overall P&L {pnl:+,.0f} "
            f"({pnl / t['cost'] * 100 if t['cost'] else 0:+.1f}%).\n" + "\n".join(lines))


def market_open() -> bool:
    now = dt.datetime.now()
    return now.weekday() < 5 and dt.time(9, 15) <= now.time() <= dt.time(15, 30)


def big_moves() -> list[tuple[str, str]]:
    """(key, message) for holdings that moved more than STOCK_ALERT_PCT today."""
    rows, _ = snapshot()
    today = dt.date.today().isoformat()
    return [(f"stock:{r['symbol']}:{today}:{'up' if r['change_pct'] > 0 else 'down'}",
             f"Sir, {r['name']} is {'up' if r['change_pct'] > 0 else 'down'} {abs(r['change_pct']):.1f}% today, "
             f"at {r['price']:,.2f}.") for r in rows if abs(r["change_pct"]) >= config.STOCK_ALERT_PCT]
