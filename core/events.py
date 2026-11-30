"""Things that happen in the background (reminders, warnings) and need to be spoken."""
import queue
import threading

announcements: "queue.Queue[str]" = queue.Queue()
_local = threading.local()          # .background = True inside background tasks
_held: list[str] = []               # alerts kept while the user is away from the laptop (presence mode)
_hold = threading.Event()


def in_background() -> bool:
    return getattr(_local, "background", False)


def set_background(on: bool):
    _local.background = on


def announce(text: str):
    if _hold.is_set():
        _held.append(text)
    else:
        announcements.put(text)


def hold(on: bool) -> list[str]:
    """Presence mode: while the user is away, keep alerts instead of speaking to an empty room.
    hold(False) returns what was kept."""
    if on:
        _hold.set()
        return []
    _hold.clear()
    out = list(_held)
    _held.clear()
    return out


# Tools that run their own multi-step loops (missions, computer control) ask permission through this.
_confirm_fn = None


def set_confirm(fn):
    global _confirm_fn
    _confirm_fn = fn


def confirm(spoken: str, detail: str = "") -> bool:
    if in_background():                 # background tasks never interrupt the user to ask
        getattr(_local, "denied", []).append(spoken)
        return False
    return bool(_confirm_fn and _confirm_fn(spoken, detail))


def current_confirm():
    if in_background():
        return lambda spoken, detail="": confirm(spoken, detail)
    return _confirm_fn or (lambda *a: False)


# Long-running tools (e.g. research) call progress("...") to speak a status update right away.
_progress_fn = print


def set_progress(fn):
    global _progress_fn
    _progress_fn = fn


def progress(text: str):
    if in_background():                 # background work stays quiet
        return
    try:
        _progress_fn(text)
    except Exception:
        pass


# Tools that need to record the user's voice (voice enrolment) use this; main.py provides it.
_listen_fn = None


def set_listen(fn):
    global _listen_fn
    _listen_fn = fn


def listen_once(timeout: float = 8.0):
    return _listen_fn(timeout) if _listen_fn else None
