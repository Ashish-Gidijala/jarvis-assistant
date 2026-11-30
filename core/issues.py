"""A small diary of things that went wrong (tool errors, failed services, retries, fallbacks) for the nightly
self-review. Lines printed with "failed" / "Traceback" are captured too."""
import datetime as dt
import json
import sys
import threading

import config

PATH = config.ROOT / "data" / "issues.jsonl"
_lock = threading.Lock()
_KEYS = ("failed", "Traceback", "rate-limited", "unavailable", "claimed an action", "loading all tools",
         "Error while running", "DENIED", "couldn't")


def log_issue(kind: str, **data):
    try:
        with _lock:
            PATH.parent.mkdir(exist_ok=True)
            with PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"t": dt.datetime.now().isoformat(timespec="seconds"), "kind": kind,
                                    **{k: str(v)[:600] for k, v in data.items()}}, ensure_ascii=False) + "\n")
    except Exception:
        pass


def since(when: str) -> list[dict]:
    out = []
    try:
        for line in PATH.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e["t"] >= when:
                out.append(e)
    except OSError:
        pass
    return out


class _Tee:
    """Wraps stdout: everything still prints; problem lines are also logged."""

    def __init__(self, inner):
        self.inner = inner
        self._buf = ""

    def write(self, s):
        try:
            self._buf += s
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                if any(k in line for k in _KEYS) and "[smoke]" not in line:
                    log_issue("log", line=line.strip())
        except Exception:
            pass
        return self.inner.write(s)

    def flush(self):
        return self.inner.flush()

    def __getattr__(self, name):
        return getattr(self.inner, name)


def install():
    if sys.stdout is not None and not isinstance(sys.stdout, _Tee):
        sys.stdout = _Tee(sys.stdout)
