"""Turn written text into something that sounds natural when spoken (units, symbols, money, abbreviations)."""
import re

UNITS = [
    (r"(\d)\s?°\s?C\b", r"\1 degrees"), (r"(\d)\s?°\s?F\b", r"\1 degrees Fahrenheit"), (r"(\d)\s?°", r"\1 degrees"),
    (r"(\d)\s?km/h\b", r"\1 kilometres per hour"), (r"(\d)\s?mph\b", r"\1 miles per hour"),
    (r"(\d)\s?km\b", r"\1 kilometres"), (r"(\d)\s?kg\b", r"\1 kilos"), (r"(\d)\s?GB\b", r"\1 gigabytes"),
    (r"(\d)\s?MB\b", r"\1 megabytes"), (r"(\d)\s?TB\b", r"\1 terabytes"), (r"(\d)\s?GHz\b", r"\1 gigahertz"),
    (r"(\d)\s?ms\b", r"\1 milliseconds"), (r"(\d)\s?mm\b", r"\1 millimetres"), (r"(\d)\s?cm\b", r"\1 centimetres"),
    (r"(\d)\s?t/s\b", r"\1 tokens per second"), (r"(\d)\s?%", r"\1 percent"),
]
ABBREV = {r"\be\.g\.": "for example", r"\bi\.e\.": "that is", r"\betc\.": "et cetera", r"\bvs\.?": "versus",
          r"\bapprox\.": "approximately", r"\bMr\.": "Mister", r"\bDr\.": "Doctor", r"\bSt\.": "Saint",
          r"\bAI\b": "A.I.", r"\bCPU\b": "C.P.U.", r"\bGPU\b": "G.P.U.", r"\bRAM\b": "ram", r"\bPDF\b": "P.D.F.",
          r"\bJARVIS\b": "Jarvis", r"\bJ\.A\.R\.V\.I\.S\.": "Jarvis", r"\bF\.R\.I\.D\.A\.Y\.": "Friday",
          r"\bFRIDAY\b": "Friday", r"\bUSD\b": "dollars", r"\bINR\b": "rupees"}


def _money(m: re.Match) -> str:
    sym, num = m.group(1), m.group(2).replace(",", "")
    unit = {"₹": "rupees", "Rs.": "rupees", "Rs": "rupees", "$": "dollars", "€": "euros", "£": "pounds"}[sym]
    if "." in num:
        whole, frac = num.split(".", 1)
        frac = frac[:2].ljust(2, "0")
        sub = {"rupees": "paise", "dollars": "cents", "euros": "cents", "pounds": "pence"}[unit]
        return f"{int(whole):,} {unit}" + ("" if frac == "00" else f" and {int(frac)} {sub}")
    return f"{int(num):,} {unit}"


def normalise(text: str) -> str:
    t = text
    t = re.sub(r"(₹|Rs\.?|\$|€|£)\s?(\d[\d,]*(?:\.\d+)?)", _money, t)
    for pat, rep in UNITS:
        t = re.sub(pat, rep, t)
    for pat, rep in ABBREV.items():
        t = re.sub(pat, rep, t)
    t = re.sub(r"(\d)\s?[-–]\s?(\d)", r"\1 to \2", t)          # 19-27 -> 19 to 27
    t = re.sub(r"(\d{1,2}):(\d{2})\s?(AM|PM|am|pm)", lambda m: f"{int(m.group(1))}:{m.group(2)} {m.group(3).upper()}"
               .replace(":00 ", " "), t)
    t = t.replace("&", " and ").replace("—", ", ").replace("–", ", ").replace("…", "...")
    t = re.sub(r"\s*/\s*", " or ", t) if re.search(r"[A-Za-z]/[A-Za-z]", t) else t
    t = re.sub(r"\(([^)]{1,60})\)", r", \1,", t)                # parentheses -> spoken asides
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s+([,.!?;:])", r"\1", t)                      # tidy punctuation left by the replacements
    t = re.sub(r",\s*([.!?;:])", r"\1", t)
    t = re.sub(r"([.!?])\.+", r"\1", t)
    t = re.sub(r",\s*,", ",", t)
    return t.strip()


# Chunk size limits (characters) for chunk 1, 2, 3... Speech is generated ~2-3x faster than real time, and each
# chunk must be ready before the audio queued ahead of it runs out - so start small and grow.
CHUNK_LIMITS = [90, 70, 150, 220]


def _split(s: str, limit: int) -> tuple[str, str]:
    """Cut s to at most `limit` chars at the best boundary (sentence end > comma/semicolon > space)."""
    if len(s) <= limit:
        return s, ""
    window = s[:limit + 1]
    for pattern in (r"[.!?]\s", r"[,;:]\s", r"\s"):
        cuts = [m.end() for m in re.finditer(pattern, window)]
        good = [c for c in cuts if c >= limit * 0.4]
        if good:
            return s[:good[-1]].strip(), s[good[-1]:].strip()
    return s[:limit].strip(), s[limit:].strip()


def chunks(text: str) -> list[str]:
    """Split a reply into chunks that grow in size, so speech starts fast and never stalls between chunks."""
    rest, out = re.sub(r"\s+", " ", text).strip(), []
    while rest:
        limit = CHUNK_LIMITS[min(len(out), len(CHUNK_LIMITS) - 1)]
        piece, rest = _split(rest, limit)
        if piece:
            out.append(piece)
    return out
