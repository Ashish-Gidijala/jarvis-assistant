"""Tool registry + permission gate.

Every skill registers itself with @tool. If a tool has a `confirm` message, the assistant
asks the user out loud before running it. Read-only tools (status, searching) have no confirm.
"""
import json
import re
from dataclasses import dataclass
from typing import Callable

import config


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    required: list
    func: Callable
    confirm: Callable | str | None


TOOLS: dict[str, Tool] = {}


def tool(name: str, description: str, params: dict | None = None,
         required: list | None = None, confirm: Callable | str | None = None):
    """Register a function as a tool. `confirm` = spoken description of the action (str or fn(**args))."""
    def deco(fn):
        TOOLS[name] = Tool(name, description, params or {}, required or [], fn, confirm)
        return fn
    return deco


# ---------------------------------------------------------------- routing
# Free API tiers limit tokens per minute, so we only send the tools a request is likely to need.
TOOL_GROUPS = {
    "open_app": "apps", "close_app": "apps", "list_running_apps": "apps", "open_website": "apps",
    "set_volume": "media", "get_volume": "media", "set_brightness": "media", "media_control": "media",
    "power_action": "power",
    "take_screenshot": "keys", "type_text": "keys", "press_keys": "keys",
    "system_status": "status", "top_processes": "status",
    "run_powershell": "shell",
    "find_files": "files", "open_file": "files", "move_file": "files", "delete_file": "files",
    "create_folder": "files",
    "find_large_files": "cleanup", "find_duplicate_files": "cleanup", "clear_temp_files": "cleanup",
    "empty_recycle_bin": "cleanup",
    "set_reminder": "time", "list_reminders": "time", "cancel_reminder": "time",
    "add_note": "notes", "list_notes": "notes", "delete_note": "notes",
    "add_todo": "notes", "list_todos": "notes", "complete_todo": "notes",
    "web_search": "web", "read_webpage": "web",
    "get_weather": "info", "get_news": "info", "get_stock_price": "info", "get_crypto_price": "info",
    "deep_research": "research", "play_music": "media",
    "look_through_camera": "vision", "look_at_screen": "vision", "register_face": "vision",
    "forget_face": "vision", "list_known_faces": "vision", "guard_mode": "vision",
    "check_email": "email", "search_email": "email", "read_email": "email", "mark_email_read": "email",
    "find_email_address": "email", "send_email": "email", "reply_email": "email",
    "list_events": "calendar", "add_event": "calendar", "delete_event": "calendar",
    "save_contact": "contacts", "find_contact": "contacts", "send_whatsapp": "contacts",
    "open_whatsapp_chat": "contacts", "daily_briefing": "briefing",
    "remember": "memory", "recall_memories": "memory", "forget_memory": "memory",
    "search_past_conversations": "memory",
    "write_code": "code", "edit_code": "code", "run_code": "code",
    "ask_document": "docs", "translate": "lang", "interpreter_mode": "lang",
    "run_protocol": "protocol", "create_protocol": "protocol", "list_protocols": "protocol",
    "delete_protocol": "protocol",
    "preview_voices": "voice", "set_voice_option": "voice", "set_personality": "voice",
    "read_clipboard": "clipboard", "copy_to_clipboard": "clipboard",
    "organise_folder": "organise", "undo_organise": "organise",
    "add_expense": "money", "expense_report": "money", "delete_expense": "money",
    "add_habit": "habits", "log_habit": "habits", "habit_status": "habits", "remove_habit": "habits",
    "set_goal": "habits",
    "watch_price": "prices", "list_price_watches": "prices", "remove_price_watch": "prices",
    "track_packages": "email",
    "kb_add_folder": "kb", "kb_ask": "kb", "kb_status": "kb", "kb_remove_folder": "kb",
    "start_course": "learn", "next_lesson": "learn", "record_lesson": "learn", "course_progress": "learn",
    "make_flashcards": "learn", "quiz_me": "learn", "grade_card": "learn", "practice_questions": "learn",
    "list_decks": "learn",
    "browser_open": "browser", "browser_search": "browser", "browser_read": "browser", "browser_click": "browser",
    "browser_type": "browser", "browser_navigate": "browser",
    "gmail_storage_report": "mailclean", "find_newsletters": "mailclean", "gmail_unsubscribe": "mailclean",
    "gmail_bulk_action": "mailclean", "scan_bills": "bills", "list_bills": "bills", "add_bill": "bills",
    "remove_bill": "bills", "summarize": "summary", "plan_day": "plan", "add_day_plan_to_calendar": "plan",
    "grab_screen_region": "vision", "analyze_capture": "vision", "scan_document": "scan",
    "computer_task": "computer", "run_mission": "mission", "focus_mode": "focus", "end_focus_mode": "focus",
    "posture_mode": "focus", "gesture_mode": "gesture", "run_diagnostics": "diag", "cricket_scores": "cricket",
    "follow_match": "cricket", "stop_following_match": "cricket", "mini_hud": "hud",
    "start_interview": "career", "interview_answer": "career", "end_interview": "career",
    "scan_job_emails": "career", "list_applications": "career", "update_application": "career",
    "set_resume": "career", "tailor_resume": "career",
    "add_holding": "portfolio", "remove_holding": "portfolio", "portfolio_status": "portfolio",
    "scan_travel": "travel", "upcoming_trips": "travel",
    "battery_health_report": "status", "screen_time": "screentime",
    "start_dictation": "dictation", "stop_dictation": "dictation",
    "follow_up_reminder": "followup", "list_follow_ups": "followup", "cancel_follow_up": "followup",
    "weekly_report": "weekly", "index_my_files": "findfile", "find_file": "findfile",
    "start_check_in": "journal", "mood_patterns": "journal", "read_journal": "journal",
    "learn_new_skill": "selfbuild", "improve_skill": "selfbuild", "list_custom_skills": "selfbuild",
    "remove_custom_skill": "selfbuild",
    "enroll_my_voice": "voiceid", "voice_lock": "voiceid", "voice_id_status": "voiceid",
    "start_background_task": "tasks", "task_status": "tasks", "task_result": "tasks", "cancel_task": "tasks",
    "who_is": "people", "list_people_and_projects": "people", "update_person": "people", "forget_person": "people",
    "list_learned_rules": "rules", "forget_rule": "rules",
    "run_routine": "routines", "set_routine_mode": "routines", "list_routines": "routines",
    "build_project": "project", "improve_project": "project", "list_projects": "project",
    "ask_my_data": "askdata", "presence_mode": "presence", "hologram_mode": "hologram",
    "live_mode": "live", "natural_voice_mode": "live", "ask_council": "council",
    "set_long_term_goal": "goals", "goal_status": "goals", "work_on_goal_now": "goals", "set_goal_status": "goals",
    "list_approvals": "goals", "approve_item": "goals", "reject_item": "goals",
    "run_self_review": "selfreview", "list_improvements": "selfreview", "apply_improvement": "selfreview",
    "reject_improvement": "selfreview",
    "create_image": "studio", "edit_image": "studio", "remove_background": "studio",
    "deep_research_report": "research",
    "whats_overhead": "sky", "iss_passes": "sky", "recent_earthquakes": "sky",
    "show_knowledge_graph": "kgraph", "knowledge_graph_stats": "kgraph",
    "web_task": "webagent", "web_task_continue": "webagent",
    "find_jobs_now": "jobs", "job_leads": "jobs", "job_lead_details": "jobs", "dismiss_job_lead": "jobs",
    "set_job_preferences": "jobs", "find_opportunities": "opps", "mark_opportunity": "opps",
    "prepare_application": "jobs", "apply_to_job": "jobs", "mark_applied": "jobs",
    "find_referrals": "referrals", "outreach_status": "referrals", "update_outreach": "referrals",
    "linkedin_makeover": "linkedin", "draft_linkedin_post": "linkedin",
    "check_assessments": "jobguard", "list_assessments": "jobguard", "assessment_prep": "jobguard",
    "mark_assessment_done": "jobguard", "job_hunt_insights": "jobguard", "open_job_dashboard": "jobguard",
    "compare_offers": "offers", "offer_take_home": "offers", "negotiation_script": "offers",
    # batch 10
    "disable_startup_app": "diag", "enable_startup_app": "diag", "end_process": "diag",
    "hud_overlay": "hud",
    "fix_last_error": "errorwatch", "error_watch": "errorwatch",
    "clipboard_magic": "clipboard", "undo_clipboard": "clipboard",
    "arrange_windows": "protocol", "save_window_layout": "protocol", "restore_window_layout": "protocol",
    "list_window_layouts": "protocol", "minimize_all_windows": "protocol", "do_not_disturb": "protocol",
    "save_setup_as_protocol": "protocol",
    "job_hunt_memory": "jobmem", "remember_job_note": "jobmem",
}
ALWAYS_GROUPS = {"web"}          # small and needed for almost any factual question
GROUP_KEYWORDS = {
    "apps": ["open", "launch", "start", "close", "quit", "exit", "app", "website", "browser", "chrome", "edge",
             "youtube", "google", "search", "window", "running", "spotify", "code", "notepad", "calculator"],
    "media": ["volume", "sound", "mute", "loud", "quiet", "audio", "brightness", "bright", "dim", "dark",
              "music", "song", "track", "play", "pause", "resume", "skip", "next", "previous"],
    "power": ["lock", "sleep", "shutdown", "shut down", "restart", "reboot", "power off", "turn off"],
    "keys": ["screenshot", "screen shot", "capture", "type", "write", "press", "shortcut", "key", "paste",
             "minimi", "maximi", "desktop", "switch window", "alt tab", "undo", "copy", "select all", "save"],
    "status": ["battery", "cpu", "ram", "memory", "disk", "storage", "temperature", "temp", "hot", "heat",
               "laptop", "computer", "pc", "system", "status", "health", "process", "slow", "lag", "uptime", "gpu"],
    "files": ["file", "folder", "document", "pdf", "download", "desktop", "find", "move", "rename", "delete",
              "photo", "picture", "image", "video", "doc", "excel", "word"],
    "cleanup": ["clean", "large", "big", "biggest", "duplicate", "temp", "junk", "recycle", "space", "free up"],
    "time": ["remind", "reminder", "timer", "alarm", "wake me", "minutes", "hours", "o'clock", "pm", "am"],
    "notes": ["note", "todo", "to-do", "to do", "task", "list", "jot", "remember"],
    "shell": ["wifi", "wi-fi", "bluetooth", "network", "ip address", "installed", "driver", "setting",
              "powershell", "command", "update", "internet"],
    "info": ["weather", "rain", "temperature", "forecast", "hot", "cold", "humid", "sunny", "umbrella", "sunset",
             "sunrise", "news", "headline", "happening", "stock", "share", "market", "nifty", "sensex", "nasdaq",
             "dow", "price", "crypto", "bitcoin", "ethereum", "coin", "worth", "trading"],
    "research": ["research", "investigate", "report", "deep dive", "in depth", "in-depth", "compare",
                 "comparison", "study", "analyse", "analyze", "find out everything", "pros and cons"],
}
GROUP_KEYWORDS["vision"] = ["camera", "webcam", "see", "look", "holding", "showing", "show you", "wearing",
                            "what is this", "what's this", "this say", "read this", "screen", "error", "face",
                            "recogni", "guard", "intruder", "stranger", "watch", "how do i look", "colour", "color"]
GROUP_KEYWORDS["email"] = ["email", "e-mail", "mail", "inbox", "gmail", "unread", "reply", "draft", "sender",
                           "newsletter", "invoice", "attachment"]
GROUP_KEYWORDS["calendar"] = ["calendar", "schedule", "meeting", "event", "appointment", "agenda", "busy", "free at",
                              "free on", "book", "plans", "tomorrow", "today", "next week", "monday", "tuesday",
                              "wednesday", "thursday", "friday", "saturday", "sunday"]
GROUP_KEYWORDS["contacts"] = ["whatsapp", "message", "text", "contact", "phone", "number", "mom", "dad", "tell him",
                              "tell her", "send"]
GROUP_KEYWORDS["briefing"] = ["briefing", "brief me", "good morning", "updates", "update me", "catch me up",
                              "what did i miss", "what's new", "my day"]
GROUP_KEYWORDS["memory"] = ["remember", "forget", "recall", "do you know", "what do you know", "my favourite",
                            "my favorite", "birthday", "last time", "last week", "earlier", "did i ask", "did i tell",
                            "you said", "my name", "about me"]
GROUP_KEYWORDS["code"] = ["code", "script", "program", "function", "python", "javascript", "html", "coding", "bug",
                          "debug", "compile", "run it", "run the", "app that", "tool that", "automate"]
GROUP_KEYWORDS["docs"] = ["pdf", "document", "doc", "docx", "word file", "report", "presentation", "slides", "pptx",
                          "spreadsheet", "excel", "xlsx", "summarise", "summarize", "resume", "contract", "notes file"]
GROUP_KEYWORDS["lang"] = ["translate", "translation", "interpret", "in hindi", "in telugu", "in tamil", "in kannada",
                          "in spanish", "in french", "in japanese", "say it in", "how do you say", "language"]
GROUP_KEYWORDS["protocol"] = ["protocol", "routine", "initiate", "house party", "work mode", "focus mode", "goodnight"]
GROUP_KEYWORDS["career"] = ["interview", "mock", "job", "jobs", "application", "applied", "internship", "resume", "cv",
                            "cover letter", "tailor", "recruiter", "offer letter", "assignment", "hiring", "placement"]
GROUP_KEYWORDS["portfolio"] = ["portfolio", "holding", "holdings", "my stocks", "my shares", "bought shares",
                               "sold shares", "p&l", "profit", "loss", "investment", "invested"]
GROUP_KEYWORDS["travel"] = ["flight", "trip", "train", "pnr", "check-in", "check in", "boarding", "travel", "airport",
                            "journey", "indigo", "bus ticket"]
GROUP_KEYWORDS["status"] += ["battery health", "battery report", "battery care"]
GROUP_KEYWORDS["screentime"] = ["screen time", "how long was i", "how much time", "time spent", "spent on", "usage",
                                "how long have i been"]
GROUP_KEYWORDS["dictation"] = ["dictation", "dictate", "take a letter", "write down what i say", "transcribe what i"]
GROUP_KEYWORDS["followup"] = ["follow up", "follow-up", "reply", "replied", "hasn't replied", "doesn't reply",
                              "didn't reply", "waiting for a reply", "remind me if"]
GROUP_KEYWORDS["weekly"] = ["weekly report", "weekly review", "my week", "this week", "week summary"]
GROUP_KEYWORDS["findfile"] = ["find the file", "find my", "where is my", "where's my", "find the pdf", "find the document",
                              "look for the file", "index my files", "that file", "the file about", "the pdf about"]
GROUP_KEYWORDS["mailclean"] = ["clean up my inbox", "clean my inbox", "inbox", "unsubscribe", "newsletter",
                               "storage", "email space", "mailbox", "archive", "promotions", "spam", "trash"]
GROUP_KEYWORDS["bills"] = ["bill", "bills", "subscription", "renewal", "due", "statement", "payment", "emi",
                           "credit card", "recharge"]
GROUP_KEYWORDS["summary"] = ["summarise", "summarize", "summary", "tldr", "tl;dr", "key points", "this video",
                             "this article", "this page", "what's this video", "gist"]
GROUP_KEYWORDS["plan"] = ["plan my day", "plan my", "schedule my", "my day", "plan tomorrow", "how should i spend",
                          "time block", "agenda"]
GROUP_KEYWORDS["scan"] = ["scan", "scanner", "digitise", "digitize", "this page", "this document", "paper"]
GROUP_KEYWORDS["computer"] = ["in excel", "in word", "in explorer", "in settings", "wallpaper", "control panel",
                              "do it for me", "on my computer", "operate", "take control", "click on", "rename these",
                              "export", "drag", "in the app", "photoshop", "powerpoint", "notepad"]
GROUP_KEYWORDS["mission"] = ["mission", "plan a trip", "trip", "itinerary", "plan a", "organise a", "organize a",
                             "help me decide", "figure out", "best option", "under ₹", "budget for"]
GROUP_KEYWORDS["focus"] = ["focus", "concentrate", "distract", "pomodoro", "deep work", "posture", "slouch",
                           "sitting", "block youtube", "study session"]
GROUP_KEYWORDS["gesture"] = ["gesture", "hand control", "wave", "palm", "swipe"]
GROUP_KEYWORDS["status"] += ["diagnostic", "diagnostics", "health check", "system check", "scan my system",
                             "security", "antivirus", "battery health", "internet speed", "speed test"]
GROUP_KEYWORDS["cricket"] = ["cricket", "match", "score", "india", "ipl", "wicket", "test match", "odi", "t20",
                             "batting", "bowling"]
GROUP_KEYWORDS["hud"] = ["mini hud", "mini mode", "small mode", "minimise yourself", "minimize yourself",
                         "dashboard", "full screen", "hud"]
GROUP_KEYWORDS["vision"] += ["capture", "screen region", "part of my screen", "what i selected", "snip"]
GROUP_KEYWORDS["browser"] = ["website", "site", "page", "tab", "chrome", "browser", "click", "search for", "search",
                             "amazon", "flipkart", "youtube", "google", "scroll", "go back", "add to cart", "cart",
                             "result", "link", "sign in", "log in", "login", "form", "fill", "price", "product",
                             "first one", "second one", "third one", "open the", "select", "type", "video", "play the"]
GROUP_KEYWORDS["voice"] = ["voice", "accent", "sound like", "speak slower", "speak faster", "talk slower",
                           "talk faster", "personality", "mood", "sarcastic", "formal", "funny", "serious", "playful",
                           "polite", "be more", "be less", "tone"]
GROUP_KEYWORDS["clipboard"] = ["clipboard", "copied", "this text", "what i copied", "explain this", "translate this",
                               "fix this", "fix the grammar", "rewrite this", "summarise this", "summarize this",
                               "reply to this", "paste", "copy"]
GROUP_KEYWORDS["organise"] = ["organise", "organize", "tidy", "clean up my", "sort my", "messy", "declutter", "undo"]
GROUP_KEYWORDS["money"] = ["spent", "spend", "expense", "paid", "cost me", "bought", "budget", "rupees", "rs",
                           "money", "bill", "how much did i"]
GROUP_KEYWORDS["habits"] = ["habit", "streak", "goal", "workout", "work out", "worked out", "exercise", "meditat",
                            "gym", "track my", "run today", "walk", "water",
                            "did it", "progress", "journal", "reading"]
GROUP_KEYWORDS["prices"] = ["price", "watch", "amazon", "flipkart", "cheaper", "deal", "drops", "discount", "sale"]
GROUP_KEYWORDS["email"] += ["package", "parcel", "delivery", "order", "shipped", "tracking", "courier"]
GROUP_KEYWORDS["kb"] = ["my notes", "knowledge base", "my documents", "my files say", "according to my",
                        "lecture", "my folder", "index", "search my"]
GROUP_KEYWORDS["learn"] = ["teach", "learn", "lesson", "course", "quiz", "flashcard", "flash card", "study",
                           "exam", "revise", "revision", "practice question", "test me", "deck"]
GROUP_KEYWORDS["media"] +=["listen", "playlist", "album", "artist", "spotify", "youtube"]
GROUP_KEYWORDS["journal"] = ["check in", "check-in", "checkin", "journal", "debrief", "my day was", "how was my day",
                             "mood", "energy", "feeling", "end of day", "end-of-day", "good days", "bad days"]
GROUP_KEYWORDS["selfbuild"] = ["learn how to", "learn to", "teach yourself", "new skill", "custom skill", "your skills",
                               "add a skill", "add an ability", "improve the skill", "fix the skill", "remove the skill",
                               "uninstall the skill", "upgrade yourself", "write yourself", "can you learn",
                               "from now on be able"]
GROUP_KEYWORDS["voiceid"] = ["my voice", "voice id", "voice lock", "only listen to me", "only obey me", "voiceprint",
                             "recognise my voice", "recognize my voice", "other people's voices"]
GROUP_KEYWORDS["tasks"] = ["in the background", "background", "while i", "let me know when", "tell me when you're done",
                           "take your time", "when you're done", "background task", "tasks", "still working",
                           "how's it going", "how is it going", "cancel the task"]
GROUP_KEYWORDS["people"] = ["who is", "who's", "who was", "tell me about", "what do you know about", "people", "person",
                            "projects", "my project", "recruiter", "professor", "colleague"]
GROUP_KEYWORDS["rules"] = ["learned", "learnt", "rules", "what have you learned", "forget the rule", "lessons",
                           "corrections"]
GROUP_KEYWORDS["routines"] = ["routine", "routines", "usual", "as usual", "every day", "every morning", "automatic",
                              "automatically", "do that for me", "habit of"]
GROUP_KEYWORDS["project"] = ["build me", "build a", "build an", "make me a", "make an app", "make a website", "create a website",
                             "create an app", "website for", "web app", "game", "project", "app that", "app for",
                             "dashboard for", "landing page", "portfolio site", "tool that", "gui", "improve the"]
GROUP_KEYWORDS["askdata"] = ["did anyone", "did someone", "what did", "when is my", "when's my", "mention", "mentioned",
                             "salary", "who sent", "did i write", "did i say", "according to", "remind me what",
                             "in my emails", "in my notes", "my data", "find out from my", "said about", "sent me",
                             "deadline"]
GROUP_KEYWORDS["presence"] = ["presence", "walk away", "step away", "when i leave", "away from", "lock when", "when i'm away",
                              "look away", "when i come back"]
GROUP_KEYWORDS["live"] = ["live mode", "go live", "watch me", "watch my screen", "look at my screen while", "watch what i",
                          "natural voice", "talk naturally", "natural mode", "real time", "real-time", "live session",
                          "keep watching", "while i cook", "while i code", "normal voice", "voice mode"]
GROUP_KEYWORDS["council"] = ["council", "help me decide", "should i", "which should i", "decide between", " vs ",
                             "versus", "which is better", "which one should", "debate", "big decision", "torn between"]
GROUP_KEYWORDS["goals"] = ["long-term goal", "long term goal", "my goal", "my goals", "goal", "approve", "approval",
                           "approvals", "reject", "drafts", "work on my", "progress on"]
GROUP_KEYWORDS["selfreview"] = ["improvement", "improvements", "review yourself", "self-review", "self review",
                                "improve yourself", "how did you do", "your mistakes", "apply improvement"]
GROUP_KEYWORDS["studio"] = ["image", "picture", "photo", "thumbnail", "poster", "wallpaper", "logo", "draw", "design a",
                            "generate an", "make me a", "create a", "background", "edit my", "cartoon", "sketch", "selfie",
                            "illustration", "artwork", "banner", "instagram post", "cut out", "make it look"]
GROUP_KEYWORDS["research"] += ["deep research", "write me a report", "detailed report", "investigate", "white paper"]
GROUP_KEYWORDS["sky"] = ["overhead", "plane", "planes", "aircraft", "airplane", "iss", "space station", "satellite",
                         "earthquake", "quake", "in the sky", "radar", "flying over", "tremor"]
GROUP_KEYWORDS["kgraph"] = ["knowledge graph", "my world", "my network", "graph", "map my", "connections", "mind map",
                            "everything you know"]
GROUP_KEYWORDS["webagent"] = ["fill", "form", "book an", "book a", "appointment", "register", "renew", "cancel my",
                              "sign up", "application form", "on the website", "on their website", "online for me",
                              "slot", "web task", "continue", "add to cart", "order status", "check my application"]
GROUP_KEYWORDS["jobs"] = ["job", "jobs", "opening", "openings", "vacancy", "hiring", "role at", "apply", "application",
                          "lead", "leads", "career board", "positions", "internship", "cover letter", "resume", "cv"]
GROUP_KEYWORDS["opps"] = ["hackathon", "hackathons", "competition", "kaggle", "fellowship", "gsoc", "open source program",
                          "opportunities", "devfolio", "unstop", "contest"]
GROUP_KEYWORDS["referrals"] = ["referral", "refer me", "referrals", "alumni", "reach out", "outreach", "recruiter at",
                               "connect with", "networking", "cold message"]
GROUP_KEYWORDS["linkedin"] = ["linkedin", "headline", "about section", "linkedin post", "my profile"]
GROUP_KEYWORDS["jobguard"] = ["assessment", "online test", "coding test", "take-home", "take home", "assignment", "oa ",
                              "hackerrank", "codesignal", "prep plan", "job hunt", "job search", "pipeline", "response rate",
                              "insights", "what's working", "job dashboard", "interview invite", "deadline"]
GROUP_KEYWORDS["offers"] = ["offer", "offers", "ctc", "lpa", "in-hand", "in hand", "take home", "take-home pay",
                            "salary", "negotiate", "negotiation", "package", "compensation", "esop", "joining bonus"]
GROUP_KEYWORDS["hologram"] =["hologram", "holographic", "3d interface", "3d display", "holo", "iron man interface"]
GROUP_KEYWORDS["diag"] = ["diagnostic", "diagnostics", "health check", "system check", "scan my system", "laptop slow",
                          "laptop is slow", "pc slow", "running slow", "lagging", "startup app", "start with windows",
                          "starts with windows", "starting with windows", "starting up with windows", "autostart",
                          "auto-start", "auto start", "startup", "bloat", "end process", "kill", "force close", "runaway",
                          "hogging", "overheating", "temperature"]
GROUP_KEYWORDS["hud"] += ["overlay", "hud overlay", "heads-up", "heads up display"]
GROUP_KEYWORDS["jobmem"] = ["job hunt", "where are we with", "what did i say about", "what did i decide", "what did i tell you",
                            "my applications", "application status", "remember that i", "note that i", "expected ctc",
                            "my expectations"]
GROUP_KEYWORDS["errorwatch"] = ["the fix", "fix it", "that error", "this error", "the error", "traceback", "exception",
                                "error watch", "why did that fail", "why did it fail", "what went wrong", "stack trace",
                                "build failed", "crashed"]
GROUP_KEYWORDS["clipboard"] += ["into a table", "make this", "undo the clipboard", "restore the clipboard", "shorten this",
                                "make it formal", "bullet points", "csv", "what i copied", "this code", "comment this"]
GROUP_KEYWORDS["protocol"] += ["layout", "arrange", "snap", "side by side", "on the left", "on the right", "left half",
                               "right half", "do not disturb", "notifications", "minimise all", "minimize all",
                               "clear my desktop", "show desktop", "my setup", "clean slate", "back to normal",
                               "my windows", "the windows"]


_GROUP_RE = {g: re.compile(r"\b(" + "|".join(re.escape(w) for w in words) + r")", re.I)
             for g, words in GROUP_KEYWORDS.items()}


def route(text: str) -> set[str]:
    groups = {g for g, rx in _GROUP_RE.items() if rx.search(text)} | ALWAYS_GROUPS
    if "apps" in groups:                  # "open X" may be a website - keep browser control available
        groups.add("browser")
    if "browser" in groups:
        groups.add("webagent")            # multi-step site tasks
    if "research" in groups or "mission" in groups:
        groups.add("tasks")               # long jobs can go to the background
    if groups & {"jobs", "opps", "referrals", "linkedin", "jobguard", "offers", "career"}:
        groups.add("jobmem")              # job hunt memory + notes
    if groups & {"email", "memory", "kb", "findfile", "career"}:
        groups.add("askdata")             # questions about his own stuff
    return groups


def schemas(groups: set[str] | None = None) -> list[dict]:
    """Tool definitions for the given groups (None = all tools)."""
    return [{
        "type": "function",
        "function": {
            "name": t.name,
            "description": t.description,
            "parameters": {"type": "object", "properties": t.parameters, "required": t.required},
        },
    } for t in TOOLS.values() if groups is None or TOOL_GROUPS.get(t.name, "shell") in groups]


def run(name: str, raw_args: str | dict, confirm_fn: Callable[[str, str], bool]) -> str:
    t = TOOLS.get(name)
    if not t:
        return f"Error: there is no tool called {name}."
    try:
        args = raw_args if isinstance(raw_args, dict) else json.loads(raw_args or "{}")
    except json.JSONDecodeError:
        return "Error: arguments were not valid JSON."
    args = {k: v for k, v in args.items() if v is not None and k in t.parameters}

    try:                                                   # focus mode: refuse distractions before even asking
        from skills.focus import blocked_reason
        reason = blocked_reason(name, args)
        if reason:
            return reason
    except Exception:
        pass

    if t.confirm and name not in config.NO_CONFIRM:
        try:
            msg = t.confirm(**args) if callable(t.confirm) else t.confirm
        except Exception:
            msg = f"run {name.replace('_', ' ')}"
        spoken, detail = msg if isinstance(msg, tuple) else (msg, "")
        if spoken and not confirm_fn(spoken, detail):        # confirm returning None = harmless, no question
            return "The user declined permission. Do NOT perform this action; acknowledge briefly."

    try:
        result = t.func(**args)
    except TypeError as e:
        from core.issues import log_issue
        log_issue("tool_error", name=name, args=args, result=f"bad arguments: {e}")
        return f"Error: bad arguments for {name}: {e}"
    except Exception as e:
        from core.issues import log_issue
        log_issue("tool_error", name=name, args=args, result=f"{type(e).__name__}: {e}")
        return f"Error while running {name}: {type(e).__name__}: {e}"
    out = result if isinstance(result, str) else json.dumps(result, default=str)
    if out.startswith(("Error", "Failed")) or "unavailable" in out[:80].lower():
        from core.issues import log_issue
        log_issue("tool_error", name=name, args=args, result=out[:300])
    elif not out.startswith("Error"):
        try:
            from skills.routines import log_tool          # routines are learned from everyday actions
            log_tool(name, args)
        except Exception:
            pass
    return out[:4000]
