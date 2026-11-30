<div align="center">

<img src="assets/jarvis.ico" width="88" alt="">

# J.A.R.V.I.S. / F.R.I.D.A.Y.

**A voice-first personal AI assistant for Windows with 257 tools. It runs entirely on free tiers.**

It sees, listens, browses, codes and job-hunts, and it asks before doing anything risky.

`Python` · `Groq` · `Gemini` · `Ollama` · `faster-whisper` · `Kokoro TTS` · `openWakeWord` · `OpenCV` · `MediaPipe` · `Playwright` · `pywebview`

</div>

---

## Highlights

| | |
|---|---|
| **~0.8 s to first word** | Replies stream from the LLM and are spoken sentence by sentence while the model is still writing |
| **3-tier brain failover** | Groq → Gemini → local Ollama. Actions that already ran are passed to the next model so a failover never repeats them |
| **257 tools on an 8k TPM budget** | Tools are routed by keyword and history is compacted, so everything fits inside Groq's free tokens-per-minute limit |
| **Permission gate** | Everyday actions just happen. Risky ones (send, delete, pay, run code, shutdown) need a spoken "yes" |
| **Honesty check** | The brain cross-checks claimed actions against the tools that actually ran, which catches hallucinated "done!" replies |
| **Two personas** | J.A.R.V.I.S. (British male) and F.R.I.D.A.Y. (female), switchable by voice, with blended Kokoro voices |
| **Costs nothing to run** | Speech, wake word, voice ID, faces and OCR run locally. The cloud LLMs use free tiers |

## Architecture

```
 Mic ──► Wake word ──► Whisper STT ──► Voice ID + tone ──► Brain router ──► Tool router ──► Actions
 (clap / PTT)  openWakeWord   faster-whisper (GPU)   TitaNet · prosody     Groq → Gemini     257 tools      PC · browser
                                                                           → Ollama          permission     Google · WhatsApp
                                                                           honesty check     gate           vision · HUD
                                                       ▲                                        │
                                                       └──────────── tool results (multi-step) ─┘
                                                                                                 ▼
                                                                         Kokoro TTS (streaming, interruptible)
```

More detail in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## What it can do

<details open><summary><b>Voice &amp; interaction</b></summary>

Smart wake word (model, then a quick Whisper check) · double-clap and Ctrl+Alt+J push-to-talk · barge-in (say "Jarvis" to interrupt) · voice ID (only obeys the enrolled voice) · tone awareness · conversation mode · Gemini Live natural-voice mode · dictation · live translator / interpreter
</details>

<details><summary><b>Vision &amp; screen</b></summary>

"What am I holding?" camera vision · face recognition and intruder guard mode · presence mode (pauses media when you look away, locks when you leave) · hand gestures · posture guardian · screen awareness through local Windows OCR ("explain this") · snip-and-explain (Ctrl+Alt+S) · error watcher for terminals and VS Code
</details>

<details><summary><b>Research &amp; web</b></summary>

Tavily web search · multi-round deep-research agent that writes cited Markdown and DOCX reports · Playwright browser control in a separate Chrome profile · autonomous web-form agent (never pays, confirms before submitting, pauses for passwords) · price watcher · skywatch (live flights, ISS via SGP4, earthquakes, rain radar on a 3D globe)
</details>

<details><summary><b>Productivity &amp; life</b></summary>

Morning briefing · Gmail triage, cleanup and bill detection · Google Calendar · WhatsApp messaging · reminders, notes, to-dos, habits, expenses · window layouts · focus mode · named "protocols" (routines) · routine detection · weekly review · journal with mood patterns · clipboard magic
</details>

<details><summary><b>Career</b></summary>

Daily job finder (Greenhouse / Lever / Ashby APIs for 47 companies plus job-site search, with location and role filters) · ATS-tailored résumés and cover letters · application tracker built from Gmail · interview reminders and prep plans · mock interviews · offer comparison with an Indian new-regime tax calculator
</details>

<details><summary><b>Agents &amp; self-improvement</b></summary>

Background tasks · missions · long-term goals agent with an approval queue · "council" of 4 models for hard decisions · **self-build**: writes new skill modules, checks them with an AST safety pass, and installs them only after you review them · nightly self-review that turns mistakes into rules · corrections that become lasting behaviour rules
</details>

<details><summary><b>Interface</b></summary>

Iron Man glass dashboard (pywebview) · arc-reactor mini HUD · transparent click-through overlay (WebView2 + DWM) · three.js hologram and 3D knowledge graph · system diagnostics window · tray icon
</details>

## Quick start

> Windows 10/11, Python 3.11+, an NVIDIA GPU is recommended for Whisper (it also runs on CPU).

```powershell
git clone https://github.com/Ashish-Gidijala/jarvis-assistant.git
cd jarvis-assistant
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
copy .env.example .env      # then paste your free API keys
```

1. **Keys.** Get free keys from [Groq](https://console.groq.com), [Google AI Studio](https://aistudio.google.com/apikey) and [Tavily](https://tavily.com), and put them in `.env`.
2. **Models.** Download the local model files listed in [`models/README.md`](models/README.md).
3. **Run.** Start it with `python main.py` or `Start JARVIS.bat`, then say *"Jarvis"*.
4. **Optional.** Set up Gmail and Calendar with [`SETUP_GOOGLE.md`](SETUP_GOOGLE.md), and add Ollama with `ollama pull llama3.2:3b` for an offline brain.

Personal settings (name, city, personas, quiet hours, confirmation rules) are in [`config.py`](config.py).

## Project layout

```
main.py            voice loop, startup, conversation modes
config.py          every setting in one place
core/              brain, tools registry, STT/TTS, wake word, voice ID, live mode, UI bridge
skills/            60+ skill modules, each registering tools with @tool(...)
skills/custom/     skills JARVIS writes for itself (after you review them)
ui/                dashboard, HUD overlay, hologram, knowledge graph, diagnostics
```

Adding a tool:

```python
from core.tools import tool

@tool("coin_flip", "Flip a coin.", {}, [])
def coin_flip():
    import random
    return random.choice(["Heads", "Tails"])
```

Then add its name to a keyword group in `core/tools.py` (`TOOL_GROUPS`) so the router can find it.

## Privacy

All personal data (memory, voiceprint, job tracker, logs, browser profile) stays in `data/` on your machine, and `data/` is git-ignored. Camera and screen are only used when you ask, or when you switch on a mode that needs them.

## License

MIT. See [LICENSE](LICENSE).

<div align="center"><sub>Built by <a href="https://www.linkedin.com/in/ashish-gidijala/">Ashish Gidijala</a></sub></div>
