# Keeping JARVIS running without Claude

Everything JARVIS uses day to day is free and independent: Groq, Gemini and Tavily keys in `.env`, plus local models. Nothing here needs Claude.

## 1. Code changes and bug fixes: `Fix JARVIS.bat`

Double-click **Fix JARVIS.bat**, then either:
- type a number to pick an idea from `IMPROVEMENTS_TODO.md` (JARVIS writes these during its nightly self-review), or
- describe what you want in plain English, e.g. *"the weather answer is too long, keep it to one sentence"*.

It picks the right files, asks Gemini (free) for a minimal edit, checks the syntax and shows you the exact diff. Nothing changes until you type `y`. Every file it touches is backed up first.

| Command (in the jarvis folder) | What it does |
|---|---|
| `Fix JARVIS.bat` | interactive |
| `Fix JARVIS.bat "your request"` | one-shot |
| `Fix JARVIS.bat "request" --files skills/web.py` | you choose the file (use this if it picks the wrong one) |
| `Fix JARVIS.bat --dry-run "request"` | show the diff only |
| `Fix JARVIS.bat --undo` | restore the files from the last fix |

**Restart JARVIS after applying a fix** (tray icon → Shut down, then open it again).

## 2. New abilities: just ask JARVIS

*"Jarvis, learn how to …"* makes JARVIS write a new skill itself (`learn_new_skill`), safety-check it, open it in Notepad for you to read, and install it after you say yes. *"Jarvis, improve the … skill"* changes it later.

## 3. When something breaks

1. Check `data\jarvis.log`. The last lines usually name the error.
2. Copy the error and run `Fix JARVIS.bat "fix this error: <paste>"`.
3. If a fix made things worse, run `Fix JARVIS.bat --undo`.
4. If the brain stops answering, a free key has probably hit its limit or expired. Get a new one from console.groq.com or aistudio.google.com/apikey and paste it into `.env`.
5. If Google says the token expired, double-click `Connect Google.bat` again.

## 4. Model names change over time

If replies fail with "model not found", open `config.py` and update `GROQ_MODELS` / `GEMINI_MODELS` with current names from console.groq.com/docs/models and ai.google.dev/gemini-api/docs/models.

## 5. Free chat help for bigger questions

For bigger questions, paste the relevant file into **Google AI Studio** (aistudio.google.com, free, very large context) and ask there. Then apply its suggestion with `Fix JARVIS.bat` so you get a backup and a diff.

## Never delete

`data\` holds your memory, job-hunt history, voiceprint and conversation history. Back it up occasionally by copying the folder to Google Drive or a USB drive.
