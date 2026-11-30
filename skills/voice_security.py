"""Voice ID tools: enrol the user's voice, turn the voice lock on/off, check status."""
import numpy as np

import config
from core import events, voiceid
from core.tools import tool

PHRASES = [
    "Jarvis, what's on my calendar today?",
    "Open my email and read the latest messages.",
    "Play some music and turn the volume up a little.",
    "Remind me to call home at seven this evening.",
    "What's the weather going to be like tomorrow?",
]


@tool("enroll_my_voice",
      "Learn the user's voice so JARVIS only obeys him (voice ID). He reads 5 short sentences aloud. Use for "
      "'learn my voice', 'only listen to me', 'set up voice ID'.")
def enroll_my_voice():
    if events._listen_fn is None:
        return "Voice enrolment only works in voice mode (not text mode)."
    vecs, fails = [], 0
    events.progress("Right, sir. Please read each sentence after me, in your normal voice.")
    for i, p in enumerate(PHRASES, 1):
        for attempt in range(2):
            events.progress(f"{'Sentence ' + str(i) if attempt == 0 else 'Once more'}: {p}")
            audio = events.listen_once(10)
            if audio is not None and len(audio) > config.SAMPLE_RATE * 1.0:
                vecs.append(voiceid.embed(audio))
                break
            fails += 1
    if len(vecs) < 4:
        return f"Enrolment didn't work - I only caught {len(vecs)} of 5 sentences. Ask him to try again somewhere quieter."
    m = np.array(vecs)
    sims = m @ m.T
    consistency = float((sims.sum() - len(vecs)) / (len(vecs) * (len(vecs) - 1)))
    voiceid.save_samples(vecs)
    return (f"Voice ID is set up and the voice lock is on (consistency {consistency:.2f}). From now on only his voice "
            "is obeyed; push-to-talk (Ctrl+Alt+J) and typing always work. Tell him he can say 'turn off voice lock' "
            "any time.")


@tool("voice_lock", "Turn the voice lock (only obey the enrolled voice) on or off.",
      {"on": {"type": "boolean"}}, ["on"])
def voice_lock(on: bool):
    if on and not voiceid.enrolled():
        return "His voice isn't enrolled yet - use enroll_my_voice first."
    voiceid.set_lock(on)
    return f"Voice lock {'on - only his voice will be obeyed' if on else 'off - anyone can give commands'}."


@tool("voice_id_status", "Is voice ID set up and is the voice lock on?")
def voice_id_status():
    if not voiceid.enrolled():
        return "Voice ID isn't set up. Say 'learn my voice' to enrol."
    d = voiceid.load()
    return (f"Voice ID enrolled ({len(d.get('samples', []))} voice samples, it keeps adapting). "
            f"Voice lock is {'ON' if d.get('lock', True) and config.VOICE_ID else 'OFF'}.")
