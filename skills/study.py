"""Personal knowledge base (ask your own notes/PDFs), learning mode (daily courses), study helper (flashcards)."""
import datetime as dt
import json
import re
import time
from pathlib import Path

import numpy as np

import config
from core.events import progress
from core.tools import tool
from skills.files import _resolve, _walk

KB_DIR = config.ROOT / "data" / "kb"
STUDY_DIR = config.ROOT / "data" / "study"
EXPORT_DIR = Path.home() / "Documents" / "JARVIS Study"
KB_EXT = {".pdf", ".docx", ".pptx", ".xlsx", ".txt", ".md", ".csv"}
EMBED_MODEL, EMBED_DIM = "gemini-embedding-001", 768


def _client(timeout_ms: int = 120_000):
    from google import genai
    from google.genai import types
    return genai.Client(api_key=config.GEMINI_API_KEY, http_options=types.HttpOptions(timeout=timeout_ms))


def _gemini_json(contents, schema_hint: str):
    from google.genai import types
    c = _client()
    last = None
    for model in config.GEMINI_RESEARCH_MODELS:
        try:
            r = c.models.generate_content(model=model, contents=contents, config=types.GenerateContentConfig(
                response_mime_type="application/json", temperature=0.4))
            return json.loads(r.text)
        except Exception as e:
            last = e
    raise RuntimeError(f"Couldn't generate {schema_hint}: {last}")


# ================================================================ knowledge base
def _file_text(p: Path) -> str:
    if p.suffix.lower() == ".pdf":
        from pypdf import PdfReader
        try:
            return "\n".join((pg.extract_text() or "") for pg in PdfReader(str(p)).pages[:300])
        except Exception:
            return ""
    from skills.documents import _text
    try:
        return _text(p)
    except Exception:
        return ""


def _chunk(text: str, size: int = 1200, overlap: int = 200) -> list[str]:
    text = re.sub(r"\s+", " ", text).strip()
    return [text[i:i + size] for i in range(0, len(text), size - overlap) if len(text[i:i + size]) > 80]


def _embed(texts: list[str], task: str) -> np.ndarray:
    from google.genai import types
    c = _client()
    out = []
    for i in range(0, len(texts), 90):
        batch = texts[i:i + 90]
        for attempt in range(4):
            try:
                r = c.models.embed_content(model=EMBED_MODEL, contents=batch, config=types.EmbedContentConfig(
                    task_type=task, output_dimensionality=EMBED_DIM))
                out += [e.values for e in r.embeddings]
                break
            except Exception as e:
                if "429" in str(e) and attempt < 3:
                    time.sleep(20 * (attempt + 1))      # free-tier rate limit: wait and retry
                    continue
                raise
    v = np.array(out, dtype=np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


class KB:
    def __init__(self):
        KB_DIR.mkdir(parents=True, exist_ok=True)
        try:
            self.meta = json.loads((KB_DIR / "meta.json").read_text(encoding="utf-8"))
            self.vecs = np.load(KB_DIR / "vectors.npy")
        except (OSError, json.JSONDecodeError, ValueError):
            self.meta = {"folders": [], "files": {}, "chunks": []}
            self.vecs = np.zeros((0, EMBED_DIM), dtype=np.float32)

    def save(self):
        (KB_DIR / "meta.json").write_text(json.dumps(self.meta, ensure_ascii=False), encoding="utf-8")
        np.save(KB_DIR / "vectors.npy", self.vecs)

    def files_in(self, folder: Path) -> list[Path]:
        own = str(config.ROOT).lower()                    # never index JARVIS's own folder (it lives on the Desktop)
        return [f for f in _walk(folder, 20000) if f.suffix.lower() in KB_EXT and f.stat().st_size < 50 * 2**20
                and not str(f).lower().startswith(own)][:600]

    def remove_file(self, path: str):
        keep = [i for i, c in enumerate(self.meta["chunks"]) if c["file"] != path]
        self.meta["chunks"] = [self.meta["chunks"][i] for i in keep]
        self.vecs = self.vecs[keep] if len(keep) else np.zeros((0, EMBED_DIM), dtype=np.float32)
        self.meta["files"].pop(path, None)

    def index(self, folder: Path) -> tuple[int, int]:
        changed, new_chunks = 0, []
        files = self.files_in(folder)
        for f in files:
            key, mtime = str(f), f.stat().st_mtime
            if self.meta["files"].get(key) == mtime:
                continue
            self.remove_file(key)
            parts = _chunk(_file_text(f))
            if parts:
                new_chunks += [{"file": key, "text": t} for t in parts]
            self.meta["files"][key] = mtime
            changed += 1
        for key in [k for k in self.meta["files"] if k.startswith(str(folder)) and not Path(k).exists()]:
            self.remove_file(key)
        new_chunks = new_chunks[:6000]
        if new_chunks:
            progress(f"Reading {changed} files, {len(new_chunks)} passages. This may take a minute.")
            vecs = _embed([c["text"] for c in new_chunks], "RETRIEVAL_DOCUMENT")
            self.meta["chunks"] += new_chunks
            self.vecs = np.vstack([self.vecs, vecs]) if len(self.vecs) else vecs
        if str(folder) not in self.meta["folders"]:
            self.meta["folders"].append(str(folder))
        self.save()
        return changed, len(new_chunks)


def _kb_confirm(folder: str):
    try:
        n = len(KB().files_in(_resolve(folder)))
    except Exception:
        n = "the"
    return (f"I'll read {n} documents in {folder} into your knowledge base. Their text is sent to Google's "
            "embedding service to make them searchable.")


@tool("kb_add_folder", "Add a folder of notes/PDFs/documents to the personal knowledge base (or refresh it after "
                       "changes) so questions can be answered from the user's own files.",
      {"folder": {"type": "string"}}, ["folder"], confirm=_kb_confirm)
def kb_add_folder(folder: str):
    p = _resolve(folder)
    if not p.is_dir():
        return f"{p} isn't a folder."
    changed, chunks = KB().index(p)
    return f"Knowledge base updated from {p}: {changed} files (re)read, {chunks} new passages."


@tool("kb_ask", "Answer a question from the user's personal knowledge base (their own notes, PDFs and documents). "
                "Use for 'according to my notes...', 'what did my lecture say about...', 'search my documents for...'.",
      {"question": {"type": "string"}}, ["question"])
def kb_ask(question: str):
    kb = KB()
    if not kb.meta["chunks"]:
        return "The knowledge base is empty. Ask me to add a folder of notes first."
    q = _embed([question], "RETRIEVAL_QUERY")[0]
    scores = kb.vecs @ q
    top = np.argsort(-scores)[:6]
    hits = [kb.meta["chunks"][i] | {"score": float(scores[i])} for i in top if scores[i] > 0.45]
    if not hits:
        return "Nothing in the knowledge base seems relevant to that."
    return ("Passages from the user's own files (answer from these, mention which file; say if they don't cover it):\n"
            + "\n\n".join(f"[{Path(h['file']).name}] {h['text']}" for h in hits))


@tool("kb_status", "Show which folders are in the knowledge base and how much it contains.")
def kb_status():
    kb = KB()
    return (f"{len(kb.meta['files'])} files, {len(kb.meta['chunks'])} passages. Folders: "
            + (", ".join(kb.meta["folders"]) or "none"))


@tool("kb_remove_folder", "Remove a folder from the knowledge base.", {"folder": {"type": "string"}}, ["folder"],
      confirm=lambda folder: f"I'll remove {folder} from your knowledge base.")
def kb_remove_folder(folder: str):
    kb, p = KB(), str(_resolve(folder))
    for key in [k for k in kb.meta["files"] if k.startswith(p)]:
        kb.remove_file(key)
    kb.meta["folders"] = [f for f in kb.meta["folders"] if not f.startswith(p)]
    kb.save()
    return "Removed."


# ================================================================ learning mode
def _courses() -> dict:
    try:
        return json.loads((STUDY_DIR / "courses.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_courses(c: dict):
    STUDY_DIR.mkdir(parents=True, exist_ok=True)
    (STUDY_DIR / "courses.json").write_text(json.dumps(c, indent=2, ensure_ascii=False), encoding="utf-8")


def _course_key(topic: str, courses: dict):
    t = topic.lower()
    return next((k for k in courses if t in k or k in t), None)


@tool("start_course", "Start a daily learning course on any topic (e.g. 'Python', 'Japanese', 'stock market basics').",
      {"topic": {"type": "string"}, "minutes_per_day": {"type": "integer"},
       "level": {"type": "string", "enum": ["beginner", "intermediate", "advanced"]},
       "remind_at": {"type": "string", "description": "Daily reminder time HH:MM (optional)"}},
      ["topic"],
      confirm=lambda topic, minutes_per_day=10, level="beginner", remind_at=None:
          f"I'll create a {level} {topic} course, {minutes_per_day} minutes a day"
          + (f", with a reminder at {remind_at}." if remind_at else "."))
def start_course(topic: str, minutes_per_day: int = 10, level: str = "beginner", remind_at: str | None = None):
    plan = _gemini_json(
        f"Design a {level} course on '{topic}' as about 20 short daily lessons of {minutes_per_day} minutes each, "
        'building logically. JSON: {"lessons": ["lesson title", ...]}', "a syllabus")
    courses = _courses()
    courses[topic.lower()] = {"topic": topic, "level": level, "minutes": minutes_per_day, "remind_at": remind_at,
                              "lessons": plan["lessons"], "current": 0, "scores": [],
                              "started": dt.date.today().isoformat()}
    _save_courses(courses)
    return f"Course ready: {len(plan['lessons'])} lessons. First three: " + "; ".join(plan["lessons"][:3])


@tool("next_lesson", "Get today's lesson for a course (content + quiz questions). Teach it conversationally, "
                     "then quiz the user and call record_lesson with their score.",
      {"topic": {"type": "string"}}, ["topic"])
def next_lesson(topic: str):
    courses = _courses()
    key = _course_key(topic, courses)
    if not key:
        return f"No course on {topic}. Courses: {', '.join(courses) or 'none'}."
    c = courses[key]
    if c["current"] >= len(c["lessons"]):
        return "This course is complete! Suggest a follow-up course."
    title = c["lessons"][c["current"]]
    done = c["lessons"][max(0, c["current"] - 3):c["current"]]
    lesson = _gemini_json(
        f"Write lesson {c['current'] + 1} of a {c['level']} course on {c['topic']}: '{title}'. Previous lessons: {done}. "
        f"It must take about {c['minutes']} minutes when spoken: clear explanation, one concrete example, one tip. "
        'Then 3 short quiz questions. JSON: {"lesson": "text to teach (spoken style, no markdown)", '
        '"quiz": [{"q": "...", "a": "..."}]}', "a lesson")
    quiz = "\n".join(f"Q{i + 1}: {x['q']} (answer: {x['a']})" for i, x in enumerate(lesson["quiz"]))
    return (f"Lesson {c['current'] + 1}/{len(c['lessons'])}: {title}\n\n{lesson['lesson']}\n\n"
            f"QUIZ (ask one at a time, don't reveal answers until the user tries):\n{quiz}")


@tool("record_lesson", "Record that today's lesson was finished, with the quiz score, and move to the next lesson.",
      {"topic": {"type": "string"}, "score": {"type": "integer", "description": "Correct answers (0-3)"}}, ["topic"])
def record_lesson(topic: str, score: int = 0):
    courses = _courses()
    key = _course_key(topic, courses)
    if not key:
        return "No such course."
    c = courses[key]
    c["scores"].append({"lesson": c["current"] + 1, "score": score, "date": dt.date.today().isoformat()})
    c["current"] += 1
    c["last_done"] = dt.date.today().isoformat()
    _save_courses(courses)
    avg = sum(s["score"] for s in c["scores"]) / len(c["scores"])
    return f"Progress saved: {c['current']}/{len(c['lessons'])} lessons done, average quiz {avg:.1f}/3."


@tool("course_progress", "Show learning courses and progress.")
def course_progress():
    c = _courses()
    return "\n".join(f"{v['topic']}: lesson {v['current']}/{len(v['lessons'])}, next: "
                     f"{v['lessons'][v['current']] if v['current'] < len(v['lessons']) else 'finished'}"
                     for v in c.values()) or "No courses yet."


# ================================================================ study helper (flashcards)
INTERVALS = [0, 1, 3, 7, 16, 35]       # Leitner boxes: days until a card is due again


def _deck_path(name: str) -> Path:
    return STUDY_DIR / f"deck_{re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_')}.json"


def _find_deck(name: str) -> Path | None:
    p = _deck_path(name)
    if p.exists():
        return p
    hits = [d for d in STUDY_DIR.glob("deck_*.json") if name.lower().replace(" ", "_") in d.stem]
    return hits[0] if hits else None


def _doc_contents(file: str):
    from google.genai import types
    from skills.documents import _locate, _text
    p = _locate(file)
    if not p:
        raise FileNotFoundError(f"Couldn't find a document matching '{file}'.")
    if p.suffix.lower() == ".pdf":
        return p, [types.Part.from_bytes(data=p.read_bytes(), mime_type="application/pdf")]
    return p, [f"Document '{p.name}':\n{_text(p)[:300_000]}"]


@tool("make_flashcards", "Create a flashcard deck from a document (PDF, notes, slides) or a topic, saved for quizzing "
                         "and exported as CSV (Anki-compatible) to Documents\\JARVIS Study.",
      {"source": {"type": "string", "description": "Document name/path, or a topic if no document"},
       "count": {"type": "integer", "description": "Number of cards (default 20)"},
       "deck_name": {"type": "string"}}, ["source"],
      confirm=lambda source, count=20, deck_name=None: f"I'll make {count} flashcards from {source}.")
def make_flashcards(source: str, count: int = 20, deck_name: str | None = None):
    prompt = (f"Create {count} high-quality flashcards covering the most important, testable facts and concepts. "
              'Questions specific, answers short. JSON: {"cards": [{"q": "...", "a": "..."}]}')
    try:
        p, contents = _doc_contents(source)
        name = deck_name or p.stem
    except FileNotFoundError:
        p, contents, name = None, [f"Topic: {source}"], deck_name or source
    data = _gemini_json(contents + [prompt], "flashcards")
    today = dt.date.today().isoformat()
    cards = [{"id": i + 1, "q": c["q"], "a": c["a"], "box": 0, "due": today} for i, c in enumerate(data["cards"])]
    STUDY_DIR.mkdir(parents=True, exist_ok=True)
    _deck_path(name).write_text(json.dumps({"name": name, "source": str(p or source), "cards": cards}, indent=2,
                                           ensure_ascii=False), encoding="utf-8")
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    import csv
    safe = re.sub(r"[^\w\- ]", "", name)[:60] or "deck"
    csv_path = EXPORT_DIR / f"{safe}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([(c["q"], c["a"]) for c in cards])
    return f"Deck '{name}' created with {len(cards)} cards (also exported to {csv_path}). Offer to quiz the user."


@tool("quiz_me", "Get the next flashcard that's due from a deck (spaced repetition). Ask the question, wait for the "
                 "user's answer, judge it, then call grade_card.",
      {"deck": {"type": "string"}}, ["deck"])
def quiz_me(deck: str):
    p = _find_deck(deck)
    if not p:
        decks = [json.loads(d.read_text(encoding="utf-8"))["name"] for d in STUDY_DIR.glob("deck_*.json")]
        return f"No deck called {deck}. Decks: {', '.join(decks) or 'none'}."
    d = json.loads(p.read_text(encoding="utf-8"))
    today = dt.date.today().isoformat()
    due = sorted([c for c in d["cards"] if c["due"] <= today], key=lambda c: (c["box"], c["id"]))
    if not due:
        nxt = min(c["due"] for c in d["cards"])
        return f"All caught up on '{d['name']}'! Next cards are due {nxt}."
    c = due[0]
    return (f"Deck '{d['name']}', card {c['id']} ({len(due)} due today).\nQUESTION: {c['q']}\n"
            f"ANSWER (don't reveal until the user tries): {c['a']}")


@tool("grade_card", "Record whether the user got a flashcard right (moves it to a longer or shorter review interval).",
      {"deck": {"type": "string"}, "card_id": {"type": "integer"}, "correct": {"type": "boolean"}},
      ["deck", "card_id", "correct"])
def grade_card(deck: str, card_id: int, correct: bool):
    p = _find_deck(deck)
    if not p:
        return "No such deck."
    d = json.loads(p.read_text(encoding="utf-8"))
    c = next((x for x in d["cards"] if x["id"] == card_id), None)
    if not c:
        return "No such card."
    c["box"] = min(len(INTERVALS) - 1, c["box"] + 1) if correct else 0
    c["due"] = (dt.date.today() + dt.timedelta(days=INTERVALS[c["box"]] or (0 if not correct else 1))).isoformat()
    p.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
    left = sum(1 for x in d["cards"] if x["due"] <= dt.date.today().isoformat())
    return f"Recorded. {left} cards still due today."


@tool("practice_questions", "Generate exam-style practice questions (with answers) from a document or topic.",
      {"source": {"type": "string"}, "count": {"type": "integer"},
       "style": {"type": "string", "enum": ["multiple choice", "short answer", "long answer", "mixed"]}}, ["source"])
def practice_questions(source: str, count: int = 5, style: str = "mixed"):
    try:
        _, contents = _doc_contents(source)
    except FileNotFoundError:
        contents = [f"Topic: {source}"]
    data = _gemini_json(contents + [f"Write {count} {style} exam practice questions testing understanding. "
                                    'JSON: {"questions": [{"q": "...", "options": ["..."], "a": "...", "why": "..."}]}'],
                        "practice questions")
    return "Practice questions (ask one at a time; reveal answers after the user tries):\n" + "\n".join(
        f"Q{i + 1}: {q['q']}" + (f" Options: {' / '.join(q['options'])}" if q.get("options") else "")
        + f"\n  Answer: {q['a']} - {q.get('why', '')}" for i, q in enumerate(data["questions"]))


@tool("list_decks", "List flashcard decks with how many cards are due.")
def list_decks():
    today = dt.date.today().isoformat()
    out = []
    for p in STUDY_DIR.glob("deck_*.json"):
        d = json.loads(p.read_text(encoding="utf-8"))
        out.append(f"{d['name']}: {len(d['cards'])} cards, {sum(c['due'] <= today for c in d['cards'])} due")
    return "\n".join(out) or "No decks yet."
