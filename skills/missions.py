"""Missions: multi-step goals ('plan a weekend trip to Goa under 15,000') that JARVIS researches and works through
with all its tools, then writes up as a report. Actions inside the mission still ask permission as usual."""
import datetime as dt
import re
from pathlib import Path

import config
from core.events import current_confirm, progress
from core.tools import tool, GROUP_KEYWORDS

MISSIONS = Path.home() / "Documents" / "JARVIS Missions"
BRIEF = """MISSION from Mr. Ashish: {goal}

Work through this autonomously, step by step:
1. Break it into sub-tasks. 2. Research with web_search / read_webpage / deep_research (and the browser tools to
compare live prices on sites). 3. Use other tools where they help (calendar, notes, reminders, documents).
4. NEVER book, buy, pay or send anything - prepare it for the user instead.
5. When finished, reply with a complete, well-organised Markdown report: '## Summary' (3 spoken sentences first),
then the plan/findings with specifics (names, prices, times, links), options compared, and '## Next steps'.
Be concrete and realistic; say clearly when something couldn't be verified.""".replace("Mr. Ashish", config.USER_TITLE)


@tool("run_mission", "Take on a big multi-step goal - research, compare, plan and write it up (e.g. trip planning, "
                     "buying decisions, event planning, learning plans). Takes a few minutes.",
      {"goal": {"type": "string"}}, ["goal"],
      confirm=lambda goal: f"I'll start the mission: {goal}. It may take a few minutes and I'll keep you posted.")
def run_mission(goal: str):
    from core.brain import Brain
    progress("Mission accepted. Beginning research.")
    worker = Brain()
    from skills.protocols import _persona
    report = worker.think(BRIEF.format(goal=goal), _persona["name"], current_confirm(), max_steps=28,
                          groups=set(GROUP_KEYWORDS) - {"power", "cleanup"})
    MISSIONS.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w\- ]", "", goal)[:60].strip() or "mission"
    path = MISSIONS / f"{dt.datetime.now():%Y-%m-%d %H%M} {safe}.md"
    path.write_text(f"# Mission: {goal}\n\n*{dt.datetime.now():%d %B %Y, %I:%M %p}*\n\n{report}", encoding="utf-8")
    summary = report.split("## Summary", 1)[-1].split("\n##", 1)[0].strip() if "## Summary" in report else report[:600]
    return f"Mission report saved to {path}\nSummary: {summary[:1200]}"
