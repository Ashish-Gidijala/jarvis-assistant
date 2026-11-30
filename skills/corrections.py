"""Learning from corrections: "no, I meant the other one", "don't read the whole thing", "from now on..."
become short lasting rules that are part of every request, so the same mistake isn't repeated."""
import datetime as dt
import json
import re

import config
from core import ui
from core.tools import tool

PATH = config.ROOT / "data" / "learned_rules.json"
MAX_RULES = 25
CORRECTION = re.compile(
    r"^(no|nope|nah|wrong|not that|that'?s (wrong|not (it|right|what i))|i (said|meant|asked)|i didn'?t (ask|say|mean|want))\b|"
    r"\b(i meant|not what i (asked|meant|said|wanted)|you (got it wrong|misunderstood|keep|always|never)|"
    r"don'?t (do that|ever|always|keep|say|call|read|open|use|ask)|stop (doing|saying|calling|asking|reading|opening)|"
    r"from now on|next time|in future|in the future|every time|always (use|open|say|call|ask|read|give|check|play)|"
    r"never (use|open|say|call|ask|read|give|play)|i (prefer|told you|hate it when|don'?t like it when))\b", re.I)


def _load() -> list[dict]:
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _save(rules: list[dict]):
    PATH.parent.mkdir(exist_ok=True)
    PATH.write_text(json.dumps(rules, indent=1, ensure_ascii=False), encoding="utf-8")


def rules_for_prompt() -> str:
    rules = _load()
    if not rules:
        return ""
    return ("\nLessons from " + config.USER_TITLE + "'s past corrections - always follow these:\n"
            + "\n".join(f"- {r['rule']}" for r in rules[-MAX_RULES:]))


def learn_from(command: str, reply: str, prev: list[str]):
    """Runs after each exchange (background). If the user was correcting JARVIS or stating a lasting preference
    about how JARVIS should behave, distil it into one rule."""
    if not config.LEARN_CORRECTIONS or not CORRECTION.search(command):
        return
    from skills.people import _llm_json
    before = f"Previous request: {prev[0]}\nJARVIS's previous answer: {prev[1]}\n" if len(prev) == 2 else ""
    existing = "\n".join(f"- {r['rule']}" for r in _load()[-MAX_RULES:]) or "(none)"
    out = _llm_json(
        "You maintain the behaviour rules of a voice assistant (JARVIS) for its user, " + config.USER_TITLE + ".\n"
        f"{before}His new message: {command}\nJARVIS's reply to it: {reply}\n\nExisting rules:\n{existing}\n\n"
        "Is his new message correcting JARVIS's behaviour, or stating a LASTING preference about how JARVIS should "
        "act in future (not a one-off request, not a fact about the world)? If yes, write ONE short, general, "
        "actionable rule in the imperative (e.g. 'When he says \"play music\", use Spotify, not YouTube.' or 'Keep "
        "weather answers to one sentence.'). If it updates an existing rule, give that rule's exact text in "
        "\"replaces\". If it's not a lasting correction, rule = null.\n"
        'Return JSON: {"rule": "..." or null, "replaces": "" }')
    rule = (out or {}).get("rule") if isinstance(out, dict) else None
    if not rule or len(rule) < 8:
        return
    rules = [r for r in _load() if r["rule"] != (out.get("replaces") or "").strip()]
    if any(r["rule"].lower() == rule.lower() for r in rules):
        return
    rules.append({"rule": rule.strip(), "added": dt.date.today().isoformat(), "from": command[:200]})
    _save(rules[-MAX_RULES:])
    print(f"  [learned rule: {rule}]")
    ui.notice(f"Learned: {rule}")


@tool("list_learned_rules", "List the rules JARVIS has learned from the user's corrections and preferences.")
def list_learned_rules():
    rules = _load()
    if not rules:
        return "No learned rules yet - I pick them up when you correct me or say 'from now on...'."
    return "\n".join(f"{i + 1}. {r['rule']} (since {r['added']})" for i, r in enumerate(rules))


@tool("forget_rule", "Delete a learned rule (by number from list_learned_rules, or matching words; 'all' clears them).",
      {"match": {"type": "string"}}, ["match"])
def forget_rule(match: str):
    rules = _load()
    if match.strip().lower() == "all":
        _save([])
        return f"Cleared all {len(rules)} learned rules."
    if match.strip().isdigit() and 0 < int(match) <= len(rules):
        gone = rules.pop(int(match) - 1)
        _save(rules)
        return f"Forgot: {gone['rule']}"
    keep = [r for r in rules if match.lower() not in r["rule"].lower()]
    _save(keep)
    return f"Forgot {len(rules) - len(keep)} rule(s)." if len(keep) < len(rules) else "No rule matched."
