"""First-time setup for J.A.R.V.I.S.: your name, free API keys, model downloads and a desktop shortcut.

"Setup JARVIS.bat" runs this after it installs the Python packages. It is safe to run again: what you
already set up is kept, and you can press Enter to keep any current value.
"""
import os
import subprocess
import sys
import webbrowser
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".env"
MODELS = ROOT / "models"

# file name, download URL, exact size in bytes, required?
MODEL_FILES = [
    ("kokoro-v1.0.onnx", "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx", 325532387, True),
    ("voices-v1.0.bin", "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin", 28214398, True),
    ("face_detection_yunet.onnx", "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx", 232589, True),
    ("face_recognition_sface.onnx", "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx", 38696353, True),
    ("gesture_recognizer.task", "https://storage.googleapis.com/mediapipe-models/gesture_recognizer/gesture_recognizer/float16/latest/gesture_recognizer.task", 8373440, True),
    ("speaker_titanet_small.onnx", "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/nemo_en_titanet_small.onnx", 40257283, True),
    ("isnet-general-use.onnx", "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx", 178648008, False),
]

CYAN, GOLD, GREEN, RED, DIM, END = "\033[96m", "\033[93m", "\033[92m", "\033[91m", "\033[2m", "\033[0m"
os.system("")  # turn on colour codes in the Windows console


def say(text, colour=""):
    print(f"{colour}{text}{END}")


def ask(question, current="", secret=False):
    shown = (current[:4] + "..." + current[-4:] if secret and len(current) > 12 else current) if current else ""
    hint = f" {DIM}[{shown}]{END}" if shown else ""
    answer = input(f"  {question}{hint}: ").strip()
    return answer or current


def yes(question, default=True):
    answer = input(f"  {question} {'[Y/n]' if default else '[y/N]'}: ").strip().lower()
    return default if not answer else answer.startswith("y")


# ------------------------------------------------------------------ .env
def read_env() -> dict:
    values = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, _, value = line.partition("=")
                values[key.strip()] = value.split("#")[0].strip()
    return values


def write_env(values: dict):
    lines = ["# Your J.A.R.V.I.S. settings. Created by Setup JARVIS.bat. Never share or upload this file."]
    lines += [f"{k}={v}" for k, v in values.items()]
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ------------------------------------------------------------------ key checks
def check_groq(key):
    try:
        r = requests.get("https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {key}"}, timeout=15)
        return r.status_code == 200, f"HTTP {r.status_code}"
    except requests.RequestException as e:
        return False, str(e)[:80]


def check_gemini(key):
    try:
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"key": key}, timeout=15)
        return r.status_code == 200, f"HTTP {r.status_code}"
    except requests.RequestException as e:
        return False, str(e)[:80]


def check_tavily(key):
    try:
        r = requests.get("https://api.tavily.com/usage", headers={"Authorization": f"Bearer {key}"}, timeout=15)
        if r.status_code == 404:          # endpoint missing: can't check, accept the key
            return True, "not checked"
        return r.status_code == 200, f"HTTP {r.status_code}"
    except requests.RequestException as e:
        return False, str(e)[:80]


KEYS = [
    ("GROQ_API_KEY", "Groq (main brain, fast)", "https://console.groq.com/keys", check_groq, True),
    ("GEMINI_API_KEY", "Google Gemini (vision, research, backup brain)", "https://aistudio.google.com/apikey", check_gemini, True),
    ("TAVILY_API_KEY", "Tavily (web search)", "https://app.tavily.com/home", check_tavily, False),
]


def setup_keys(env: dict):
    say("\nStep 2 of 4: free API keys", CYAN)
    say("  All three have free tiers and need no credit card. For each one, sign in, create a key, copy it,\n"
        "  and paste it here (right-click pastes in this window).", DIM)
    for name, label, url, check, important in KEYS:
        current = env.get(name, "")
        while True:
            print()
            say(f"  {label}", GOLD)
            if not current and yes(f"Open {url} in your browser?"):
                webbrowser.open(url)
            key = ask("Paste the key (Enter to skip)", current, secret=True)
            if not key:
                if important:
                    say("  Skipped. JARVIS needs at least the Groq or the Gemini key to think.", DIM)
                break
            ok, detail = check(key)
            if ok:
                say("  Key works.", GREEN)
                env[name] = key
                break
            say(f"  That key didn't work ({detail}).", RED)
            if not yes("Try again?"):
                env[name] = key       # keep it anyway; the user may be offline
                break
            current = ""


# ------------------------------------------------------------------ models
def download(name, url, size):
    dest = MODELS / name
    if dest.exists() and dest.stat().st_size == size:
        say(f"  {name}: already downloaded", DIM)
        return True
    part = dest.with_suffix(dest.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={have}-"} if have else {}
    try:
        with requests.get(url, headers=headers, stream=True, timeout=30) as r:
            if have and r.status_code != 206:        # server ignored the resume request: start over
                have = 0
            r.raise_for_status()
            with open(part, "ab" if have else "wb") as f:
                done = have
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
                    done += len(chunk)
                    print(f"\r  {name}: {done / 1e6:6.0f} / {size / 1e6:.0f} MB", end="", flush=True)
        print()
    except (requests.RequestException, OSError) as e:
        print()
        say(f"  {name}: download failed ({str(e)[:80]}). Run Setup again to resume.", RED)
        return False
    if part.stat().st_size != size:
        say(f"  {name}: incomplete download. Run Setup again to resume.", RED)
        return False
    part.replace(dest)
    return True


def setup_models():
    say("\nStep 3 of 4: downloading the voice and vision models (about 440 MB)", CYAN)
    MODELS.mkdir(exist_ok=True)
    ok = all([download(n, u, s) for n, u, s, required in MODEL_FILES if required])
    name, url, size, _ = MODEL_FILES[-1]
    if (MODELS / name).exists() or yes("Also download the optional background-removal model for image editing (179 MB)?", False):
        download(name, url, size)
    return ok


# ------------------------------------------------------------------ main
def main():
    say("\n  J.A.R.V.I.S. setup\n  ==================", CYAN)
    env = read_env()

    say("\nStep 1 of 4: about you", CYAN)
    env["JARVIS_USER_NAME"] = ask("Your first name", env.get("JARVIS_USER_NAME", ""))
    name = env["JARVIS_USER_NAME"] or "Tony"
    honorific = ask('How should JARVIS address you? e.g. sir, ma\'am, boss', env.get("JARVIS_HONORIFIC", "sir"))
    env["JARVIS_HONORIFIC"] = honorific
    default_title = env.get("JARVIS_USER_TITLE") or ({"sir": f"Mr. {name}", "ma'am": f"Ms. {name}",
                                                       "madam": f"Ms. {name}"}.get(honorific.lower(), name))
    env["JARVIS_USER_TITLE"] = ask("And by name, e.g. Mr. Stark, Ms. Potts, or just your name", default_title)
    env["JARVIS_HOME_LOCATION"] = ask("Your city, e.g. Bengaluru, India (Enter = detect automatically)",
                                      env.get("JARVIS_HOME_LOCATION", ""))
    env["JARVIS_COUNTRY_CODE"] = ask("Phone country code for WhatsApp, without + (e.g. 91, 1, 44)",
                                     env.get("JARVIS_COUNTRY_CODE", "91"))
    write_env(env)

    setup_keys(env)
    for name_, *_ in KEYS:
        env.setdefault(name_, "")
    write_env(env)
    say(f"\n  Saved to {ENV}", DIM)

    models_ok = setup_models()

    say("\nStep 4 of 4: shortcut", CYAN)
    if yes("Create a J.A.R.V.I.S. shortcut on the Desktop and in the Start menu?"):
        subprocess.run([sys.executable, str(ROOT / "make_shortcut.py")], check=False)

    say("\n  Setup finished.", GREEN)
    if not (env.get("GROQ_API_KEY") or env.get("GEMINI_API_KEY")):
        say("  No brain key yet: run Setup JARVIS.bat again when you have a Groq or Gemini key.", RED)
    if not models_ok:
        say("  Some models didn't download: run Setup JARVIS.bat again to finish them.", RED)
    say("  Start JARVIS with the desktop shortcut or 'Start JARVIS.bat', then say \"Jarvis\".\n"
        "  Optional extras: 'Connect Google.bat' (Gmail + Calendar), and Ollama for an offline brain (see README).")
    if models_ok and (env.get("GROQ_API_KEY") or env.get("GEMINI_API_KEY")) and yes("\n  Start J.A.R.V.I.S. now?"):
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        subprocess.Popen([str(pythonw if pythonw.exists() else sys.executable), str(ROOT / "main.py")], cwd=ROOT)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n  Setup cancelled. Run it again any time.")
