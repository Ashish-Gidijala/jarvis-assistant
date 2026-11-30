"""Importing this package registers every skill's tools."""
from skills import (apps, system, files, productivity, monitor, web, vision,  # noqa: F401
                    google_services, messaging, briefing, memory, coding, documents, languages, protocols,
                    personal, life, study, proactive, browser, gmail_tools, content, computer, missions, focus,
                    gestures, extras, hud, career, finance, travel, wellbeing, productivity2, journal, self_build,
                    voice_security, tasks, people, corrections, routines, projects, askdata, presence, hologram,
                    live_modes, council, goals_agent, self_review, studio, research_pro, skywatch, knowledge_graph,
                    web_agent, job_finder, applications, job_guard, offers, diagnostics, workspace, error_watch,
                    clipboard_pro, career_memory)

self_build.load_all()          # skills JARVIS wrote for himself (skills/custom/) - broken ones are skipped
