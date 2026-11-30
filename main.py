"""JARVIS / FRIDAY - main loop.

Usage:
  python main.py            voice mode with the dashboard window (say "Jarvis, ..." or "Friday, ...")
  python main.py --no-ui    voice mode, console only
  python main.py --text     type instead of talking (console)
  python main.py --mute     no spoken output (text replies only)
"""
import os
import re
import sys
import threading
import time

import config
from core import ui
from core.brain import Brain
from core.events import announcements, set_progress
import skills  # noqa: F401  (registers all tools)
from skills.productivity import start_scheduler
from skills.monitor import start_monitor
from skills import languages, memory, protocols

TEXT_MODE = "--text" in sys.argv
MUTE = "--mute" in sys.argv
USE_UI = config.DASHBOARD and not TEXT_MODE and "--no-ui" not in sys.argv

SWITCH_RE = re.compile(r"\b(switch|change|swap)\b.*\b(to|over to)?\s*(jarvis|friday)\b", re.I)
# "Jarvis, shutdown" closes JARVIS itself (not the laptop - that's "shut down the laptop").
EXIT_RE = re.compile(
    r"^(please |okay |ok )?(shut ?down|shut yourself down|power down|power off|turn yourself off|switch yourself off|"
    r"close yourself|close|exit|quit|goodbye|bye|go offline|go to sleep|sleep mode|terminate|deactivate)"
    r"( now| please| yourself| jarvis| friday)*$", re.I)

if sys.stdout is None:            # started with pythonw (autostart): keep a log file instead of a console
    (config.ROOT / "data").mkdir(exist_ok=True)
    sys.stdout = sys.stderr = open(config.ROOT / "data" / "jarvis.log", "a", encoding="utf-8", buffering=1)
from core.issues import install as _install_issue_log
_install_issue_log()              # problems seen in the log feed the nightly self-review


def parse_yes_no(text: str) -> bool | None:
    low = " " + re.sub(r"[^a-z' ]", " ", text.lower()) + " "
    if any(f" {w} " in low for w in config.NO_WORDS):
        return False
    if any(f" {w} " in low for w in config.YES_WORDS):
        return True
    return None


def boot(line: str):
    print(f"  {line}")
    ui.boot(line)


QUIET_RE = re.compile(r"^(ok(ay)? )?(stop|stop talking|never ?mind|cancel|quiet|be quiet|shut up|enough|that'?s enough|"
                      r"hush|silence|ok|okay|thanks|thank you)( jarvis| friday| sir)?$", re.I)


class StreamSpeaker:
    """Receives a reply sentence by sentence while the AI is still writing it and speaks it straight away."""

    def __init__(self, assistant):
        self.a = assistant
        self.q = None
        self.threads: list[threading.Thread] = []
        self.started = False

    def text(self, s: str):
        if self.q is None:                       # a new spoken segment
            import queue
            self.q = queue.Queue()
            t = threading.Thread(target=self._play, args=(self.q,), daemon=True)
            t.start()
            self.threads.append(t)
        self.q.put(s)

    def end(self):
        if self.q is not None:
            self.q.put(None)
            self.q = None

    def _play(self, q):
        if not self.started:
            self.started = True
            ui.state("speaking")
            if not TEXT_MODE:
                self.a.listener.reset_barge()
        self.a.voice.say_stream(iter(q.get, None), self.a.persona)

    def finish(self):
        self.end()
        for t in self.threads:
            t.join()
        ui.state("idle")


class Assistant:
    def __init__(self):
        print("Booting systems...")
        self._persona = config.DEFAULT_PERSONA
        ui.persona(self._persona)
        boot("Initialising core systems")
        boot("Loading voice synthesis matrix")
        from core.tts import Voice
        self.voice = Voice()
        self.voice.muted = MUTE
        self.voice.level_cb = ui.level
        boot("Establishing uplink to cognitive servers")
        self.brain = Brain()
        self.brain.history = memory.load_session()     # pick up the conversation where it left off (last 24 h)
        try:
            from skills import career_memory
            n = career_memory.backfill_from_conversations()
            if n:
                print(f"  [job memory: imported {n} past job-hunt exchanges]")
                threading.Thread(target=career_memory.summarise, daemon=True).start()
        except Exception as e:
            print(f"  [job memory backfill: {e}]")
        if not TEXT_MODE:
            boot("Calibrating speech recognition")
            from core.stt import Ears
            from core.listener import Listener
            self.ears = Ears()
            boot(f"Speech recognition online ({self.ears.device})")
            boot("Opening audio sensors")
            self.listener = Listener(self.voice)
            self.voice.interrupt_check = self.listener.check_barge_in
            if config.WAKE_BARGE_IN:
                self.voice.wake_interrupt_check = self.listener.check_wake_barge
            from core.events import set_listen
            set_listen(lambda timeout: self.listener.listen(timeout=timeout, max_seconds=12, end_silence_ms=900))
        languages.set_voice(self.voice)
        boot("Starting scheduler and system monitor")
        start_scheduler()
        start_monitor()
        if not TEXT_MODE:
            boot("Arming proactive alerts and push-to-talk")
            from skills.proactive import start_proactive
            from skills.wellbeing import start_screen_time
            from core.hotkey import start_hotkey
            start_proactive()
            start_screen_time()
            start_hotkey(self.voice)
            if config.WAKE_ENGINE == "smart":
                boot("Loading wake-word detector")
                try:
                    from core.wake import warm_up
                    warm_up()
                except Exception as e:
                    print(f"  [smart wake word unavailable ({e}) - using full transcription]")
                    config.WAKE_ENGINE = "whisper"
            if config.VOICE_ID:
                from core import voiceid
                if voiceid.enabled():
                    boot("Loading voice identification")
                    try:
                        voiceid.score(__import__("numpy").zeros(16000, "float32"))
                        voiceid.embed(__import__("numpy").zeros(16000, "float32"))
                    except Exception as e:
                        print(f"  [voice id unavailable: {e}]")
        set_progress(self.say)               # lets long tasks (research) give spoken updates
        from core.events import set_confirm
        set_confirm(self.confirm)            # missions / computer control ask permission through this
        boot(f"{len(__import__('core.tools', fromlist=['TOOLS']).TOOLS)} skills registered")
        boot("All systems nominal")

    # ---------------------------------------------------------------- helpers
    @property
    def persona(self):
        return self._persona

    @persona.setter
    def persona(self, value):
        self._persona = value
        ui.persona(value)

    @property
    def name(self):
        return config.PERSONAS[self.persona]["display"]

    def say(self, text: str):
        print(f"\n{self.name}: {text}\n")
        ui.say(self.persona, text)
        ui.state("speaking")
        if not TEXT_MODE:
            self.listener.reset_barge()
        self.voice.say(text, self.persona)
        ui.state("idle")
        if self.voice.interrupted:
            print("  [interrupted - listening]")

    def heard(self, text: str):
        print(f"You: {text}")
        ui.user(text)

    # ---------------------------------------------------------------- interpreter
    STOP_INTERPRETER = re.compile(r"\b(stop|end|exit|quit)\b.*\b(interpret|interpreter|interpreting|translat)", re.I)

    def interpret(self, text: str, lang_code: str) -> None:
        """Interpreter mode: English -> other language, anything else -> English."""
        target = languages.interpreter["language"]
        if self.STOP_INTERPRETER.search(text):
            languages.interpreter.update(on=False, language=None)
            self.say("Interpreter mode off, sir.")
            return
        self.heard(f"({lang_code}) {text}")
        if lang_code == "en":
            out = languages.translate_text(text, target)
            ui.say(self.persona, f"[{target}] {out}")
            if not languages.speak_in(out, target):
                print(f"  (no {target} voice - shown above)")
        else:
            self.say(languages.translate_text(text, "English"))

    # ---------------------------------------------------------------- permission
    def confirm(self, action: str, detail: str = "") -> bool:
        """Ask permission out loud (and on the dashboard) before an action."""
        question = f"{action} {config.PERSONAS[self.persona]['confirm']}"
        if detail:
            print(f"  >> {detail}")
        ui.ask(question + (f"\n\n{detail}" if detail else ""))
        try:
            for attempt in range(2):
                self.say(question if attempt == 0 else "Sorry sir, was that a yes or a no?")
                if ui.answer["value"] is not None:
                    return self._decided(ui.answer["value"], "clicked")
                if TEXT_MODE:
                    try:
                        answer = input("You (yes/no): ")
                    except EOFError:
                        return False
                else:
                    ui.state("listening")
                    timeout = config.CONFIRM_TIMEOUT * (3 if USE_UI else 1)   # more time to click
                    audio = self.listener.listen(timeout=timeout, should_abort=lambda: ui.answer["value"] is not None)
                    if ui.answer["value"] is not None:
                        return self._decided(ui.answer["value"], "clicked")
                    answer = self.ears.transcribe(audio) if audio is not None else ""
                    print(f"You: {answer or '(no answer)'}")
                    if not answer:
                        print("  [no answer - not proceeding]")
                        return False
                decision = parse_yes_no(answer)
                if decision is not None:
                    return self._decided(decision, "said")
            return False
        finally:
            ui.asked_done()

    @staticmethod
    def _decided(decision: bool, how: str) -> bool:
        print(f"  [permission {'GRANTED' if decision else 'DENIED'} ({how})]")
        return decision

    # ---------------------------------------------------------------- routing
    def find_wake(self, text: str):
        """Return (persona, command) if the phrase addresses Jarvis or Friday, else None."""
        low = text.lower()
        sw = SWITCH_RE.search(low)
        if sw:                                   # "switch to Friday" - keep the whole phrase
            return sw.group(3).lower(), text
        for key, p in config.PERSONAS.items():
            for w in p["wake_words"]:
                m = re.search(rf"\b{w}\b", low)
                if m:
                    command = (text[:m.start()] + text[m.end():]).strip(" ,.!?-")
                    command = re.sub(r"^(hey|hi|okay|ok|yo)\b[\s,]*", "", command, flags=re.I).strip(" ,.!?")
                    return key, command
        return None

    def switch(self, persona: str):
        if persona == self.persona:
            self.say("I'm already here, sir.")
            return
        self.persona = persona
        self.say(config.PERSONAS[persona]["greeting"])

    def speak_announcements(self) -> bool:
        """Speak queued alerts. They join the conversation, so a reply like 'yes' has context.
        Returns True if anything was said."""
        spoke = False
        while not announcements.empty():
            text = announcements.get_nowait()
            ui.notice(text)
            self.brain.history.append({"role": "assistant", "content": text})
            self.brain.last_groups |= __import__("core.tools", fromlist=["route"]).route(text)  # tools for the reply
            self.say(text)
            spoke = True
        return spoke

    def handle(self, command: str) -> bool:
        """Process one command. Returns False if the assistant should shut down."""
        low = command.lower().strip(" .!?")
        if not low:
            self.say("Yes, sir?")
            return True

        m = SWITCH_RE.search(low)
        if m:
            self.switch(m.group(3).lower())
            return True
        dedup = re.sub(r"\b(\w+(?: \w+)?)(\s+\1\b)+", r"\1", re.sub(r"\s+", " ", low.replace(",", " ")).strip())
        if EXIT_RE.match(dedup):                                   # also "close, close" / "shut down shut down"
            self.say("Powering down. Goodbye, sir.")
            return False
        if low in {"forget this conversation", "clear memory", "reset"}:
            self.brain.reset()
            self.say("Conversation cleared, sir.")
            return True
        if QUIET_RE.match(low.replace(",", "")):     # "Jarvis, stop" after interrupting: just go quiet
            print("  [quiet]")
            return True

        t = time.time()
        ui.state("thinking")
        protocols._persona["name"] = self.persona
        prev = [m["content"] for m in self.brain.history if m["role"] in ("user", "assistant")][-2:]
        context = self.context_for(command)
        stream = StreamSpeaker(self) if (config.STREAM_REPLIES and not TEXT_MODE and not self.voice.muted) else None
        try:
            reply = self.brain.think(command, self.persona, self.confirm, stream=stream, context=context)
        finally:
            if stream:
                stream.finish()
        print(f"  [{self.brain.last_model}, {time.time() - t:.1f}s{', streamed' if self.brain.final_streamed else ''}]")
        try:
            memory.log_exchange(command, reply, self.persona)
            memory.save_session(self.brain.history)
        except Exception:
            pass
        try:
            from skills import career_memory
            career_memory.note_exchange(command, reply, sorted(self.brain.last_groups))
        except Exception as e:
            print(f"  [job memory: {e}]")
        self.after_exchange(command, reply, prev)
        if self.brain.final_streamed:
            print(f"\n{self.name}: {reply}\n")
            ui.say(self.persona, reply)
            if self.voice.interrupted:
                print("  [interrupted - listening]")
        else:
            self.say(reply)
        return True

    def start_live(self, view: str, persona: str, first_text: str | None = None, idle_minutes: float | None = None):
        """Hand the mic and speaker to a real-time Gemini session; resume normal mode when it ends."""
        from core import live
        while self.voice.speaking.is_set():
            time.sleep(0.05)

        def ended(session):
            t = session.transcript
            if t:                                  # keep the conversation in normal mode's memory
                lines = [f"{'User' if w == 'user' else 'You'}: {x}" for w, x in t[-16:]]
                self.brain.history.append({"role": "system", "content": "Summary of the live voice conversation that "
                                           "just happened:\n" + "\n".join(lines)[-3000:]})
                for i in range(len(t) - 1):
                    if t[i][0] == "user" and t[i + 1][0] == "assistant":
                        try:
                            memory.log_exchange(t[i][1], t[i + 1][1], persona)
                        except Exception:
                            pass
            if session.error:
                ui.notice(f"Live session error: {session.error}")
                announcements.put("I'm sorry sir, the live connection failed. I'm back in normal mode.")
            else:
                ui.notice("Live session ended - back to normal mode.")
            print("  [live session ended]")
        ui.notice(f"Live session starting ({'voice only' if view == 'none' else view})")
        live.LiveSession(view, persona, first_text=first_text, idle_minutes=idle_minutes, on_end=ended).start()

    def context_for(self, command: str) -> list[str]:
        """Extra context for one request: what's on screen, who's mentioned, how the user sounds."""
        out = []
        for name, fn in (("screen", "core.screen_context:context_for"), ("people", "skills.people:context_for")):
            try:
                mod, f = fn.split(":")
                c = getattr(__import__(mod, fromlist=[f]), f)(command)
                if c:
                    out.append(c)
            except Exception as e:
                print(f"  [{name} context failed: {e}]")
        try:
            from core.tone import hint_for_prompt
            h = hint_for_prompt()
            if h:
                out.append(h.strip())
        except Exception:
            pass
        return out

    def after_exchange(self, command: str, reply: str, prev: list[str]):
        """Background learning after each exchange: corrections -> rules, people/projects mentioned."""
        def work():
            for fn in ("skills.corrections:learn_from", "skills.people:learn_from_exchange"):
                try:
                    mod, f = fn.split(":")
                    getattr(__import__(mod, fromlist=[f]), f)(command, reply, prev)
                except Exception as e:
                    print(f"  [{fn} failed: {type(e).__name__}: {e}]")
        threading.Thread(target=work, daemon=True).start()

    def typed(self, cmd: str) -> bool:
        """A typed command (console or dashboard). The wake word is optional."""
        if languages.interpreter["on"]:
            self.interpret(cmd, "en" if cmd.isascii() else "other")
            return True
        wake = self.find_wake(cmd)
        command = cmd
        if wake:
            persona, command = wake
            if persona != self.persona and not SWITCH_RE.search(cmd):
                self.persona = persona          # calling a name brings that assistant forward
                if not command:
                    self.say(config.PERSONAS[persona]["greeting"])
                    return True
        return self.handle(command)

    # ---------------------------------------------------------------- loops
    def run_text(self):
        self.say(config.PERSONAS[self.persona]["greeting"])

        def announcer():                         # reminders/warnings while you're typing
            while True:
                self.say(announcements.get())
        threading.Thread(target=announcer, daemon=True).start()

        while True:
            try:
                cmd = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if cmd and not self.typed(cmd):
                break

    def greeting(self) -> str:
        if config.FACE_GREETING:
            from skills.vision import greet_by_face
            name = greet_by_face()
            if name:
                return f"Welcome back, Mr. {name}. All systems are online."
        return config.PERSONAS[self.persona]["greeting"]

    def startup_briefing(self):
        from skills.briefing import due_today
        if config.BRIEFING_ON_STARTUP and due_today():
            self.handle("Give me my daily briefing.")

    def run_voice(self):
        self.say(self.greeting())
        self.startup_briefing()
        print('Listening... say "Jarvis, ..." or "Friday, ..."  (Ctrl+C to quit)\n')
        follow_up_until = ptt_until = 0.0         # push-to-talk also skips the voice-ID check
        from core.hotkey import pressed as ptt, snip_pressed, chime
        from core import live
        while True:
            req = live.take_pending()
            if req:                                        # a tool asked for a live / natural-voice session
                self.start_live(**req)
            if live.active.is_set():                       # the live session owns the mic and speaker
                s = live.current["s"]
                while not announcements.empty():
                    text = announcements.get_nowait()
                    ui.notice(text)
                    if s:
                        s.inject(text)
                if ptt.is_set():                           # push-to-talk during a session = end it
                    ptt.clear()
                    if s:
                        s.stop()
                time.sleep(0.2)
                continue
            if self.speak_announcements():
                follow_up_until = time.time() + config.FOLLOW_UP_SECONDS   # reply without the wake word
            if snip_pressed.is_set():                      # Ctrl+Alt+S: drag a box, JARVIS explains it
                snip_pressed.clear()
                from skills.content import capture_region
                if capture_region():
                    self.heard("(screen region captured)")
                    if not self.handle("I just captured part of my screen. Use analyze_capture to read it and "
                                       "briefly tell me what it is, then ask what I'd like done with it."):
                        return
                    follow_up_until = time.time() + config.FOLLOW_UP_SECONDS
            if ptt.is_set():                               # push-to-talk: listen now, no wake word needed
                ptt.clear()
                chime()
                ui.ptt()
                follow_up_until = ptt_until = time.time() + config.FOLLOW_UP_SECONDS
            while not ui.commands.empty():                 # typed into the dashboard
                cmd = ui.commands.get_nowait()
                self.heard(cmd)
                if not self.typed(cmd):
                    return
                follow_up_until = time.time() + config.FOLLOW_UP_SECONDS
            # long-form modes: no wake word, longer answers, longer pauses allowed before a phrase ends
            from skills.career import interview_active
            from skills.productivity2 import dictation_active, dictation_utterance
            from skills.journal import check_in_active, check_in_utterance
            dictating, interviewing, checking_in = dictation_active(), interview_active(), check_in_active()
            long_mode = dictating or interviewing or checking_in
            in_follow_up = long_mode or time.time() < follow_up_until
            ui.state("idle" if ui.mic_paused.is_set() else "listening")
            audio = self.listener.listen(
                timeout=None if long_mode else (max(0.5, follow_up_until - time.time()) if in_follow_up else None),
                max_seconds=120 if long_mode else 15,
                end_silence_ms=1800 if long_mode else 800,
                should_abort=lambda: (not announcements.empty() or not ui.commands.empty() or ptt.is_set()
                                      or snip_pressed.is_set()),
            )
            if audio is None:
                if not in_follow_up or time.time() >= follow_up_until:
                    follow_up_until = 0.0
                continue
            if ui.mic_paused.is_set():
                continue
            if languages.interpreter["on"]:              # no wake word needed while interpreting
                text, lang = self.ears.transcribe_any(audio)
                if text:
                    self.interpret(text, lang)
                continue
            if not in_follow_up and config.WAKE_ENGINE == "smart":
                # efficient wake check: background talk is never fully transcribed
                from core.wake import is_addressed
                addressed, why = is_addressed(audio)
                if not addressed:
                    continue
                print(f"  [wake: {why}]")
            if not long_mode and config.VOICE_ID and time.time() > ptt_until:   # only obey the enrolled voice
                from core.voiceid import is_owner
                owner, sim = is_owner(audio)
                if not owner:
                    print(f"  [voice id: not the owner ({sim:.2f}) - ignored]")
                    ui.tool("voice id", f"ignored an unrecognised voice ({sim:.2f})")
                    continue
            text = self.ears.transcribe(audio)
            if not text:
                continue
            if not long_mode and config.TONE_AWARE:
                try:
                    from core.tone import analyse
                    mood = analyse(audio, text)
                    if mood:
                        print(f"  [tone: {mood}]")
                except Exception:
                    pass
            if dictating:                               # dictation: everything said goes into the document
                self.heard(text)
                reply = dictation_utterance(text)
                if reply:
                    self.say(reply)
                continue
            if checking_in:                             # end-of-day check-in: answers go straight to the journal
                self.heard(text)
                ui.state("thinking")
                self.say(check_in_utterance(text))
                continue
            if interviewing:                            # mock interview: every answer goes to the interviewer
                self.heard(text)
                if not self.handle(text if re.search(r"\b(stop|end|quit|finish)\b.{0,15}\binterview", text, re.I)
                                   else f"[Interview answer - pass verbatim to interview_answer]: {text}"):
                    return
                continue

            wake = self.find_wake(text)
            if wake:
                persona, command = wake
                self.heard(text)
                if persona != self.persona and not SWITCH_RE.search(text):
                    self.persona = persona          # calling a name brings that assistant forward
                    if not command:
                        self.say(config.PERSONAS[persona]["greeting"])
                        follow_up_until = time.time() + config.FOLLOW_UP_SECONDS
                        continue
            elif in_follow_up:
                command = text
                self.heard(text)
            else:
                continue                            # background talk, not for us

            from skills.live_modes import natural_default
            if natural_default() and command and not EXIT_RE.match(command.lower().strip(" .!?").replace(",", "")):
                self.start_live("none", self.persona, first_text=command)    # natural voice is the default engine
                continue
            if not self.handle(command):
                break
            follow_up_until = time.time() + config.FOLLOW_UP_SECONDS


# ==================================================================== entry points
def run_with_dashboard():
    import webview
    from core.tray import start_tray

    window = webview.create_window(
        "J.A.R.V.I.S.", str(config.ROOT / "ui" / "dashboard.html"), js_api=ui.Api(),
        width=1280, height=800, min_size=(900, 620), background_color="#03080d",
        hidden=config.HUD_MODE == "mini")
    ui.window = window
    try:
        import pyautogui
        sw, sh = pyautogui.size()
    except Exception:
        sw, sh = 1920, 1080
    mini = webview.create_window(          # small floating arc reactor, bottom-right, always on top
        "J.A.R.V.I.S. mini", str(config.ROOT / "ui" / "mini.html"), js_api=ui.Api(), width=170, height=190,
        x=sw - 200, y=sh - 260, frameless=True, on_top=True, transparent=True, easy_drag=True,
        hidden=config.HUD_MODE != "mini", background_color="#000000")
    ui.mini = mini
    overlay = webview.create_window(       # see-through, click-through HUD at the top-right edge of the screen
        ui.OVERLAY_TITLE, str(config.ROOT / "ui" / "overlay.html"), width=360, height=min(620, sh - 160),
        x=sw - 372, y=56, frameless=True, on_top=True, focus=False, hidden=True, transparent=True,
        background_color="#000000")
    ui.overlay = overlay
    state = {"quitting": False, "tray": None}

    def quit_all():
        state["quitting"] = True
        try:
            from core.singleton import kill_other_instances
            n = kill_other_instances()                # "shut down completely": duplicates too
            if n:
                print(f"  [ended {n} other J.A.R.V.I.S. process(es)]")
        except Exception:
            pass
        try:
            if state["tray"]:
                state["tray"].stop()        # remove the tray icon so no ghost icon is left behind
            window.destroy()
        except Exception:
            pass
        finally:
            os._exit(0)

    def on_closing():                       # closing the window hides it; JARVIS keeps running in the tray
        if state["quitting"] or not config.TRAY:
            os._exit(0)
        if config.HUD_MODE == "mini":       # closing the dashboard goes back to the floating logo
            ui.show_mini(True)
            return False
        window.hide()
        if not state.get("told_tray") and state["tray"]:
            state["told_tray"] = True
            try:
                state["tray"].notify("Still running in the tray (I'll keep listening). To quit completely, use "
                                     "Shut down on the dashboard or in the tray menu.", "J.A.R.V.I.S.")
            except Exception:
                pass
        return False

    window.events.closing += on_closing
    ui.shutdown_hook = quit_all

    def bring_to_front():                   # another launch asked us to show up instead of starting a 2nd JARVIS
        ui.show_mini(False)
        window.show()
        window.restore()
        ui.notice("Already running, sir - here I am.")
    from core.singleton import on_show_request
    on_show_request(bring_to_front)

    def main_thread():
        time.sleep(0.8)                     # let the page load so the boot sequence is visible
        try:
            a = Assistant()
            ui.start_feeds()
            try:
                from skills import skywatch
                skywatch.start()               # flights / ISS / quakes / rain for the globe
            except Exception as e:
                print(f"  [skywatch unavailable: {e}]")
            if config.TRAY:
                state["tray"] = start_tray(window, quit_all)

            def shutdown_with_goodbye():            # the dashboard's Shut down button
                try:
                    a.voice.stop()
                    ui.say(a.persona, "Shutting down. Goodbye, sir.")
                    a.voice.say("Shutting down. Goodbye, sir.", a.persona)
                except Exception:
                    pass
                quit_all()
            ui.shutdown_hook = shutdown_with_goodbye
            ui.ready()
            try:
                from skills.hud import overlay_wanted
                ui.show_overlay(overlay_wanted())       # (a transparent page shows itself on load; hide if off)
                if config.HUD_MODE == "mini":
                    ui.glass_mini()                     # see-through background behind the arc-reactor logo
            except Exception as e:
                print(f"  [HUD overlay unavailable: {e}]")
            time.sleep(1.2)
            a.run_voice()
        except Exception as e:
            import traceback
            traceback.print_exc()
            ui.boot(f"FAULT: {e}")
            time.sleep(8)
        quit_all()

    webview.start(main_thread, private_mode=False)


if __name__ == "__main__":
    if not TEXT_MODE:
        from core import singleton
        if not singleton.acquire():
            print("J.A.R.V.I.S. is already running - bringing it to the front.")
            sys.exit(0)
    if USE_UI:
        run_with_dashboard()
    else:
        a = Assistant()
        try:
            a.run_text() if TEXT_MODE else a.run_voice()
        except KeyboardInterrupt:
            print("\nShutting down.")
