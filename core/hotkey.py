"""Global keyboard shortcuts: push-to-talk (listen now) and screen-grab (select part of the screen).

Detects the physical key (virtual-key code) rather than the typed character, because with Ctrl held
Windows turns letters into control characters, which breaks ordinary hotkey matching.
"""
import threading

import config

pressed = threading.Event()          # push-to-talk (also set by clap-to-wake and the point-up gesture)
snip_pressed = threading.Event()     # screen grab

_MODS = {"ctrl": {"ctrl", "ctrl_l", "ctrl_r"}, "alt": {"alt", "alt_l", "alt_r", "alt_gr"},
         "shift": {"shift", "shift_l", "shift_r"}, "win": {"cmd", "cmd_l", "cmd_r"}}


def _parse(spec: str) -> tuple[set[str], int]:
    """'<ctrl>+<alt>+j' -> ({'ctrl','alt'}, virtual-key code of J)."""
    parts = [p.strip("<> ").lower() for p in spec.split("+")]
    key = parts[-1]
    vk = ord(key.upper()) if len(key) == 1 else {"space": 0x20, "f12": 0x7B, "f11": 0x7A, "f10": 0x79}.get(key, 0)
    return set(parts[:-1]), vk


def start_hotkey(voice=None):
    from pynput import keyboard
    bindings = []
    if config.HOTKEY:
        bindings.append((*_parse(config.HOTKEY), "listen"))
    if getattr(config, "SNIP_HOTKEY", None):
        bindings.append((*_parse(config.SNIP_HOTKEY), "snip"))
    if not bindings:
        return
    held: set[str] = set()

    def fire(what):
        if what == "listen":
            if voice is not None and voice.speaking.is_set():
                voice.stop()                  # pressing it while speaking also cuts the speech short
            pressed.set()
        else:
            snip_pressed.set()

    def on_press(k):
        n = getattr(k, "name", None)
        if n:
            for mod, names in _MODS.items():
                if n in names:
                    held.add(mod)
            for mods, vk, what in bindings:
                if vk == 0x20 and n == "space" and mods <= held:
                    fire(what)
            return
        for mods, vk, what in bindings:
            if getattr(k, "vk", None) == vk and mods <= held:
                fire(what)

    def on_release(k):
        n = getattr(k, "name", None)
        if n:
            for mod, names in _MODS.items():
                if n in names:
                    held.discard(mod)

    try:
        listener = keyboard.Listener(on_press=on_press, on_release=on_release)
        listener.daemon = True
        listener.start()
    except Exception as e:
        print(f"  [hotkeys unavailable: {e}]")


def chime():
    """Short 'listening' tone, played in the background."""
    def _beep():
        try:
            import winsound
            winsound.Beep(1046, 70)
            winsound.Beep(1568, 90)
        except Exception:
            pass
    threading.Thread(target=_beep, daemon=True).start()
