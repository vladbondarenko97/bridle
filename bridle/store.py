"""One SQLite file (~/.bridle/bridle.db) for everything Bridle remembers: traces, memory (FTS5), jobs, small key/values."""
import json, sqlite3, threading, time
from bridle import config

_local = threading.local()
SCHEMA = """
CREATE TABLE IF NOT EXISTS traces (id INTEGER PRIMARY KEY, at REAL, channel TEXT, who TEXT, ask TEXT, route TEXT, reply TEXT, steps TEXT);
CREATE TABLE IF NOT EXISTS memory (id INTEGER PRIMARY KEY, at REAL, kind TEXT, text TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(text, content='memory', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS memory_ai AFTER INSERT ON memory BEGIN INSERT INTO memory_fts(rowid, text) VALUES (new.id, new.text); END;
CREATE TRIGGER IF NOT EXISTS memory_ad AFTER DELETE ON memory BEGIN INSERT INTO memory_fts(memory_fts, rowid, text) VALUES ('delete', old.id, old.text); END;
CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY, kind TEXT, spec TEXT, next_at REAL, enabled INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""

def db():
    """One connection per thread; created with the schema on first use."""
    if getattr(_local, "con", None) is None or getattr(_local, "home", None) != config.HOME:
        config.HOME.mkdir(parents=True, exist_ok=True)
        _local.con = sqlite3.connect(config.HOME / "bridle.db", timeout=10, isolation_level=None)
        _local.con.row_factory = sqlite3.Row
        _local.con.executescript(SCHEMA)
        _local.home = config.HOME
    return _local.con

def trace(channel, who, ask, route, reply, steps=()):
    db().execute("INSERT INTO traces (at, channel, who, ask, route, reply, steps) VALUES (?,?,?,?,?,?,?)",
                 (time.time(), channel, who, ask, route, reply, json.dumps(list(steps), default=str)))

def traces(limit=50):
    return [dict(r) for r in db().execute("SELECT * FROM traces ORDER BY id DESC LIMIT ?", (limit,))]

def get(k, default=None):
    r = db().execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return json.loads(r["v"]) if r else default

def put(k, v):
    db().execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)", (k, json.dumps(v)))
