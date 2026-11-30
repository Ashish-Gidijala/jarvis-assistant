"""Internet skills: web search, reading pages, weather, news, stocks, crypto, research, music."""
import base64
import datetime as dt
import json
import re
import urllib.parse
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import feedparser
import httpx
import trafilatura
from lxml import html as lxml_html

import config
from core.events import progress
from core.tools import tool

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
      "Accept-Language": "en-US,en;q=0.9"}
REPORTS = Path.home() / "Documents" / "JARVIS Research"


def _get(url: str, **kw) -> httpx.Response:
    return httpx.get(url, headers=UA, timeout=12, follow_redirects=True, **kw)


# ---------------------------------------------------------------- location
@lru_cache(maxsize=1)
def my_location() -> dict:
    """City/country/coordinates: config.HOME_LOCATION if set, else detected from the internet connection."""
    if config.HOME_LOCATION:
        g = _geocode(config.HOME_LOCATION)
        if g:
            return g
    try:
        j = _get("https://ipinfo.io/json").json()
        lat, lon = (float(x) for x in j["loc"].split(","))
        return {"name": j.get("city", ""), "country": j.get("country", "US"), "lat": lat, "lon": lon}
    except Exception:
        return {"name": "", "country": "US", "lat": 0.0, "lon": 0.0}


def _geocode(place: str) -> dict | None:
    r = _get("https://geocoding-api.open-meteo.com/v1/search",
             params={"name": place.split(",")[0].strip(), "count": 5, "language": "en"}).json()
    res = r.get("results") or []
    if not res:
        return None
    hint = place.split(",")[1].strip().lower() if "," in place else ""
    best = next((x for x in res if hint and hint in (x.get("country", "") + x.get("admin1", "")).lower()), res[0])
    return {"name": best["name"], "country": best.get("country_code", ""), "lat": best["latitude"], "lon": best["longitude"]}


# ---------------------------------------------------------------- search
def _bing_url(href: str) -> str:
    """Bing wraps results in a redirect; the real URL is base64 in the `u` parameter."""
    if "bing.com/ck/" not in href:
        return href
    u = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("u", [""])[0]
    if u.startswith("a1"):
        u = u[2:]
        try:
            return base64.urlsafe_b64decode(u + "=" * (-len(u) % 4)).decode()
        except Exception:
            pass
    return href


def _tavily(query: str, n: int, depth: str = "basic", raw: bool = False) -> list[dict]:
    r = httpx.post("https://api.tavily.com/search", timeout=25,
                   headers={"Authorization": f"Bearer {config.TAVILY_API_KEY}"},
                   json={"query": query, "max_results": n, "search_depth": depth,
                         "include_raw_content": "text" if raw else False})
    r.raise_for_status()
    return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": (x.get("content") or "")[:500],
             "raw": x.get("raw_content") or ""} for x in r.json().get("results", [])]


def search(query: str, n: int = 6, raw: bool = False) -> list[dict]:
    """Tavily if a key is set (reliable), otherwise Bing (often degraded for automated requests)."""
    if config.TAVILY_API_KEY:
        try:
            return _tavily(query, n, raw=raw)
        except Exception as e:
            print(f"  [tavily failed: {type(e).__name__}: {str(e)[:100]} - falling back to Bing]")
    return _bing(query, n)


def _bing(query: str, n: int = 6) -> list[dict]:
    cc = my_location().get("country", "US")
    r = _get("https://www.bing.com/search", params={"q": query, "setlang": "en", "cc": cc, "count": 15})
    doc = lxml_html.fromstring(r.text)
    out = []
    for li in doc.cssselect("li.b_algo"):
        a = li.cssselect("h2 a")
        if not a:
            continue
        snippet = " ".join(p.text_content() for p in li.cssselect(".b_caption p, p.b_lineclamp2, p.b_lineclamp3, p.b_lineclamp4"))
        out.append({"title": a[0].text_content().strip(), "url": _bing_url(a[0].get("href", "")),
                    "snippet": re.sub(r"\s+", " ", snippet).strip()[:300]})
        if len(out) >= n:
            break
    return out


@tool("web_search",
      "Search the internet for current information, facts, people, events, sports scores, prices, "
      "how-tos - anything you don't know or that may have changed. Returns titles, links and snippets.",
      {"query": {"type": "string"}}, ["query"])
def web_search(query: str):
    results = search(query)
    if not results:
        return "No results found."
    return "\n".join(f"{i + 1}. {r['title']}\n   {r['url']}\n   {r['snippet']}" for i, r in enumerate(results))


def _page_text(url: str, limit: int = 8000) -> str:
    text = ""
    try:
        r = _get(url)
        text = trafilatura.extract(r.text, include_comments=False, include_tables=True, url=url) or ""
    except Exception:
        pass
    if len(text) < 300 and config.TAVILY_API_KEY:      # site blocked us - let Tavily fetch it
        try:
            r = httpx.post("https://api.tavily.com/extract", timeout=30,
                           headers={"Authorization": f"Bearer {config.TAVILY_API_KEY}"}, json={"urls": [url]})
            res = r.json().get("results") or []
            text = (res[0].get("raw_content") or "") if res else text
        except Exception:
            pass
    return text[:limit]


@tool("read_webpage", "Read the main text of a web page (use after web_search to get details).",
      {"url": {"type": "string"}}, ["url"])
def read_webpage(url: str):
    text = _page_text(url, 3800)
    return text or "Couldn't read that page (it may block automated access)."


# ---------------------------------------------------------------- weather
WMO = {0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
       71: "light snow", 73: "snow", 75: "heavy snow", 80: "light showers", 81: "showers", 82: "violent showers",
       95: "thunderstorm", 96: "thunderstorm with hail", 99: "severe thunderstorm with hail"}


@tool("get_weather", "Current weather and daily forecast. Defaults to the user's own city.",
      {"location": {"type": "string", "description": "City name; omit for the user's location"},
       "days": {"type": "integer", "description": "Days of forecast starting today: 1 = today only, "
                                                  "2 = includes tomorrow, 7 = the week"}})
def get_weather(location: str | None = None, days: int = 1):
    loc = _geocode(location) if location else my_location()
    if not loc:
        return f"Couldn't find a place called {location}."
    j = _get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": loc["lat"], "longitude": loc["lon"], "timezone": "auto", "forecast_days": max(1, min(7, days)),
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
    }).json()
    if "current" not in j:
        return f"Weather service error: {j.get('reason', 'no data')}"
    c, d = j["current"], j["daily"]
    lines = [f"{loc['name']} now: {c['temperature_2m']:.0f}°C (feels {c['apparent_temperature']:.0f}°C), "
             f"{WMO.get(c['weather_code'], 'unknown')}, humidity {c['relative_humidity_2m']}%, wind {c['wind_speed_10m']:.0f} km/h."]
    for i, day in enumerate(d["time"]):
        name = "Today" if i == 0 else dt.date.fromisoformat(day).strftime("%A")
        lines.append(f"{name}: {WMO.get(d['weather_code'][i], '?')}, {d['temperature_2m_min'][i]:.0f}-"
                     f"{d['temperature_2m_max'][i]:.0f}°C, rain chance {d['precipitation_probability_max'][i]}%"
                     + (f", sunrise {d['sunrise'][i][-5:]}, sunset {d['sunset'][i][-5:]}" if i == 0 else ""))
    return "\n".join(lines)


# ---------------------------------------------------------------- news
@tool("get_news", "Latest news headlines - top stories, or about a topic (e.g. 'technology', 'cricket', 'Tesla').",
      {"topic": {"type": "string", "description": "Optional topic; omit for top headlines"},
       "count": {"type": "integer", "description": "Number of headlines (default 6)"}})
def get_news(topic: str | None = None, count: int = 6):
    cc = my_location().get("country", "US") or "US"
    region = f"hl=en-{cc}&gl={cc}&ceid={cc}:en"
    url = (f"https://news.google.com/rss/search?q={urllib.parse.quote(topic)}+when:2d&{region}" if topic
           else f"https://news.google.com/rss?{region}")
    feed = feedparser.parse(_get(url).text)
    items = feed.entries[: max(1, min(15, count))]
    if not items:
        return "No news found."
    out = []
    for e in items:
        title, _, source = e.title.rpartition(" - ")
        out.append(f"- {title or e.title} ({source}, {e.get('published', '')[:16]})")
    return "\n".join(out)


# ---------------------------------------------------------------- markets
def resolve_symbol(company: str) -> tuple[str, str] | None:
    """Company/index name -> (ticker symbol, display name), preferring Indian listings for Indian users."""
    s = _get("https://query2.finance.yahoo.com/v1/finance/search", params={"q": company, "quotesCount": 5}).json()
    quotes = [q for q in s.get("quotes", []) if q.get("symbol")]
    if not quotes:
        return None
    q = quotes[0]
    if q.get("quoteType") != "INDEX" and my_location().get("country") == "IN":
        # prefer the Indian listing of the same company (e.g. TCS -> TCS.NS), never swap an index for an ETF
        base = q["symbol"].split(".")[0]
        q = next((x for x in quotes if x["symbol"] in (f"{base}.NS", f"{base}.BO")), q)
    return q["symbol"], q.get("longname") or q.get("shortname") or q["symbol"]


def quote(symbol: str) -> dict:
    """Live price for a ticker: {'price', 'prev', 'change_pct', 'currency'}."""
    j = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}", params={"range": "1d", "interval": "1d"}).json()
    m = j["chart"]["result"][0]["meta"]
    price, prev = m.get("regularMarketPrice"), m.get("chartPreviousClose") or m.get("previousClose")
    return {"price": price, "prev": prev, "currency": m.get("currency", ""),
            "change_pct": (price - prev) / prev * 100 if price and prev else 0.0}


@tool("get_stock_price", "Current stock / index price, e.g. 'Apple', 'TCS', 'RELIANCE.NS', 'Nifty 50', 'S&P 500'.",
      {"company": {"type": "string"}}, ["company"])
def get_stock_price(company: str):
    found = resolve_symbol(company)
    if not found:
        return f"Couldn't find a stock for '{company}'."
    sym, name = found
    q = quote(sym)
    return f"{name} ({sym}): {q['price']:,.2f} {q['currency']}, {q['change_pct']:+.2f}% today."


@tool("get_crypto_price", "Current cryptocurrency price, e.g. bitcoin, ethereum, solana.",
      {"coin": {"type": "string"}, "currency": {"type": "string", "description": "e.g. usd, inr (default by location)"}},
      ["coin"])
def get_crypto_price(coin: str, currency: str | None = None):
    cur = (currency or ("inr" if my_location().get("country") == "IN" else "usd")).lower()
    found = _get("https://api.coingecko.com/api/v3/search", params={"query": coin}).json().get("coins", [])
    if not found:
        return f"Couldn't find a coin called {coin}."
    cid, name = found[0]["id"], found[0]["name"]
    p = _get("https://api.coingecko.com/api/v3/simple/price",
             params={"ids": cid, "vs_currencies": cur, "include_24hr_change": "true"}).json().get(cid, {})
    if cur not in p:
        return "Price unavailable right now."
    return f"{name}: {p[cur]:,.2f} {cur.upper()} ({p.get(cur + '_24h_change', 0):+.2f}% in 24h)."


# ---------------------------------------------------------------- deep research
def _gemini(prompt: str) -> str:
    from google import genai
    client = genai.Client(api_key=config.GEMINI_API_KEY)
    last = None
    for model in config.GEMINI_RESEARCH_MODELS:
        try:
            return (client.models.generate_content(model=model, contents=prompt).text or "").strip()
        except Exception as e:
            last = e
    raise RuntimeError(f"Gemini unavailable: {last}")


@tool("deep_research",
      "Thoroughly research a topic: searches several angles, reads many sources, and writes a detailed "
      "report saved to Documents\\JARVIS Research. Use when the user asks to research/investigate/compare "
      "something in depth. Takes 20-60 seconds.",
      {"topic": {"type": "string"}}, ["topic"])
def deep_research(topic: str):
    progress("Researching now, sir. This will take a moment.")
    try:
        plan = _gemini(f"Give 4 different web search queries (one per line, no numbering) to research: {topic}")
        queries = [q.strip(" -•\"") for q in plan.splitlines() if q.strip()][:4]
    except Exception:
        queries = []
    queries = [topic] + queries

    seen, sources = set(), []
    for q in queries:
        try:
            for r in search(q, 5, raw=True):
                host = urllib.parse.urlparse(r["url"]).netloc
                if r["url"] not in seen and host and "youtube.com" not in host:
                    seen.add(r["url"])
                    sources.append(r)
        except Exception:
            continue
    if not sources:
        return "Research failed: couldn't get any search results."
    sources = sources[:10]
    progress(f"Reading {len(sources)} sources.")
    with ThreadPoolExecutor(6) as ex:   # Tavily already returns page text; only fetch what's missing
        texts = list(ex.map(lambda s: s["raw"][:6000] if len(s.get("raw", "")) > 300 else _page_text(s["url"], 6000),
                            sources))
    material = "\n\n".join(f"[{i + 1}] {s['title']} ({s['url']})\n{t or s['snippet']}"
                           for i, (s, t) in enumerate(zip(sources, texts)))

    progress("Writing up the report.")
    report = _gemini(
        f"Today is {dt.date.today():%d %B %Y}. Using ONLY the sources below, write a well-organised research report "
        f"in Markdown on: {topic}\n\nStart with '## Summary' (3-4 plain sentences suitable to be read aloud), then "
        f"detailed sections with headings, then '## Key takeaways' bullets. Cite sources inline like [1], [3]. "
        f"Note disagreements between sources and anything uncertain. End with '## Sources' listing [n] title - url.\n\n"
        f"SOURCES:\n{material}")

    REPORTS.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w\- ]", "", topic)[:60].strip() or "research"
    path = REPORTS / f"{dt.datetime.now():%Y-%m-%d %H%M} {safe}.md"
    path.write_text(f"# {topic}\n\n*Researched {dt.datetime.now():%d %B %Y, %I:%M %p}*\n\n{report}", encoding="utf-8")
    summary = report.split("## Summary", 1)[-1].split("\n##", 1)[0].strip()
    return f"Report saved to {path}\nSummary: {summary[:1500]}"


# ---------------------------------------------------------------- music
@tool("play_music",
      "Play a song, artist, album or playlist. YouTube starts playing it immediately in the browser; "
      "Spotify opens the search in the Spotify app.",
      {"query": {"type": "string", "description": "e.g. 'Back in Black AC/DC', 'lofi beats'"},
       "platform": {"type": "string", "enum": ["youtube", "spotify"], "description": "Default youtube"}},
      ["query"],
      confirm=lambda query, platform="youtube": f"I'll play {query} on {'Spotify' if platform == 'spotify' else 'YouTube'}.")
def play_music(query: str, platform: str = "youtube"):
    if platform == "spotify":
        import os
        os.startfile(f"spotify:search:{urllib.parse.quote(query)}")
        return "Opened Spotify search (press play on the top result; Spotify doesn't allow free auto-play)."
    r = _get("https://www.youtube.com/results", params={"search_query": query})
    ids = re.findall(r'"videoId":"([\w-]{11})"', r.text)
    if not ids:
        webbrowser.open("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query))
        return "Opened YouTube search results."
    webbrowser.open(f"https://www.youtube.com/watch?v={ids[0]}")
    return f"Playing on YouTube: https://www.youtube.com/watch?v={ids[0]}"
