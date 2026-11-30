"""Background health monitor: warns about low battery, high CPU/RAM, low disk space."""
import threading
import time

import psutil

from core.events import announce


def _loop():
    warned_battery: set[int] = set()
    cpu_high = 0
    last_ram = last_disk = 0.0
    while True:
        b = psutil.sensors_battery()
        if b:
            if b.power_plugged:
                warned_battery.clear()
            else:
                for level in (20, 10, 5):
                    if b.percent <= level and level not in warned_battery:
                        warned_battery.update(l for l in (20, 10, 5) if l >= level)
                        announce(f"Sir, battery is at {b.percent:.0f} percent. "
                                 + ("I'd plug in the charger soon." if level > 5 else "Please plug in immediately."))
                        break

        cpu = psutil.cpu_percent(interval=1)
        cpu_high = cpu_high + 1 if cpu > 90 else 0
        if cpu_high == 5:                       # ~5 minutes sustained
            announce("Sir, the processor has been above 90 percent for a few minutes. "
                     "Ask me for the top processes if you'd like to know why.")

        now = time.time()
        if psutil.virtual_memory().percent > 92 and now - last_ram > 1800:
            last_ram = now
            announce("Sir, memory is almost full. Closing a few apps might help.")
        if psutil.disk_usage("C:\\").free < 10 * 2**30 and now - last_disk > 86400:
            last_disk = now
            announce("Sir, the C drive has less than 10 gigabytes free. I can help clean it up.")
        time.sleep(59)


def start_monitor():
    threading.Thread(target=_loop, daemon=True).start()
