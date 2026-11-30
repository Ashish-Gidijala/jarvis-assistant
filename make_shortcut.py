"""Create a 'J.A.R.V.I.S.' shortcut (with an arc-reactor icon) on the Desktop and in the Start menu."""
import os
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
ICON = ROOT / "data" / "jarvis.ico"


def make_icon():
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cyan = (63, 216, 255, 255)
    d.ellipse([4, 4, 252, 252], fill=(3, 8, 13, 255))
    d.ellipse([14, 14, 242, 242], outline=cyan, width=12)
    for i in range(10):                                  # spokes
        import math
        a = math.radians(i * 36)
        d.line([128 + 62 * math.cos(a), 128 + 62 * math.sin(a), 128 + 92 * math.cos(a), 128 + 92 * math.sin(a)],
               fill=cyan, width=12)
    d.ellipse([70, 70, 186, 186], outline=(220, 250, 255, 255), width=6)
    d.ellipse([96, 96, 160, 160], fill=(220, 250, 255, 255))
    ICON.parent.mkdir(exist_ok=True)
    img.save(ICON, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def shortcut(path: Path):
    target = ROOT / ".venv" / "Scripts" / "pythonw.exe"      # no console window
    ps = (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{path}');"
          f"$s.TargetPath = '{target}'; $s.Arguments = '\"{ROOT / 'main.py'}\"';"
          f"$s.WorkingDirectory = '{ROOT}'; $s.IconLocation = '{ICON}';"
          f"$s.Description = 'J.A.R.V.I.S. personal assistant'; $s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)


if __name__ == "__main__":
    make_icon()
    desktop = Path(subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                                  capture_output=True, text=True).stdout.strip())
    start_menu = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    for folder in (desktop, start_menu):
        shortcut(folder / "J.A.R.V.I.S..lnk")
        print("Created:", folder / "J.A.R.V.I.S..lnk")
