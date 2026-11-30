"""Offers: break down CTC into real take-home pay (Indian new tax regime), compare offers on year-1 and steady-state
value, benchmark against the market (AmbitionBox / Glassdoor / levels.fyi via search), and write a negotiation script.
Numbers are estimates - the tax rules used are stated so he can verify with HR / a CA.
"""
import datetime as dt
import json
import re
from pathlib import Path

import config
from core import events
from core.tools import tool

OUT = Path.home() / "Documents" / "JARVIS Career"
TAX_RULES = ("New tax regime (FY 2025-26 slabs): 0-4L nil, 4-8L 5%, 8-12L 10%, 12-16L 15%, 16-20L 20%, 20-24L 25%, "
             ">24L 30%; standard deduction Rs 75,000; Sec 87A rebate makes taxable income up to Rs 12L tax-free (with "
             "marginal relief); 4% cess; surcharge 10% above 50L, 15% above 1Cr.")
SLABS = [(400000, 0.0), (800000, 0.05), (1200000, 0.10), (1600000, 0.15), (2000000, 0.20), (2400000, 0.25), (float("inf"), 0.30)]


def income_tax(gross: float) -> float:
    """Annual income tax for salaried income under the new regime (estimate)."""
    taxable = max(0.0, gross - 75000)
    tax, prev = 0.0, 0.0
    for limit, rate in SLABS:
        if taxable > prev:
            tax += (min(taxable, limit) - prev) * rate
        prev = limit
    if taxable <= 1200000:
        tax = 0.0
    else:
        tax = min(tax, taxable - 1200000)                       # marginal relief just above 12L
    if taxable > 10000000:
        tax *= 1.15
    elif taxable > 5000000:
        tax *= 1.10
    return round(tax * 1.04)


def _pt(location: str) -> int:
    loc = (location or "").lower()
    return 0 if any(x in loc for x in ("delhi", "gurgaon", "gurugram", "noida", "haryana", "remote")) else 2500


def breakdown(o: dict) -> dict:
    """o: company, ctc, fixed, variable, joining_bonus, relocation, esops_value_per_year, basic, employer_pf_in_ctc,
    gratuity_in_ctc, location, insurance_in_ctc, other_in_ctc"""
    ctc = float(o.get("ctc") or 0)
    variable = float(o.get("variable") or 0)
    fixed = float(o.get("fixed") or 0) or max(0.0, ctc - variable - float(o.get("esops_value_per_year") or 0)
                                                - float(o.get("joining_bonus") or 0))
    basic = float(o.get("basic") or 0) or fixed * 0.5
    emp_pf = basic * 0.12
    employer_pf = emp_pf if o.get("employer_pf_in_ctc", True) else 0.0
    gratuity = basic * 0.0481 if o.get("gratuity_in_ctc", True) else 0.0
    other = float(o.get("insurance_in_ctc") or 0) + float(o.get("other_in_ctc") or 0)
    cash_fixed = fixed - employer_pf - gratuity - other           # what actually becomes salary
    pt = _pt(o.get("location", ""))
    tax_fixed = income_tax(cash_fixed)
    monthly = (cash_fixed - emp_pf - pt - tax_fixed) / 12
    jb = float(o.get("joining_bonus") or 0) + float(o.get("relocation") or 0)
    vprob = float(o.get("variable_payout_pct", 80)) / 100
    tax_y1 = income_tax(cash_fixed + variable * vprob + jb)
    year1_cash = cash_fixed + variable * vprob + jb - emp_pf - pt - tax_y1
    steady_cash = cash_fixed + variable * vprob - emp_pf - pt - income_tax(cash_fixed + variable * vprob)
    esop = float(o.get("esops_value_per_year") or 0) * (0.5 if o.get("startup") else 0.85)   # risk-adjusted
    return {"company": o.get("company", "?"), "ctc": round(ctc), "fixed": round(fixed), "variable": round(variable),
            "monthly_in_hand": round(monthly), "year1_take_home": round(year1_cash),
            "steady_take_home": round(steady_cash), "year1_total_value": round(year1_cash + emp_pf + employer_pf + esop),
            "steady_total_value": round(steady_cash + emp_pf + employer_pf + esop), "pf_savings_per_year": round(emp_pf + employer_pf),
            "tax_year1": tax_y1, "assumptions": {"basic": round(basic), "variable_payout": f"{vprob:.0%}",
                                                "esop_risk_discount": "50%" if o.get("startup") else "15%",
                                                "professional_tax": pt}}


def _lakh(x: float) -> str:
    return f"Rs {x / 100000:.2f}L" if abs(x) >= 100000 else f"Rs {x:,.0f}"


def _parse_offers(text: str) -> list[dict]:
    from skills.research_pro import _llm
    out = _llm("Extract every job offer described below into JSON (amounts in rupees per year as numbers; 'LPA' = lakh "
               "per annum = 100000; unknown = null). Fields: company, role, location, ctc, fixed, variable, "
               "variable_payout_pct (expected % of variable actually paid, default 80), joining_bonus, relocation, "
               "esops_value_per_year (total grant value / vesting years), basic, employer_pf_in_ctc (bool, default "
               "true), gratuity_in_ctc (bool, default true), insurance_in_ctc, startup (bool), wfh (remote/hybrid/"
               "office), notice_buyout, growth_notes, other_perks.\nReturn {\"offers\": [...]}.\n\nTEXT:\n" + text,
               json_mode=True, max_tokens=2500)
    return (out or {}).get("offers", [])


def _market(company: str, role: str, exp: str) -> str:
    from skills.web import search
    snippets = []
    for q in (f"{company} {role} salary India AmbitionBox", f"{company} {role} salary levels.fyi India",
              f"{role} salary Bengaluru {exp} {dt.date.today().year}"):
        try:
            snippets += [f"{r['title']} | {r['url']} | {r['snippet'][:300]}" for r in search(q, 4)]
        except Exception:
            pass
    return "\n".join(snippets[:12])


@tool("compare_offers",
      "Break down and compare job offers: real monthly in-hand pay after Indian income tax, PF and professional tax, "
      "year-1 vs steady-state value (joining bonus, variable, ESOPs risk-adjusted), market salary benchmarks, and a "
      "recommendation. Paste or describe the offers (CTC, fixed/variable, bonus, ESOPs, location). Saved as a report.",
      {"offers": {"type": "string", "description": "Offer details as text (one or more offers)"},
       "use_council": {"type": "boolean", "description": "Also convene the council to debate the decision"}},
      ["offers"])
def compare_offers(offers: str, use_council: bool = False):
    events.progress("Crunching the numbers.")
    parsed = _parse_offers(offers)
    if not parsed:
        return "I couldn't read any offers from that - give me the company and CTC at least."
    rows = [{**breakdown(o), "role": o.get("role", ""), "wfh": o.get("wfh"), "growth": o.get("growth_notes"),
             "perks": o.get("other_perks")} for o in parsed]
    from skills.job_finder import profile
    p = profile()
    exp = f"{p.get('years_experience', 0)} years experience"
    market = {r["company"]: _market(r["company"], r["role"] or (p.get("target_roles") or ["software engineer"])[0], exp)
              for r in rows}
    from skills.research_pro import _llm
    facts = []
    for key, label in (("monthly_in_hand", "monthly in-hand (fixed pay only)"), ("year1_take_home", "year-1 cash take-home"),
                       ("steady_take_home", "yearly cash take-home after year 1"),
                       ("steady_total_value", "yearly total value incl. PF and risk-adjusted ESOPs")):
        best = max(rows, key=lambda r: r[key])
        facts.append(f"- {label}: " + ", ".join(f"{r['company']} {_lakh(r[key])}" for r in rows) +
                     (f" -> {best['company']} is higher" if len(rows) > 1 else ""))
    analysis = _llm(f"You are a sharp, honest compensation advisor in India. Candidate: {p.get('summary', '')}.\n"
                    "AUTHORITATIVE COMPUTED FACTS (never contradict these; explain trade-offs between them):\n"
                    + "\n".join(facts) + "\n"
                    f"Computed breakdowns (rupees/year unless monthly): {json.dumps(rows)}\nTax rules used: {TAX_RULES}\n"
                    f"Market data snippets per company (may be noisy; cite ranges only if supported):\n"
                    + "\n".join(f"## {k}\n{v}" for k, v in market.items()) +
                    "\n\nWrite Markdown: '## Bottom line' (3 spoken sentences: which offer wins and why, in numbers), "
                    "'## Side by side' (a table: CTC, fixed, monthly in-hand, year-1 take-home, steady take-home, "
                    "ESOP value, WFH), '## Market check' (is each offer below/at/above market, with the evidence), "
                    "'## Beyond money' (learning, brand, growth, stability, team - from what's known), '## Negotiation "
                    "levers' (what to ask each company for, specific amounts), '## Caveats'. Don't invent facts.",
                    big=True, max_tokens=3500)
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"Offer comparison {dt.date.today()}.md"
    path.write_text(f"# Offer comparison - {dt.date.today():%d %B %Y}\n\n{analysis}\n\n---\nTax assumptions: {TAX_RULES}\n"
                    f"Computed: {json.dumps(rows, indent=1)}", encoding="utf-8")
    bottom = analysis.split("## Bottom line", 1)[-1].split("##", 1)[0].strip()
    quick = "; ".join(f"{r['company']}: CTC {_lakh(r['ctc'])}, about {_lakh(r['monthly_in_hand'])}/month in hand, "
                      f"year-1 take-home {_lakh(r['year1_take_home'])}" for r in rows)
    out = f"{quick}.\n{bottom}\nFull comparison saved to {path}."
    if use_council and len(rows) > 1:
        from skills.council import ask_council
        out += "\n" + ask_council(f"Which job offer should {config.USER_NAME} accept? {json.dumps(rows)}. Context: {analysis[:2500]}",
                                  research=False)
    return out


@tool("offer_take_home", "Quick: what's the monthly in-hand salary for a CTC (Indian new tax regime estimate)?",
      {"ctc_lpa": {"type": "number", "description": "CTC in lakhs per annum"},
       "variable_lpa": {"type": "number"}, "location": {"type": "string"}}, ["ctc_lpa"])
def offer_take_home(ctc_lpa: float, variable_lpa: float = 0, location: str = "Bengaluru"):
    b = breakdown({"company": "offer", "ctc": ctc_lpa * 100000, "variable": variable_lpa * 100000, "location": location})
    tax = income_tax(b["fixed"] - b["assumptions"]["basic"] * (0.12 + 0.0481))
    return (f"For {ctc_lpa} LPA ({variable_lpa} variable) in {location}: about {_lakh(b['monthly_in_hand'])} per month in hand "
            f"after income tax ({_lakh(tax)} a year on the fixed pay), your PF contribution and professional tax. Another "
            f"{_lakh(b['pf_savings_per_year'])} a year goes into PF as savings. Assumes basic = 50% of fixed and employer PF "
            f"+ gratuity inside the CTC. Tax: {TAX_RULES.split(';')[0]}.")


@tool("negotiation_script",
      "Write a salary negotiation plan for an offer: the number to ask for (anchored on market data and competing "
      "offers), a polite email, a phone-call script with responses to pushback, and what else to trade for.",
      {"company": {"type": "string"}, "offer": {"type": "string", "description": "Current offer details"},
       "leverage": {"type": "string", "description": "Competing offers, special skills, deadlines"},
       "target": {"type": "string", "description": "What he'd like, if he knows"}}, ["company", "offer"])
def negotiation_script(company: str, offer: str, leverage: str = "", target: str = ""):
    from skills.research_pro import _llm
    from skills.job_finder import profile
    p = profile()
    parsed = _parse_offers(f"{company}: {offer}")
    b = breakdown(parsed[0]) if parsed else {}
    market = _market(company, (parsed[0].get("role") if parsed else "") or (p.get("target_roles") or ["engineer"])[0],
                     f"{p.get('years_experience', 0)} years")
    md = _llm(f"Write a salary negotiation plan (Markdown) for {p.get('name') or config.USER_NAME} with {company}.\n"
              f"Offer: {offer}\nComputed: {json.dumps(b)}\nLeverage: {leverage or 'none stated'}\nHis target: {target or 'not stated'}\n"
              f"Candidate: {p.get('summary', '')}\nMarket snippets:\n{market}\n\nSections: '## The ask' (one specific number "
              "+ the justification, realistic for India), '## Email' (short, warm, confident, ready to send), '## Call script' "
              "(opening line, the ask, 4 likely pushbacks with responses), '## If they can't move on base' (joining bonus, "
              "relocation, earlier review, WFH, start date, learning budget), '## Don'ts'. Never suggest lying about offers.",
              big=True, max_tokens=2500)
    OUT.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w ]", "", company)[:30]
    path = OUT / f"Negotiation - {safe} {dt.date.today()}.md"
    path.write_text(md, encoding="utf-8")
    ask = md.split("## The ask", 1)[-1].split("##", 1)[0].strip()[:400]
    return f"Negotiation plan saved to {path}. The ask: {ask}"
