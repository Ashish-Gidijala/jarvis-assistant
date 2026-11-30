"""Contacts book + WhatsApp messages (through the WhatsApp Desktop app)."""
import json
import os
import re
import subprocess
import time
import urllib.parse

import config
from core.tools import tool

CONTACTS = config.ROOT / "data" / "contacts.json"


def _load() -> dict:
    try:
        return json.loads(CONTACTS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save(c: dict):
    CONTACTS.parent.mkdir(exist_ok=True)
    CONTACTS.write_text(json.dumps(c, indent=2, ensure_ascii=False), encoding="utf-8")


def _find(name: str) -> tuple[str, dict] | None:
    c = _load()
    low = name.lower().strip()
    for key in c:
        if key.lower() == low:
            return key, c[key]
    for key in c:
        if low in key.lower() or key.lower() in low:
            return key, c[key]
    return None


def _phone(p: str) -> str:
    digits = re.sub(r"\D", "", p)
    if len(digits) == 10:                      # local Indian mobile -> add country code
        digits = config.DEFAULT_COUNTRY_CODE + digits
    return digits


@tool("save_contact", "Save or update a contact (name with phone number and/or email) in JARVIS's contact book.",
      {"name": {"type": "string"}, "phone": {"type": "string"}, "email": {"type": "string"},
       "relation": {"type": "string", "description": "e.g. mom, boss, friend - lets the user say 'message mom'"}},
      ["name"],
      confirm=lambda name, phone=None, email=None, relation=None:
          f"I'll save {name}" + (f" as your {relation}" if relation else "") + " in your contacts.")
def save_contact(name: str, phone: str | None = None, email: str | None = None, relation: str | None = None):
    c = _load()
    entry = c.get(name, {})
    if phone:
        entry["phone"] = _phone(phone)
    if email:
        entry["email"] = email
    if relation:
        entry["relation"] = relation
    c[name] = entry
    _save(c)
    return f"Saved {name}: {entry}"


@tool("find_contact", "Look up a saved contact's phone/email by name or relation (e.g. 'mom').",
      {"name": {"type": "string"}}, ["name"])
def find_contact(name: str):
    hit = _find(name) or next(((k, v) for k, v in _load().items() if v.get("relation", "").lower() == name.lower()), None)
    return f"{hit[0]}: {hit[1]}" if hit else f"No saved contact called {name}. Ask the user for the number, then save_contact."


@tool("send_whatsapp",
      "Send a WhatsApp message through the WhatsApp Desktop app. Needs a phone number: look it up with find_contact "
      "first, or ask the user.",
      {"phone": {"type": "string", "description": "Phone number with country code"},
       "message": {"type": "string"}, "name": {"type": "string", "description": "Recipient's name, for confirmation"}},
      ["phone", "message"],
      confirm=lambda phone, message, name=None: (f"I'll send a WhatsApp message to {name or phone}.",
                                                 f"To: {name or ''} +{_phone(phone)}\nMessage: {message}"))
def send_whatsapp(phone: str, message: str, name: str | None = None):
    import pyautogui
    num = _phone(phone)
    os.startfile(f"whatsapp://send?phone={num}&text={urllib.parse.quote(message)}")
    time.sleep(config.WHATSAPP_WAIT_SECONDS)    # let the app open the chat with the message typed in
    pyautogui.press("enter")
    return (f"Message sent to {name or '+' + num} (assuming WhatsApp opened the chat - "
            "if the number isn't on WhatsApp, the app will show an error).")


@tool("open_whatsapp_chat", "Open a WhatsApp chat with someone without sending anything.",
      {"phone": {"type": "string"}}, ["phone"], confirm="I'll open that WhatsApp chat.")
def open_whatsapp_chat(phone: str):
    os.startfile(f"whatsapp://send?phone={_phone(phone)}")
    return "Opened the chat."
