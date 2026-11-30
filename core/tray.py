"""System-tray icon: show the dashboard, mute the mic, or quit."""
import threading

from PIL import Image, ImageDraw

from core import ui


def _icon_image() -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([2, 2, 62, 62], outline=(63, 216, 255, 255), width=5)
    d.ellipse([16, 16, 48, 48], outline=(63, 216, 255, 200), width=3)
    d.ellipse([25, 25, 39, 39], fill=(220, 250, 255, 255))
    return img


def start_tray(window, quit_fn):
    import pystray

    def show(icon=None, item=None):
        window.show()
        window.restore()

    def toggle_mic(icon, item):
        if ui.mic_paused.is_set():
            ui.mic_paused.clear()
        else:
            ui.mic_paused.set()

    def mini(icon, item):
        ui.show_mini(True)

    menu = pystray.Menu(
        pystray.MenuItem("Show dashboard", lambda icon=None, item=None: ui.show_mini(False) or show(), default=True),
        pystray.MenuItem("Mini HUD", mini),
        pystray.MenuItem("Mute microphone", toggle_mic, checked=lambda item: ui.mic_paused.is_set()),
        pystray.MenuItem("Shut down J.A.R.V.I.S.", lambda icon, item: (icon.stop(), quit_fn())),
    )
    icon = pystray.Icon("jarvis", _icon_image(), "J.A.R.V.I.S.", menu)
    threading.Thread(target=icon.run, daemon=True).start()
    return icon
