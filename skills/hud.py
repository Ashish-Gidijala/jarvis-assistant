"""Switch between the full dashboard and the mini floating HUD, and toggle the see-through HUD overlay."""
import json

import config
from core.tools import tool

STATE = config.ROOT / "data" / "hud_overlay.json"


def overlay_wanted() -> bool:
    try:
        return bool(json.loads(STATE.read_text(encoding="utf-8")).get("on"))
    except (OSError, json.JSONDecodeError):
        return bool(getattr(config, "HUD_OVERLAY", True))


@tool("mini_hud", "Switch to the small floating arc-reactor HUD in the screen corner (on=true) or back to the full "
                  "dashboard (on=false).",
      {"on": {"type": "boolean"}}, ["on"],
      confirm=lambda on: "I'll switch to the mini HUD." if on else "I'll open the full dashboard.")
def mini_hud(on: bool):
    from core import ui
    if not ui.show_mini(on):
        return "The dashboard isn't running (console mode), so there's no HUD to switch."
    return "Mini HUD on - click it to bring back the dashboard." if on else "Full dashboard open."


@tool("hud_overlay",
      "Show or hide the see-through HUD overlay at the top-right of the screen (live voice waveform, clock, CPU/RAM/GPU/"
      "battery gauges, next calendar event, alerts, background-task progress). It's click-through, so it never gets "
      "in the way. compact=true hides the gauges.",
      {"on": {"type": "boolean"}, "compact": {"type": "boolean"}}, ["on"])
def hud_overlay(on: bool, compact: bool | None = None):
    from core import ui
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps({"on": bool(on)}), encoding="utf-8")
    if not ui.show_overlay(on):
        return "The overlay needs the dashboard mode (it isn't running in console mode)."
    if compact is not None:
        ui._js("compact", bool(compact))
    return ("HUD overlay online, top right. It's click-through, so it won't get in your way." if on else
            "HUD overlay off.")
