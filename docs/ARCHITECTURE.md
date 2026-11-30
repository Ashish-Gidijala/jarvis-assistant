# Architecture

## 1. The voice loop (`main.py`, `core/listener.py`)

1. **Wake.** `core/wake.py` runs openWakeWord (`hey_jarvis`, score ≥ `WAKE_THRESHOLD`). When it fires, Whisper `tiny.en` transcribes the first 2.5 s to confirm the user actually said a wake word. Only speech that is addressed to JARVIS gets fully transcribed, which saves GPU time and avoids false triggers. Double-clap and the Ctrl+Alt+J hotkey (`core/hotkey.py`) skip this step.
2. **Hear.** `core/stt.py` runs faster-whisper (`small`) on the GPU, with a hint prompt for names.
3. **Who and how.** `core/voiceid.py` compares a TitaNet-small speaker embedding (sherpa-onnx) against the enrolled voiceprint. `core/tone.py` compares pitch, energy and speaking rate against the user's personal baseline, then adds a short hint to the prompt (for example "sounds rushed, be brief").
4. **Think.** `core/brain.py` (see below).
5. **Speak.** `core/tts.py` uses Kokoro ONNX with blended voices (e.g. `bm_george:0.6,bm_fable:0.4`). Audio plays through one continuous `sounddevice` stream with growing chunk sizes, so the first words come out quickly and nothing stalls mid-sentence. Speech can be interrupted by talking over it (headphones) or by saying "Jarvis" (speakers, with an echo tail guard).

## 2. The brain (`core/brain.py`)

- **Streaming.** `_Gate` reads the token stream and releases complete sentences to `tts.say_stream`. The first word is spoken roughly 0.8 s after the user stops talking.
- **Failover chain.** `GROQ_MODELS` → `GEMINI_MODELS` → Ollama (`llama3.2:3b`). When a model fails part-way through a turn, the next one receives an *"ALREADY DONE in this turn"* list, so actions such as sending a message are never repeated.
- **Honesty check.** A `CLAIMS` regex detects replies that claim an action ("I've sent…", "focus mode ended"). These are checked against the tools that actually ran in the turn. Unsupported claims are rejected and the model is asked again. This was added after a small model hallucinated actions.
- **Context.** Each request carries extra context such as screen OCR when the user says "this", the job-hunt brief for career questions, learned rules, memory and personality. History is compacted to `HISTORY_TURNS`.

## 3. Tools (`core/tools.py`, `skills/`)

- Every skill registers functions with `@tool(name, description, params, required, confirm=...)`.
- **Routing.** Free-tier Groq allows 8,000 tokens per minute per model, and sending 257 tool schemas would use all of it at once. `route(text)` matches keyword groups (`GROUP_KEYWORDS`) and sends only the schemas in those groups (`TOOL_GROUPS`). If a request needs more than about 30 tools, it goes to Gemini instead, which has a larger budget.
- **Permission gate.** `run()` checks `config.NO_CONFIRM`. Everyday tools run immediately. Risky ones (send, delete, run code, shutdown, bulk email, clicking Buy/Pay) speak a confirmation and wait for a spoken yes or no. `confirm` can be a function that returns `None` to skip confirmation based on the arguments.
- **Background mode.** `core/events.py` keeps background tasks quiet. While a task runs in the background, it denies confirmations so nothing risky happens unattended.

## 4. Self-improvement

- `skills/self_build.py`: the LLM writes a new skill module, which goes through an **AST safety pass** (risky calls must be declared with `confirm=`). The module opens in Notepad for review and is installed to `skills/custom/` only after a spoken approval.
- `skills/self_review.py` + `core/issues.py`: tool errors and tracebacks are logged to an issue diary. A nightly review proposes improvements (rules, settings, skills, code changes) to an approval queue.
- `skills/corrections.py`: corrections like "no, I meant…" or "don't…" become lasting rules in the system prompt.

## 5. Interface (`core/ui.py`, `ui/`)

- pywebview windows with a JS ↔ Python bridge: the glass dashboard, the arc-reactor mini HUD, diagnostics, the career pipeline, the hologram and the knowledge graph (three.js).
- **Transparent overlay.** WebView2 renders to a GPU surface that ignores Windows colour keys and window regions. The working setup is a transparent pywebview window, black WinForms back colours and `DwmExtendFrameIntoClientArea(-1)`. "Click-through" works by emptying the window region while the cursor hovers over it.

## 6. Data

All state is JSON or JSONL in `data/`, git-ignored. It includes memory, the voiceprint, the job tracker, the session history (kept 24 h), the activity log, the issue diary and the Playwright Chrome profile.
