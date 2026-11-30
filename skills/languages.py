"""Translation + interpreter mode. Spoken output where Kokoro has a voice; on-screen text otherwise."""
import config
from core.tools import tool

# language -> (Kokoro voice, Kokoro lang code). Languages not listed are shown on screen instead of spoken.
VOICES = {
    "english": ("bm_george", "en-gb"), "hindi": ("hf_alpha", "hi"), "spanish": ("ef_dora", "es"),
    "french": ("ff_siwis", "fr-fr"), "italian": ("if_sara", "it"), "japanese": ("jf_alpha", "ja"),
    "portuguese": ("pf_dora", "pt-br"), "chinese": ("zf_xiaobei", "cmn"), "mandarin": ("zf_xiaobei", "cmn"),
}
WHISPER_NAMES = {"en": "english", "hi": "hindi", "te": "telugu", "ta": "tamil", "kn": "kannada", "ml": "malayalam",
                 "mr": "marathi", "bn": "bengali", "gu": "gujarati", "pa": "punjabi", "ur": "urdu", "es": "spanish",
                 "fr": "french", "de": "german", "it": "italian", "ja": "japanese", "zh": "chinese", "pt": "portuguese",
                 "ar": "arabic", "ru": "russian", "ko": "korean"}

# Interpreter state, read by main.py
interpreter = {"on": False, "language": None}
_voice = None          # set by main.py so translations can be spoken in the right voice


def set_voice(v):
    global _voice
    _voice = v


def translate_text(text: str, target: str) -> str:
    from core.brain import quick_llm
    return quick_llm(f"Translate into {target}. Output only the translation, in {target} script, nothing else:\n{text}")


def speak_in(text: str, language: str) -> bool:
    """Speak text in a language's voice. Returns False if there's no voice for it (text is printed instead)."""
    v = VOICES.get(language.lower())
    print(f"\n[{language.title()}] {text}\n")
    if not v or _voice is None:
        return False
    _voice.say_raw(text, v[0], v[1])
    return True


@tool("translate", "Translate text into another language and say it aloud in that language (Hindi, Spanish, French, "
                   "Japanese and others are spoken; Telugu, Tamil etc. are shown on screen).",
      {"text": {"type": "string"}, "language": {"type": "string", "description": "Target language"}},
      ["text", "language"])
def translate(text: str, language: str):
    out = translate_text(text, language)
    spoken = speak_in(out, language)
    return f"Translation ({language}): {out}\n" + (
        "Already spoken aloud in that language - just confirm briefly, don't repeat it." if spoken else
        f"No {language} voice available; it's shown on screen. Tell the user that.")


@tool("interpreter_mode",
      "Start or stop live interpreter mode: the user speaks English or the other language and each sentence is "
      "translated to the other one out loud - for talking with someone who speaks that language.",
      {"on": {"type": "boolean"}, "language": {"type": "string", "description": "The other language, e.g. Hindi"}},
      ["on"],
      confirm=lambda on, language=None: f"I'll start interpreting between English and {language}. "
                                        "Say 'stop interpreting' to end." if on else "I'll stop interpreter mode.")
def interpreter_mode(on: bool, language: str | None = None):
    if on and not language:
        return "Which language should I interpret?"
    interpreter.update(on=on, language=(language or "").lower() if on else None)
    if on and language.lower() not in VOICES:
        return (f"Interpreter on for {language}. Note: I can't speak {language} aloud, so its translations "
                "appear on screen; English translations will be spoken.")
    return f"Interpreter mode {'on for ' + language if on else 'off'}."
