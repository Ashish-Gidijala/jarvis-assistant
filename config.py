"""Central settings for JARVIS / FRIDAY."""
import os
from pathlib import Path
from dotenv import load_dotenv

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_VERBOSITY", "error")

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "").replace("paste_tavily_key_here", "")

# --- You (set by "Setup JARVIS.bat"; stored in .env) ---------------------------------
USER_NAME = os.getenv("JARVIS_USER_NAME", "").strip() or "Tony"
HONORIFIC = os.getenv("JARVIS_HONORIFIC", "").strip() or "sir"            # "sir", "ma'am", "boss"...
USER_TITLE = os.getenv("JARVIS_USER_TITLE", "").strip() or f"Mr. {USER_NAME}"   # e.g. "Ms. Pepper", or just the name
# City for weather/news, e.g. "Bengaluru, India". None = detect automatically from the internet connection.
HOME_LOCATION = os.getenv("JARVIS_HOME_LOCATION", "").strip() or None

# --- Brain: tried in order until one answers -------------------------------
GROQ_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]  # qwen last: less reliable with tools
GEMINI_MODELS = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.8-flash"]   # backup brain: fast first
GEMINI_RESEARCH_MODELS = ["gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite"]  # quality first
GEMINI_VISION_MODELS = ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash"]

# --- Messaging & briefing --------------------------------------------------------
DEFAULT_COUNTRY_CODE = os.getenv("JARVIS_COUNTRY_CODE", "").strip() or "91"     # added to 10-digit phone numbers
WHATSAPP_WAIT_SECONDS = 6       # time for WhatsApp to open the chat before pressing Enter
BRIEFING_ON_STARTUP = True      # first start of each day: give the daily briefing automatically

# --- Proactive alerts ---------------------------------------------------------------
PROACTIVE = True
PROACTIVE_OFF: set[str] = set()   # switch off individual checks: calendar, email, packages, weather, breaks,
                                  # check_ins, prices
QUIET_HOURS = (23, 7)             # no spontaneous announcements from 11 PM to 7 AM
MEETING_HEADS_UP = 10             # minutes before a calendar event
BREAK_REMINDER_MINUTES = 120      # continuous laptop use before suggesting a break

# --- Push-to-talk, screen grab, clap ------------------------------------------------
HOTKEY = "<ctrl>+<alt>+j"         # press to make JARVIS listen right away (None to disable)
SNIP_HOTKEY = "<ctrl>+<alt>+s"    # drag a box on screen; JARVIS reads/explains it
CLAP_WAKE = True                  # double-clap to make JARVIS listen
CLAP_LEVEL = 0.12                 # how loud a clap must be (raise if it triggers by accident)

# --- Health -------------------------------------------------------------------------
EYE_BREAK_MINUTES = 50            # 20-20-20 eye-rest reminder after this much continuous screen use
POSTURE_CHECK_SECONDS = 120       # posture guardian check interval (only when you turn it on)

# --- Browser control ------------------------------------------------------------------
BROWSER_CONTROL = True            # websites open in JARVIS's own Chrome window so it can search/click/read them

# --- Money -------------------------------------------------------------------------
CURRENCY = "INR"
STOCK_ALERT_PCT = 3.0             # alert when a holding moves this much in a day (market hours)

# --- Battery, screen time, weekly report -----------------------------------------------
BATTERY_CARE = True               # suggest unplugging at CHARGE_LIMIT; monthly battery-health log
CHARGE_LIMIT = 80
SCREEN_TIME = True                # track time per app/site (stored only on this laptop)
WEEKLY_REPORT_HOUR = 18           # Sunday weekly review after this hour
CHECK_IN_TIME = "21:30"           # evening prompt for the end-of-day check-in (skipped if already done today)

# --- advanced (batch 6) ---
STREAM_REPLIES = True             # start speaking while the reply is still being written
WAKE_BARGE_IN = True              # say "Jarvis" to interrupt him mid-sentence (works through speakers)
WAKE_BARGE_THRESHOLD = 0.6
VOICE_ID = True                   # only obey the enrolled voice (once enrolled: "Jarvis, learn my voice")
VOICE_ID_THRESHOLD = 0.45         # 0..1 similarity to the voiceprint; lower = more forgiving
TONE_AWARE = True                 # adapt replies to how you sound (tired / tense / upbeat)
SCREEN_AWARE = True               # know the active window; read it (local OCR) when you say "this"
LEARN_CORRECTIONS = True          # turn corrections ("no, I meant...", "don't...") into lasting rules
PEOPLE_TRACKING = True            # keep track of people and projects from conversations and emails
ROUTINES = True                   # notice daily routines and offer to do them
MAX_BACKGROUND_TASKS = 3
PRESENCE_AWAY_SECONDS = 20        # presence mode: no face for this long = away (media paused)
PRESENCE_LOCK_SECONDS = 90        # ...and locked after this long
PRESENCE_LOOK_AWAY_PAUSE = True   # pause videos when you look away, resume when you look back

# --- live / natural voice (batch 7) - Gemini native-audio models, v1alpha API ---
LIVE_MODELS = ["gemini-3.1-flash-live-preview", "gemini-2.5-flash-native-audio-preview-12-2025",
               "gemini-2.5-flash-native-audio-preview-09-2025"]
LIVE_VOICES = {"jarvis": "Charon", "friday": "Kore"}
LIVE_IDLE_MINUTES = 1.5           # end a session after this long with nobody talking (saves the free quota)
LIVE_MAX_MINUTES = 30
GOALS_HOUR = 11                   # daily autonomous work on long-term goals (first idle-ish moment after this hour)
SELF_REVIEW = True                # nightly self-review of mistakes -> improvement report

# --- job hunt (batch 9) ---
HUD_OVERLAY = True                # see-through click-through HUD at the top-right (toggle: "Jarvis, hide the overlay")
ERROR_WATCH = True                # notice errors in the terminal / VS Code and offer the fix (local OCR, nothing stored)
JOB_FINDER_HOUR = 9               # daily job scan + shortlist after this hour

# --- Dashboard --------------------------------------------------------------------
DASHBOARD = True            # show the Iron Man dashboard window (False = console only)
TRAY = True                 # closing the window hides it to the system tray instead of quitting
HUD_MODE = "mini"           # startup: "mini" = arc-reactor logo + glass HUD (click the logo for the dashboard), "full" = dashboard

# --- Camera -------------------------------------------------------------------
CAMERA_INDEX = 0
FACE_GREETING = False       # True = glance at the camera on startup and greet you by name
HISTORY_TURNS = 12          # how many past exchanges the brain remembers in a session

# --- Ears -------------------------------------------------------------------
WHISPER_MODEL = os.getenv("JARVIS_WHISPER_MODEL", "").strip() or "small"   # "base" is faster on CPU-only PCs; "medium" is more accurate
WAKE_ENGINE = "smart"       # "smart" = wake-word model + quick check, only addressed speech is fully transcribed;
                            # "whisper" = transcribe everything (old behaviour)
WAKE_THRESHOLD = 0.3        # wake-word model score needed (lower = more sensitive)
STT_LANGUAGE = "en"         # language you give commands in; None = auto-detect (slower, less accurate for English)

# --- Interrupting ---------------------------------------------------------------
AUDIO_OUTPUT = "auto"        # "auto", "speakers" or "headphones" - with speakers only saying "Jarvis" interrupts him
BARGE_IN = True             # talk over JARVIS to cut it off (auto-disabled when sound comes out of laptop speakers)
BARGE_IN_LEVEL = 0.05       # how loud you must speak to interrupt (raise if it cuts itself off)

# --- Offline backup brain (Ollama) -----------------------------------------------
OLLAMA_URL = "http://localhost:11434"
OLLAMA_MODEL = "llama3.2:3b"
SAMPLE_RATE = 16000
FOLLOW_UP_SECONDS = 8       # after a reply, listen this long without needing the wake word

# --- Voice ------------------------------------------------------------------
KOKORO_MODEL = ROOT / "models" / "kokoro-v1.0.onnx"
KOKORO_VOICES = ROOT / "models" / "voices-v1.0.bin"

PERSONAS = {
    "jarvis": {
        "display": "J.A.R.V.I.S.",
        "voice": "bm_george:0.6,bm_fable:0.4",     # blend of two British male voices - smoother, richer
        "speed": 0.95,
        "wake_words": ["jarvis", "jervis", "javis", "jarvas", "jarves"],
        "style": (
            "You are J.A.R.V.I.S., the AI assistant from the Iron Man films. "
            "You are calm, precise, impeccably polite and British, with a dry, understated wit. "
            "You occasionally make subtle, deadpan remarks but never at the cost of being useful."
        ),
        "greeting": f"J.A.R.V.I.S. online. At your service, {HONORIFIC}.",
        "confirm": f"Shall I proceed, {HONORIFIC}?",
    },
    "friday": {
        "display": "F.R.I.D.A.Y.",
        "voice": "bf_emma:0.6,af_heart:0.4",       # British accent + Kokoro's most natural-sounding voice
        "speed": 1.0,
        "wake_words": ["friday", "fridey", "frieda"],
        "style": (
            "You are F.R.I.D.A.Y., the AI assistant from the later Iron Man and Avengers films. "
            "You are warm, quick, confident and a little more casual and playful than JARVIS, "
            "while staying sharp, efficient and loyal."
        ),
        "greeting": f"F.R.I.D.A.Y. here. What do you need, boss? I mean, {HONORIFIC}.",
        "confirm": f"Want me to go ahead, {HONORIFIC}?",
    },
}
DEFAULT_PERSONA = "jarvis"

# Voice lab: "let me hear voice options" plays these, "use option 2" saves your pick (data/voices.json).
VOICE_OPTIONS = {
    "jarvis": [("bm_george:0.6,bm_fable:0.4", 0.95, "smooth British blend"),
               ("bm_george", 0.95, "classic British"),
               ("bm_george:0.5,am_michael:0.5", 0.95, "warmer, deeper"),
               ("bm_fable:0.5,bm_lewis:0.5", 0.95, "younger British"),
               ("bm_daniel:0.5,bm_george:0.5", 0.92, "calm and measured")],
    "friday": [("bf_emma:0.6,af_heart:0.4", 1.0, "natural British blend"),
               ("bf_emma", 1.0, "crisp British"),
               ("af_heart", 1.0, "most human-sounding, American"),
               ("bf_isabella:0.5,bf_emma:0.5", 1.0, "softer British"),
               ("bf_lily:0.5,af_heart:0.5", 1.02, "bright and friendly")],
}

# --- Permissions --------------------------------------------------------------
# JARVIS only asks "Shall I proceed?" for important or risky actions (shutdown, deleting/moving files,
# sending emails/messages, running code or commands, bulk email changes, taking over the mouse, clicking
# Buy/Pay/Send/Delete...). Everyday actions listed here just happen. Remove a name to make it ask again.
NO_CONFIRM: set[str] = {
    # apps, websites, browsing, media
    "open_app", "close_app", "open_website", "browser_open", "browser_search", "browser_navigate",
    "media_control", "play_music", "set_volume", "set_brightness", "take_screenshot", "press_keys", "type_text",
    "mini_hud",
    # camera / screen when you ask for it
    "look_through_camera", "look_at_screen", "grab_screen_region", "scan_document", "register_face",
    "guard_mode", "gesture_mode", "posture_mode",
    # reminders, notes, lists, personal tracking
    "set_reminder", "cancel_reminder", "add_note", "add_todo", "complete_todo", "remember", "add_expense",
    "add_habit", "log_habit", "set_goal", "watch_price", "remove_price_watch", "add_bill", "remove_bill",
    "save_contact", "open_whatsapp_chat", "mark_email_read", "copy_to_clipboard", "add_event",
    # settings, modes, learning
    "set_personality", "set_voice_option", "focus_mode", "end_focus_mode", "follow_match",
    "stop_following_match", "interpreter_mode", "start_course", "make_flashcards", "create_protocol",
    "run_protocol", "run_mission", "open_file", "create_folder", "write_code", "edit_code",
    # career, money, travel, productivity
    "start_interview", "interview_answer", "end_interview", "scan_job_emails", "update_application", "set_resume",
    "tailor_resume", "add_holding", "scan_travel", "start_dictation", "stop_dictation", "follow_up_reminder",
    "cancel_follow_up", "weekly_report",
    # HUD, error watch, clipboard, window layouts (batch 10)
    "hud_overlay", "error_watch", "fix_last_error", "clipboard_magic", "undo_clipboard", "arrange_windows",
    "save_window_layout", "restore_window_layout", "minimize_all_windows", "do_not_disturb", "save_setup_as_protocol",
    "run_diagnostics", "job_hunt_memory", "remember_job_note",
}
CONFIRM_TIMEOUT = 8          # seconds to wait for a spoken yes/no
YES_WORDS = {"yes", "yeah", "yep", "yup", "sure", "proceed", "go ahead", "do it", "confirm", "confirmed",
             "affirmative", "okay", "ok", "please", "absolutely", "of course", "go for it", "carry on"}
NO_WORDS = {"no", "nope", "don't", "do not", "cancel", "stop", "negative", "abort", "wait", "never mind", "hold on"}
