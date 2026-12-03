"""What the assistant remembers: facts and standing rules ("remember", "from now on"), recall over memory and past
conversations, optional embeddings. Never stores secrets."""
import datetime as dt, json, math, re, urllib.request
from bridle import config, store
from bridle.agent import Tool
from bridle.assistant import route

# a secret-looking value must never land in a database that is pasted into every prompt
# "password hunter2" and "garage code: 4821" too, not only "password is ..."; an SSN or a card number in any wording
SECRET = re.compile(r"(?i)\b(?:pass(?:word|code|wd|phrase)|pin|pwd|api[ _-]?key|secret|token|ssn|social security(?: number)?|(?:door|gate|garage|alarm|lock|safe|wifi|security|access) code)\b"
                    r".{0,25}?(?:\bis\b|=|:|\s\S*\d|\s+\S+\s*$)|\b\d{3}-\d{2}-\d{4}\b|\b(?:\d[ -]?){13,19}\b"
                    r"|\b(?:sk|pk|ghp|gho|xox[bpa]|AKIA)[-_A-Za-z0-9]{12,}"
                    r"|\b(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{24,}\b")
REFUSE = "I won't store that: it looks like a password, key or PIN. Keep those in a password manager."
BUDGET = 800   # prompt_block characters

def _vecs():
    con = store.db()
    con.execute("CREATE TABLE IF NOT EXISTS memory_vec (id INTEGER PRIMARY KEY, vec TEXT)")
    return con

def _embed(rt, text):
    """Vector from an OpenAI-compatible /embeddings server, or None when [embeddings] is unset or unreachable."""
    e = rt.cfg.get("embeddings") or {}
    if not e.get("base_url") or not e.get("model"): return None
    req = urllib.request.Request(e["base_url"].rstrip("/") + "/embeddings", json.dumps({"model": e["model"], "input": text}).encode(),
                                 {"Content-Type": "application/json", "Authorization": "Bearer " + (config.secret(e.get("key", "")) or "none")})
    try:
        with urllib.request.urlopen(req, timeout=30) as r: return json.load(r)["data"][0]["embedding"]
    except (OSError, KeyError, IndexError, ValueError): return None

def add(rt, kind, text):
    text = text.strip().rstrip(".")
    if SECRET.search(text): return REFUSE
    con = _vecs()
    if con.execute("SELECT 1 FROM memory WHERE text=? COLLATE NOCASE", (text,)).fetchone(): return f"Already remembered: {text}"
    cur = con.execute("INSERT INTO memory (at, kind, text) VALUES (?,?,?)", (dt.datetime.now().timestamp(), kind, text))
    if (v := _embed(rt, text)): con.execute("INSERT INTO memory_vec VALUES (?,?)", (cur.lastrowid, json.dumps(v)))
    return f"Got it, I'll remember {'the rule' if kind == 'rule' else 'that'}: {text}"

def _fts(q, op="AND"):
    ws = re.findall(r"[a-z0-9']+", q.lower())
    return f" {op} ".join('"' + w.replace("'", "") + '"' for w in ws if w)

def find(rt, q, limit=8, op="OR"):
    """Memory rows matching q: 0.7 vector + 0.3 BM25 when embeddings are on, BM25 alone otherwise."""
    con, match = _vecs(), _fts(q, op)
    rows = {r["id"]: dict(r) for r in con.execute(
        "SELECT m.id, m.at, m.kind, m.text, -bm25(memory_fts) AS s FROM memory_fts JOIN memory m ON m.id = memory_fts.rowid "
        "WHERE memory_fts MATCH ? ORDER BY s DESC LIMIT 50", (match,))} if match else {}
    top = max((r["s"] for r in rows.values()), default=1) or 1
    for r in rows.values(): r["s"] = 0.3 * r["s"] / top
    if (qv := _embed(rt, q)):
        for r in con.execute("SELECT m.id, m.at, m.kind, m.text, v.vec FROM memory_vec v JOIN memory m ON m.id = v.id"):
            v = json.loads(r["vec"])
            cos = sum(a * b for a, b in zip(qv, v)) / ((math.sqrt(sum(a * a for a in qv)) * math.sqrt(sum(b * b for b in v))) or 1)
            d = rows.setdefault(r["id"], {"id": r["id"], "at": r["at"], "kind": r["kind"], "text": r["text"], "s": 0.0})
            d["s"] += 0.7 * max(cos, 0)
    return sorted(rows.values(), key=lambda r: -r["s"])[:limit]

def past_turns(q, limit=4):
    # ponytail: LIKE scan over the last 2000 traces; add an FTS table for traces if the history outgrows that
    ws = [w for w in re.findall(r"[a-z0-9']+", q.lower()) if len(w) > 2][:6]
    if not ws: return []
    hits = []
    for t in store.traces(2000):
        blob = f"{t['ask']} {t['reply']}".lower()
        if (n := sum(w in blob for w in ws)): hits.append((n, t))
    return [t for _, t in sorted(hits, key=lambda h: -h[0])[:limit]]

def day(ts): return dt.datetime.fromtimestamp(ts).strftime("%b %d %Y")

def recall(rt, query):
    out = [f"[{day(r['at'])}] ({r['kind']}) {r['text']}" for r in find(rt, query, 8)]
    out += [f"[{day(t['at'])}] you: {t['ask'][:120]} | me: {(t['reply'] or '')[:160]}" for t in past_turns(query)]
    return "\n".join(out[:8]) or "nothing found"

def prompt_block(rt):
    rules = [r["text"] for r in store.db().execute("SELECT text FROM memory WHERE kind='rule' ORDER BY id")]
    facts = [r["text"] for r in store.db().execute("SELECT text FROM memory WHERE kind='fact' ORDER BY id DESC LIMIT 10")]
    out, used = [], 0
    for head, items in (("Standing instructions from the user:", rules), ("Things to remember about the user:", facts)):
        for i, t in enumerate(items):
            line = ("" if i else head + "\n") + f"- {t}"
            if used + len(line) + 1 > BUDGET: break
            out.append(line); used += len(line) + 1
    return "\n".join(out)

def tools(rt):
    q = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}
    t = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
    return [Tool("recall", lambda query: recall(rt, query), q, "Search saved memory and past conversations, with dates.", None),
            Tool("remember", lambda text: add(rt, "fact", text), t, "Save a fact the user stated about themselves. Never secrets.", "remember")]

@route(r"^\s*from now on[,:]?\s+(?P<x>.+)|^\s*(?P<y>(?:always|never)\s+(?!mind\b)\S+\s+\S+.*)")   # "never mind" is not a rule
def standing_rule(rt, conv, m, text):
    return add(rt, "rule", m["x"] or m["y"])

@route(r"^\s*remember(?:\s+that)?\s+(?P<x>.+)")
def remember_fact(rt, conv, m, text):
    return add(rt, "fact", m["x"])

@route(r"^\s*forget\s+(?:about\s+|that\s+)?(?P<x>.+)")
def forget(rt, conv, m, text):
    if re.match(r"(?i)(it|that|this|everything)\b", m["x"].strip()): return None   # "forget it" means never mind, not a memory with "it" in it
    hits = find(rt, m["x"], 5, op="AND") or find(rt, m["x"], 5)
    if not hits: return f"I don't have anything saved about \"{m['x'].strip()}\"."
    if len(hits) > 1: return "Which one?\n" + "\n".join(f"- {h['text']}" for h in hits) + "\nSay \"forget\" with more of the words."
    _vecs().execute("DELETE FROM memory_vec WHERE id=?", (hits[0]["id"],))
    store.db().execute("DELETE FROM memory WHERE id=?", (hits[0]["id"],))
    return f"Forgot: {hits[0]['text']}"

@route(r"^\s*what do you (?:remember|know)(?:\s+about\s+(?P<x>.+?))?\s*\??\s*$")
def what_remembered(rt, conv, m, text):
    about = (m["x"] or "").strip().lower()   # "about me" = everything, not a search for the word "me"
    rows = find(rt, about, 10) if about not in ("", "me", "myself", "us", "the user") else [dict(r) for r in store.db().execute("SELECT * FROM memory ORDER BY kind DESC, id DESC LIMIT 30")]
    return "\n".join(f"- {r['text']}" + (" (rule)" if r["kind"] == "rule" else "") for r in rows) or "Nothing saved yet."

def _check_about_me():
    from types import SimpleNamespace as NS
    import tempfile
    from pathlib import Path
    from bridle import config
    old = config.HOME; config.HOME = Path(tempfile.mkdtemp())
    try:
        rt = NS(cfg={}); add(rt, "fact", "I like oat milk")
        m = re.search(r"^\s*what do you (?:remember|know)(?:\s+about\s+(?P<x>.+?))?\s*\??\s*$", "what do you remember about me", re.I)
        assert "oat milk" in what_remembered(rt, None, m, ""), what_remembered(rt, None, m, "")
    finally: config.HOME = old

def selftest():
    _check_about_me()
    import tempfile, time, types
    from pathlib import Path
    from bridle.assistant import Runtime, ROUTES
    from bridle.selftest import scripted
    config.HOME = Path(tempfile.mkdtemp())
    rt = Runtime(cfg=config.load(), modules=["bridle.memory"], chat=scripted("model"))
    h = lambda s: rt.handle("test", "me", s)
    assert "I'll remember that: my dentist is Dr. Okafor" in h("remember that my dentist is Dr. Okafor.")
    assert "the rule" in h("from now on keep answers under two lines") and "the rule" in h("never schedule meetings before 9am")
    assert "Already remembered" in h("remember my dentist is Dr. Okafor")
    for s in ("remember my wifi password is hunter2", "remember api key sk-abcdef1234567890abcdef", "remember that the code is a1b2c3d4e5f6g7h8i9j0k1l2m3",
              "remember my wifi password hunter2", "remember wifi password swordfish", "remember the garage code 4821", "remember my ssn 123-45-6789",
              "remember my card 4111 1111 1111 1111"):
        assert h(s) == REFUSE, s
    assert store.db().execute("SELECT count(*) FROM memory").fetchone()[0] == 3
    assert h("remember my cat is named Biscuit") and "Okafor" in h("what do you remember about dentist") and "Biscuit" not in h("what do you remember about dentist")
    assert "(rule)" in h("what do you remember")
    assert h("forget about the cat") == "Forgot: my cat is named Biscuit"
    assert h("forget the xyzzy").startswith("I don't have")
    h("remember my mom likes it when I call"); assert not any(h(t).startswith("Forgot") for t in ("forget it", "forget that, never mind")) and "mom likes it" in h("what do you remember")
    assert h("forget my mom likes it").startswith("Forgot")
    h("remember my sister likes tulips"); h("remember my sister lives in Denver")
    assert h("forget my sister").startswith("Which one?")
    assert h("forget sister tulips") == "Forgot: my sister likes tulips"
    block = prompt_block(rt)
    assert block.index("Standing") < block.index("Things to remember") and "under two lines" in block
    for i in range(40): add(rt, "fact", f"filler fact number {i} " + "x" * 30)
    assert len(prompt_block(rt)) <= BUDGET and prompt_block(rt).startswith("Standing"), len(prompt_block(rt))
    # recall: memory + past traces with dates, through the tool
    store.trace("test", "me", "what's the wifi at the cabin?", "agent", "The cabin network is Pinecone5.")
    out = next(t for t in rt.tools if t.name == "recall").fn("cabin wifi")
    assert "Pinecone5" in out and day(time.time()) in out, out
    assert next(t for t in rt.tools if t.name == "remember").fn("I take the 7am train") .startswith("Got it")
    assert next(t for t in rt.tools if t.name == "remember").fn("my password is swordfish") == REFUSE
    # embeddings: blended, and the vector alone surfaces a row BM25 misses
    rt.cfg["embeddings"] = {"base_url": "http://x/v1", "model": "e"}
    vecs = {"canine": [1.0, 0.0], "my dog is Rex": [1.0, 0.1]}
    global _embed
    real = _embed
    _embed = lambda rt, t: vecs.get(t, [0.0, 1.0])
    try:
        add(rt, "fact", "my dog is Rex")
        assert any("Rex" in r["text"] for r in find(rt, "canine"))
    finally: _embed = real
    assert not any("Rex" in r["text"] for r in find(rt, "canine"))   # no embeddings, no match: still works
    for fn in (standing_rule, remember_fact, forget, what_remembered): ROUTES.remove(next(r for r in ROUTES if r[1] is fn))
