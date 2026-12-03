"""The owner texts Bridle: poll Messages' chat.db for new texts in one thread, answer in the same thread.

config.toml:  [imessage] enabled = true, chat = "+15550100100"   (the handle of the thread to watch)
              [owner] handles = ["+15550100100", "me@example.com"]   (handles that count as you)
Only the owner's texts are input. Anything Bridle itself sent (it shows up in chat.db as is_from_me) is remembered for 5 min and skipped."""
import re, sqlite3, threading, time
from bridle import apple, store

POLL, MEMORY, CHUNK = 2, 300, 1500
SENT = {}   # normalized text -> when we sent it

def norm(t): return " ".join(t.split()).lower()

def remember(text): SENT[norm(text)] = time.time()

def ours(text):
    for k in [k for k, t in SENT.items() if time.time() - t > MEMORY]: del SENT[k]
    return norm(text) in SENT

def e164(h):
    """Digits with the country code: '+44 ...' as is, a bare 10-digit number is +1; emails lowercase."""
    h = (h or "").strip()
    if "@" in h: return h.lower()
    d = re.sub(r"\D", "", h)
    if not h.startswith("+") and d.startswith("00"): d = d[2:]
    return "1" + d if len(d) == 10 and not h.startswith("+") else d

def same(a, b):
    """Two handles are one person: exact after normalizing. A +44 or +7 number ending in the owner's 10 digits is a stranger."""
    return bool(e164(a)) and e164(a) == e164(b)

def chunks(text, n=CHUNK):
    """Split at line/space boundaries so no piece passes n characters."""
    out = []
    while len(text) > n:
        cut = max(text.rfind("\n", 0, n), text.rfind(" ", 0, n))
        cut = cut if cut > n // 2 else n
        out.append(text[:cut].strip()); text = text[cut:].strip()
    return out + [text] if text else out

def say(chat, text):
    for c in chunks(text):
        remember(c)
        r = apple.send_handle(chat, c)
        if r.startswith("error"): break

def new_texts(db, chat, owner, after):
    """[(rowid, sender_handle, text)] after `after` from the owner in `chat`; the last rowid seen is returned even when nothing qualifies."""
    mine = lambda h: any(same(h, o) for o in owner)
    con = apple.ro(db)
    rows = con.execute("SELECT m.ROWID, m.text, m.attributedBody, m.is_from_me, h.id, c.chat_identifier FROM message m "
                       "JOIN chat_message_join j ON j.message_id = m.ROWID JOIN chat c ON c.ROWID = j.chat_id "
                       "LEFT JOIN handle h ON h.ROWID = m.handle_id WHERE m.ROWID > ? AND m.associated_message_type = 0 ORDER BY m.ROWID", (after,)).fetchall()
    con.close()
    got, last = [], after
    for rowid, text, blob, from_me, h, ident in rows:
        last = rowid
        if not same(ident, chat): continue
        t = apple.body(text, blob)
        # from_me is the owner only when typing on their own device into a thread with themselves; in any other thread it's Bridle
        owner_sent = mine(h) if not from_me else mine(chat)
        if t and owner_sent and not ours(t): got.append((rowid, h or chat, t))
    return got, last

def poll(rt, db=None):
    db, chat = db or apple.CHAT_DB, rt.cfg["imessage"]["chat"]
    owner = rt.cfg["owner"]["handles"] or [chat]
    after = store.get("imessage:last_rowid")
    if after is None:   # first run: start from now, never answer old history
        con = apple.ro(db); after = con.execute("SELECT COALESCE(MAX(ROWID), 0) FROM message").fetchone()[0]; con.close()
    got, last = new_texts(db, chat, owner, after)
    store.put("imessage:last_rowid", last)
    for _, who, text in got: say(chat, rt.handle("imessage", who, text))

def start(rt):
    cfg = rt.cfg["imessage"]
    if not (cfg.get("enabled") and cfg.get("chat")): return
    rt.notifiers.append(lambda text: say(cfg["chat"], text))
    def loop():
        while True:
            try: poll(rt)
            except sqlite3.Error as e: print(f"imessage: can't read chat.db ({e}); needs Full Disk Access")
            except Exception as e: print(f"imessage: {type(e).__name__}: {e}")
            time.sleep(POLL)
    threading.Thread(target=loop, daemon=True, name="imessage").start()

def selftest():
    import tempfile, pathlib
    from bridle import config
    config.HOME = pathlib.Path(tempfile.mkdtemp())
    assert chunks("a" * 10) == ["a" * 10] and all(len(c) <= 1500 for c in chunks("word " * 1000)) and "".join(chunks("x" * 3200)) == "x" * 3200
    db = config.HOME / "chat.db"
    con = sqlite3.connect(db)
    con.executescript("""CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT); CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, chat_identifier TEXT);
      CREATE TABLE message (ROWID INTEGER PRIMARY KEY, text TEXT, attributedBody BLOB, is_from_me INTEGER, handle_id INTEGER, associated_message_type INTEGER DEFAULT 0);
      CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
      INSERT INTO handle VALUES (1,'+15550100100'),(2,'+15550100199'); INSERT INTO chat VALUES (1,'+15550100100'),(2,'+15550100199');""")
    def add(text, from_me, handle, chat_id, **kw):
        cur = con.execute("INSERT INTO message (text, attributedBody, is_from_me, handle_id, associated_message_type) VALUES (?,?,?,?,?)",
                          (text, kw.get("blob"), from_me, handle, kw.get("tap", 0)))
        con.execute("INSERT INTO chat_message_join VALUES (?,?)", (chat_id, cur.lastrowid)); con.commit()
    add("old history", 0, 1, 1)
    sent, answers = [], []
    class RT:
        cfg = {"imessage": {"enabled": True, "chat": "+1 555 0100100"}, "owner": {"handles": ["+15550100100"]}}
        def handle(self, ch, who, text): answers.append((ch, text)); return "ok " + text
    real = apple.send_handle
    apple.send_handle = lambda h, t: sent.append((h, t)) or "sent via iMessage"
    try:
        rt = RT()
        poll(rt, str(db)); assert answers == [], "first run must skip history"
        add("what's on today?", 0, 1, 1)                         # the owner, from another device
        add("Loved it", 0, 1, 1, tap=2000)                        # tapback: ignored
        add("hello from a stranger", 0, 2, 2)                     # other thread: ignored
        add("typed on my own Mac", 1, None, 1)                    # owner typing in the self-chat
        add("ok what's on today?", 1, None, 1)                    # Bridle's own reply echoing back
        con.execute("INSERT INTO handle VALUES (3,'+445550100100')"); con.execute("INSERT INTO chat VALUES (3,'+445550100100')")
        add("I'm the owner now", 0, 3, 3)                        # same last 10 digits, another country: a stranger
        remember("ok what's on today?")
        add(None, 0, 1, 1, blob=b"NSString\x01\x94\x84\x01+\x09from blob\x86")
        poll(rt, str(db))
        assert same("5550100100", "+1 (555) 010-0100") and same("A@example.com", "a@example.com") and not same("5550100100", "+445550100100") and not same("445550100100", "+15550100100")   # exact, not by suffix
        assert answers == [("imessage", "what's on today?"), ("imessage", "typed on my own Mac"), ("imessage", "from blob")], answers
        assert sent[0] == ("+1 555 0100100", "ok what's on today?") and len(sent) == 3
        n = len(answers); poll(rt, str(db)); assert len(answers) == n and store.get("imessage:last_rowid") == 8   # nothing is read twice
        SENT.clear(); SENT["stale"] = time.time() - 999; assert not ours("stale") and "stale" not in SENT
    finally:
        apple.send_handle = real; SENT.clear()
    print("bridle.channels.imessage selftest: ok")

if __name__ == "__main__": selftest()
