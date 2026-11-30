"""3D knowledge graph: everything JARVIS knows about the user's world as an interactive network in the hologram -
people, organisations, projects, job applications, goals, remembered facts, notes and journal themes, linked by who
is involved and what mentions what. Pinch/click a node to see its card and connections."""
import json
import re

import config
from core.tools import tool


def build() -> dict:
    nodes, links, idx = [], [], {}

    def node(key, label, kind, info="", size=1.0):
        key = key.lower()
        if key not in idx:
            idx[key] = len(nodes)
            nodes.append({"id": len(nodes), "label": label[:60], "type": kind, "info": info[:600], "size": size})
        elif info and len(info) > len(nodes[idx[key]]["info"]):
            nodes[idx[key]]["info"] = info[:600]
        return idx[key]

    def link(a, b, label=""):
        if a != b and not any((l["s"], l["t"]) in ((a, b), (b, a)) for l in links):
            links.append({"s": a, "t": b, "label": label[:40]})

    me = node("me", f"Mr. {config.USER_NAME}", "me", "You.", 2.6)
    names: dict[str, int] = {}                       # mention word -> node, for linking texts

    from skills import people as ppl
    d = ppl._load()
    for p in d["people"].values():
        n = node("p:" + p["name"], p["name"], "person", ppl._card(p), 1.3)
        link(me, n, p.get("relation", ""))
        first = p["name"].split()[0].lower()
        if len(first) >= 3:
            names[first] = n
        names[p["name"].lower()] = n
        if p.get("org"):
            o = node("o:" + p["org"], p["org"], "org", "Organisation", 1.2)
            link(n, o, "works at")
            names[p["org"].lower()] = o
    for pr in d["projects"].values():
        n = node("pr:" + pr["name"], pr["name"], "project", ppl._project_card(pr), 1.4)
        link(me, n, pr.get("status", ""))
        names[pr["name"].lower()] = n
        for who in pr.get("people", []):
            k = "p:" + who
            m = idx.get(k.lower()) or next((idx[x] for x in idx if x.startswith("p:" + who.split()[0].lower())), None)
            link(n, m if m is not None else node(k, who, "person", "", 1.1), "involved")

    try:
        from skills import career
        for j in career._load(career.JOBS, []):
            comp = j.get("company") or "?"
            n = node(f"j:{comp}:{j.get('role', '')}", f"{comp} - {j.get('role', '')}"[:60], "job",
                     f"Job application: {j.get('role', '')} at {comp}, status {j.get('status', '?')}"
                     + (f", deadline {j['deadline']}" if j.get("deadline") else ""), 1.3)
            o = node("o:" + comp, comp, "org", "Organisation", 1.2)
            link(n, o, j.get("status", ""))
            link(me, n, "applied")
            names[comp.lower()] = o
    except Exception:
        pass

    try:
        from skills import goals_agent
        for g in goals_agent._load()["goals"].values():
            n = node("g:" + g["id"], g.get("title", g["goal"]), "goal",
                     f"Goal: {g['goal']} - {g.get('progress', 0)}% ({g['status']})"
                     + (f", deadline {g['deadline']}" if g.get("deadline") else ""), 1.6)
            link(me, n, f"{g.get('progress', 0)}%")
    except Exception:
        pass

    from skills import memory
    hub_facts = None
    for f in memory._load()[-40:]:
        text = f["fact"]
        n = node("f:" + text[:80], text[:42] + ("…" if len(text) > 42 else ""), "fact", text, 0.8)
        hits = [v for k, v in names.items() if re.search(rf"\b{re.escape(k)}\b", text.lower())]
        for h in hits:
            link(n, h, "")
        if not hits:
            hub_facts = hub_facts if hub_facts is not None else node("hub:facts", "Things I remember", "hub", "", 1.2)
            link(hub_facts, n)
    if hub_facts is not None:
        link(me, hub_facts)

    from skills import productivity
    hub_notes = None
    for nt in productivity._load("notes")[-25:]:
        text = nt.get("text", "")
        hits = [v for k, v in names.items() if re.search(rf"\b{re.escape(k)}\b", text.lower())]
        n = node("n:" + text[:80], "Note: " + text[:36] + ("…" if len(text) > 36 else ""), "note",
                 f"{nt.get('created', '')[:10]}: {text}", 0.7)
        for h in hits:
            link(n, h)
        if not hits:
            hub_notes = hub_notes if hub_notes is not None else node("hub:notes", "Notes", "hub", "", 1.2)
            link(hub_notes, n)
    if hub_notes is not None:
        link(me, hub_notes)

    try:
        from collections import Counter
        from skills import journal
        tags = Counter(t for e in journal.entries(60) for t in e.get("tags", []))
        for t, c in tags.most_common(8):
            if c >= 2:
                n = node("t:" + t, t.title(), "topic", f"Comes up in {c} journal check-ins", 0.9 + c * 0.05)
                link(me, n, f"{c}x")
    except Exception:
        pass
    return {"nodes": nodes, "links": [{"source": l["s"], "target": l["t"], "label": l["label"]} for l in links]}


def _feeder():
    from skills import hologram
    g = build()
    hologram._send(f"window.graph && graph.load({json.dumps(g, ensure_ascii=False)})")


@tool("show_knowledge_graph",
      "Open the 3D knowledge graph in the hologram: all the people, organisations, projects, job applications, goals, "
      "remembered facts and notes JARVIS knows about, connected. Control with hands (pinch a node to inspect it, "
      "two hands to zoom) or the mouse. Use for 'show me my world', 'show the knowledge graph', 'map my network'.",
      {"focus": {"type": "string", "description": "Optional person/project to highlight"}},
      confirm=lambda focus=None: "I'll open the knowledge graph. The camera will track your hands until you close it")
def show_knowledge_graph(focus: str | None = None):
    from core import ui
    from skills import hologram
    if ui.window is None:
        return "The knowledge graph needs the dashboard (start JARVIS normally)."
    g = build()
    if len(g["nodes"]) < 3:
        return "There's not much in my knowledge graph yet - it fills up as we talk and as I read your email."

    def feed():
        import time
        _feeder()
        if focus:
            time.sleep(0.8)
            hologram._send(f"window.graph && graph.focus({json.dumps(focus)})")
    hologram.open_page("graph.html", "J.A.R.V.I.S. Knowledge Graph", feed)
    kinds = {}
    for n in g["nodes"]:
        kinds[n["type"]] = kinds.get(n["type"], 0) + 1
    return (f"Knowledge graph open: {len(g['nodes'])} nodes and {len(g['links'])} connections ("
            + ", ".join(f"{v} {k}{'s' if v != 1 else ''}" for k, v in kinds.items() if k not in ('me', 'hub')) +
            "). Pinch or click a node to inspect it; fist or Escape to close.")


@tool("knowledge_graph_stats", "Summarise what's in JARVIS's knowledge graph (counts and the most connected people/projects).")
def knowledge_graph_stats():
    g = build()
    deg = {}
    for l in g["links"]:
        for k in (l["source"], l["target"]):
            deg[k] = deg.get(k, 0) + 1
    top = sorted((n for n in g["nodes"] if n["type"] in ("person", "project", "org", "job", "goal")),
                 key=lambda n: -deg.get(n["id"], 0))[:6]
    return (f"{len(g['nodes'])} nodes, {len(g['links'])} links. Most connected: "
            + ", ".join(f"{n['label']} ({n['type']}, {deg.get(n['id'], 0)})" for n in top))
