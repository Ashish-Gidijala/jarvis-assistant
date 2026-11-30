"""Only one JARVIS at a time. A second launch (e.g. clicking the Desktop icon while JARVIS is hidden in the tray)
just brings the running one's dashboard to the front and exits - two copies would talk over each other."""
import ctypes
import os
import threading

import config

MUTEX = "Local\\JARVIS_Assistant_Singleton"
SHOW_EVENT = "Local\\JARVIS_Assistant_Show"
_k = ctypes.windll.kernel32
_k.CreateMutexW.restype = ctypes.c_void_p
_k.CreateEventW.restype = ctypes.c_void_p
_k.OpenEventW.restype = ctypes.c_void_p
_k.SetEvent.argtypes = [ctypes.c_void_p]
_k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
_k.CloseHandle.argtypes = [ctypes.c_void_p]
_held = {"mutex": None}


def acquire() -> bool:
    """True if we're the only JARVIS. Otherwise asks the running one to show itself and returns False."""
    h = _k.CreateMutexW(None, False, MUTEX)
    if ctypes.GetLastError() == 183:                       # ERROR_ALREADY_EXISTS
        ev = _k.OpenEventW(0x0002, False, SHOW_EVENT)      # EVENT_MODIFY_STATE
        if ev:
            _k.SetEvent(ev)
            _k.CloseHandle(ev)
        _k.CloseHandle(h)
        return False
    _held["mutex"] = h                                     # held for the life of the process
    return True


def on_show_request(callback):
    """Run callback() whenever another launch asks us to come to the front."""
    ev = _k.CreateEventW(None, False, False, SHOW_EVENT)   # auto-reset

    def loop():
        while True:
            if _k.WaitForSingleObject(ev, 0xFFFFFFFF) == 0:
                try:
                    callback()
                except Exception as e:
                    print(f"  [show request failed: {e}]")
    threading.Thread(target=loop, daemon=True, name="show-request").start()


def kill_other_instances() -> int:
    """End any other JARVIS processes running from this folder (e.g. a duplicate started before this fix)."""
    import psutil
    me, root, n = os.getpid(), str(config.ROOT).lower(), 0
    parents = {p.pid for p in psutil.Process(me).parents()}
    for p in psutil.process_iter(["pid", "name", "cmdline", "cwd"]):
        try:
            if p.pid == me or p.pid in parents or not (p.info["name"] or "").lower().startswith("python"):
                continue
            cmd = " ".join(p.info["cmdline"] or []).lower()
            if "main.py" in cmd and (root in cmd or (p.info["cwd"] or "").lower() == root):
                p.kill()
                n += 1
        except Exception:
            continue
    return n
