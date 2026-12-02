"""Reminders, timers and recurring recipes, kept in the store's jobs table and fired by a 5-second tick.
spec JSON: {text, repeat, dom?, prompt?}. A recipe runs its prompt through the assistant and sends you the answer."""
import datetime as dt, json, threading, time
from bridle import store, timeparse
from bridle.agent import Tool

KINDS = ("reminder", "timer", "recipe")
LATE = dt.timedelta(minutes=10)   # a Mac that slept: fire late, but say so

def add(kind, when, text, repeat=None, **spec):
    assert kind in KINDS, kind
    spec = {**spec, "text": text, "repeat": repeat}
    if repeat == "monthly": spec["dom"] = when.day   # remembered, so a 31st clamped to Feb 28 snaps back in March
    return store.db().execute("INSERT INTO jobs (kind, spec, next_at) VALUES (?,?,?)",
                              (kind, json.dumps(spec), when.timestamp())).lastrowid

def _job(r): return {"id": r["id"], "kind": r["kind"], "when": dt.datetime.fromtimestamp(r["next_at"]), "spec": json.loads(r["spec"]),
                     "text": json.loads(r["spec"])["text"]}

def list():   # noqa: shadows the builtin on purpose (the API is scheduler.list()); never call list() inside this module
    q = "SELECT * FROM jobs WHERE enabled=1 AND kind IN (?,?,?) ORDER BY next_at"
    return [_job(r) for r in store.db().execute(q, KINDS)]

def cancel(id):
    return store.db().execute("DELETE FROM jobs WHERE id=? AND kind IN (?,?,?)", (id, *KINDS)).rowcount > 0

def due(now):
    return [j for j in list() if j["when"] <= now]

def confirm(head, shown, when, repeat=None):
    """'Reminder set: call the dentist — Thu Mar 12, 9:00 AM' (+ ', then every day')."""
    return f"{head}{': ' + shown if shown else ''} — {timeparse.fmt(when)}" + (f", then {timeparse.repeat_words(repeat)}" if repeat else "")

def describe(j):
    return f"#{j['id']} {j['text']} — {timeparse.fmt(j['when'])}" + (f" ({timeparse.repeat_words(j['spec']['repeat'])})" if j["spec"]["repeat"] else "")

def tick(rt, now=None):
    now = now or dt.datetime.now()
    for j in due(now):
        s = j["spec"]
        nxt = timeparse.next_time(j["when"], s["repeat"], now, s.get("dom")) if s["repeat"] else None
        # move or delete BEFORE firing: a crash mid-fire must not repeat the message every 5 seconds
        if nxt: store.db().execute("UPDATE jobs SET next_at=? WHERE id=?", (nxt.timestamp(), j["id"]))
        else: store.db().execute("DELETE FROM jobs WHERE id=?", (j["id"],))
        if j["kind"] == "recipe": rt.notify(rt.handle("scheduler", "owner", s.get("prompt") or s["text"]))
        else: rt.notify("⏰ " + s["text"] + (f" (was due {timeparse.fmt(j['when'])})" if now - j["when"] > LATE else ""))

_started = False
def start(rt):
    global _started
    if _started: return
    _started = True
    def loop():
        while True:
            try: tick(rt)
            except Exception: pass   # the loop outlives any one bad job
            time.sleep(5)
    threading.Thread(target=loop, daemon=True, name="bridle-scheduler").start()

def tools(rt):
    def schedule_reminder(when, text, repeat=None):
        try: w = dt.datetime.fromisoformat(when)
        except ValueError: return "error: when must be ISO local time like 2026-03-12T09:00"
        if w <= dt.datetime.now(): return "error: that time is already past"
        if repeat not in (None, "daily", "weekdays", "monthly") and not str(repeat).startswith("weekly:"): return "error: bad repeat"
        add("reminder", w, text, repeat)
        return confirm("Reminder set", text, w, repeat)
    obj = lambda **p: {"type": "object", "properties": p}
    return [
        Tool("list_scheduled", lambda: "\n".join(describe(j) for j in list()) or "Nothing scheduled.", obj(), "List the owner's pending reminders, timers and scheduled tasks with ids."),
        Tool("cancel_scheduled", lambda id: "Cancelled #%s." % id if cancel(int(id)) else "error: no scheduled item #%s" % id,
             {**obj(id={"type": "integer"}), "required": ["id"]}, "Cancel a scheduled reminder, timer or task by id.", "destructive"),
        Tool("schedule_reminder", schedule_reminder, {**obj(when={"type": "string", "description": "ISO local datetime, from the calendar in the system prompt"},
             text={"type": "string"}, repeat={"type": "string", "description": "daily | weekdays | weekly:mon,wed | monthly"}), "required": ["when", "text"]},
             "Remind the owner at a time. Use only when the time is clear; compute it from the calendar block."),
    ]

def selftest():
    import tempfile
    from pathlib import Path
    from bridle import config
    old, config.HOME = config.HOME, Path(tempfile.mkdtemp())
    D = dt.datetime
    class RT:
        sent, asked = [], []
        def notify(self, t): self.sent.append(t)
        def handle(self, ch, who, text): self.asked.append((ch, who, text)); return "agenda: nothing"
    rt = RT()
    a = add("reminder", D(2026, 3, 11, 9), "call the dentist")
    b = add("recipe", D(2026, 3, 11, 8), "agenda", "weekdays", prompt="send me my agenda")
    c = add("timer", D(2026, 3, 11, 10, 10), "Your timer is up")
    m = add("reminder", D(2026, 1, 31, 8), "pay rent", "monthly")
    assert [j["id"] for j in list()] == [m, b, a, c] and [j["id"] for j in due(D(2026, 3, 11, 9, 30))] == [m, b, a]
    tick(rt, D(2026, 3, 11, 9, 5))   # reminder fires once (deleted), recipe asks the assistant and moves to Thursday
    assert rt.asked == [("scheduler", "owner", "send me my agenda")] and "agenda: nothing" in rt.sent
    assert "⏰ call the dentist" in rt.sent and not any("was due" in t for t in rt.sent[1:2])
    assert any("pay rent (was due" in t for t in rt.sent)   # late firing says so
    tick(rt, D(2026, 3, 11, 9, 6)); assert len(rt.sent) == 3   # nothing fires twice
    rows = {j["id"]: j for j in list()}
    assert a not in rows and rows[b]["when"] == D(2026, 3, 12, 8) and rows[m]["when"] == D(2026, 3, 31, 8) and rows[c]["when"] > D(2026, 3, 11, 9, 6)
    tick(rt, D(2026, 3, 11, 10, 11)); assert rt.sent[-1] == "⏰ Your timer is up"
    t = {x.name: x for x in tools(rt)}
    assert t["list_scheduled"].effect is None and t["cancel_scheduled"].effect == "destructive"
    assert "#%d agenda" % b in t["list_scheduled"].fn() and "every weekday" in t["list_scheduled"].fn()
    assert t["cancel_scheduled"].fn(b).startswith("Cancelled") and t["cancel_scheduled"].fn(b).startswith("error")
    assert t["schedule_reminder"].fn("2020-01-01T09:00", "x").startswith("error") and "Reminder set: x" in t["schedule_reminder"].fn("2099-01-01T09:00", "x")
    config.HOME = old
    print("scheduler selftest: ok")
