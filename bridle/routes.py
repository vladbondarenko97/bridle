"""Code answers that run before the model: reminders/timers/alarms, what's scheduled, cancelling, the clock, help.
Times come from timeparse, never the model; when it isn't sure the route steps aside and the model asks."""
import datetime as dt, re
from bridle import scheduler, timeparse
from bridle.agent import SPLIT
from bridle.assistant import route

def now(): return dt.datetime.now()   # a function so tests can pin the clock

POLITE = r"(?:please\s+|can you\s+|could you\s+)?"
HEAD = rf"^\s*{POLITE}(?:remind me\b|set (?:an? |my )?(?:alarm|reminder|timer)\b|wake me\b|(?:set|start) (?:an? )?(?:[\w-]+ ){{0,2}}timer\b|timer (?:for|of)\b|every\b)"
STRIP = rf"(?i)^\s*{POLITE}(?:remind me|set (?:an? |my )?(?:alarm|reminder|timer)|wake me(?: up)?|(?:set|start) (?:an? )?timer|timer)\b\s*(?:to|about|that|for|of)?\s*"
ASK_ME = re.compile(r"(?i)^(?:send|text|give|tell|show|message)\s+me\b")

@route(HEAD)
def schedule(rt, conv, m, text):
    if len(SPLIT.split(text)) > 1: return None   # "remind me at 5 to call mom and text Maya": the agent splits that
    t = re.sub(r"(?i)\btimer\s+(?:for|of)\s+", "timer in ", text)
    t = re.sub(r"(?i)\b(\d+(?:\.\d+)?|an?)[\s-]+(second|sec|minute|min|hour|hr)s?\s+timer\b", r"timer in \1 \2s", t)
    kind_word = next((w for w in ("timer", "alarm", "wake") if re.search(rf"(?i)\b{w}\b", t)), "")
    r = timeparse.parse(t, now(), prefer="am" if kind_word in ("alarm", "wake") else None)
    if not r: return None
    when, repeat, rest = r
    body = re.sub(STRIP, "", rest).strip(" ,.")
    if ASK_ME.match(body) and not re.match(r"(?i)\s*remind me", text):   # "every weekday at 8 send me my agenda": a recipe
        scheduler.add("recipe", when, body, repeat, prompt=body)
        return scheduler.confirm("Scheduled", body, when, repeat)
    if re.match(r"(?i)\s*every\b", text) and not body: return None
    default = {"timer": "Your timer is up", "alarm": "Alarm", "wake": "Time to wake up"}.get(kind_word, "Reminder")
    head = {"timer": "Timer set", "alarm": "Alarm set", "wake": "Alarm set"}.get(kind_word, "Reminder set")
    scheduler.add("timer" if kind_word == "timer" else "reminder", when, body or default, repeat)
    return scheduler.confirm(head, body if not kind_word or body else "", when, repeat)

@route(r"(?i)^\s*(?:what'?s|what is|what do you have|show( me)?|list)\b.*\b(?:scheduled|reminders|alarms|timers)\b|^\s*(?:my )?(?:reminders|alarms|timers)\s*\??$|\breminders? from you\b")
def whats_scheduled(rt, conv, m, text):
    jobs = scheduler.list()
    return "Scheduled:\n" + "\n".join(scheduler.describe(j) for j in jobs) if jobs else "Nothing is scheduled."

@route(r"(?i)^\s*(?:please\s+)?(?:cancel|delete|remove|stop)\s+(?:the\s+|my\s+|that\s+)?(.*?)\b(reminder|alarm|timer)s?\b\s*(.*)$")
def cancel_reminder(rt, conv, m, text):
    """Cancelling is the owner's explicit order, so no confirmation round; but two matches means asking which."""
    thing = f"{m.group(1)} {m.group(3)}".lower()
    pool = [j for j in scheduler.list() if (j["kind"] == "timer") == (m.group(2).lower() == "timer")]
    if (n := re.search(r"\b(\d+)\b", thing)): hits = [j for j in pool if j["id"] == int(n.group(1))]
    else:
        words = [w for w in re.findall(r"[a-z0-9']+", thing) if w not in {"the", "my", "that", "this", "all", "about", "for", "to", "a", "an", "of", "please"}]
        hits = [j for j in pool if all(w in j["text"].lower() for w in words)]
    if len(hits) == 1:
        scheduler.cancel(hits[0]["id"]); return f"Cancelled: {hits[0]['text']} — {timeparse.fmt(hits[0]['when'])}"
    if not hits: return "I don't see a scheduled item like that. Say \"what's scheduled\" to see them."
    return "Which one?\n" + "\n".join(scheduler.describe(j) for j in hits) + "\nSay \"cancel reminder 3\" with the number."

@route(r"(?i)^\s*(?:what(?:'s|s| is)\s+(?:the\s+)?(?:current\s+)?time|what\s+time\s+is\s+it)(?:\s+(?:now|right now))?\s*[?!.]*\s*$")
def clock(rt, conv, m, text):
    n = now(); return f"It's {n.hour % 12 or 12}:{n:%M %p}."

@route(r"(?i)^\s*(?:what\s+day\s+is\s+(?:it|today)|what(?:'s|s| is)\s+(?:the\s+date|today'?s?\s+date|the\s+day|today)(?:\s+today)?)(?:\s+(?:now|right now))?\s*[?!.]*\s*$")
def calendar_day(rt, conv, m, text):
    n = now(); return f"It's {n:%A}, {n:%B} {n.day}, {n.year}."

HELP = """Here's what I can do:

• Reminders and timers: "Remind me to call the dentist tomorrow at 9." "Timer for 10 minutes." "Wake me at 6:30."
• Daily or weekly briefings: "Every weekday at 8, send me my calendar for the day."
• Messages: "Text Maya: running late." If I write the words, I show you a draft first. Nothing goes out without your okay.
• Your stuff: ask about your calendar, messages, notes, or contacts.
• Remembering: tell me something to remember, and ask me about it later.

Say "what's scheduled" to see your reminders, or "cancel the dentist reminder" to remove one."""

@route(r"(?i)^\s*(?:help|what can you do|what are you able to do|how do i use (?:you|this)|what do you do)\s*[?!.]*\s*$")
def help_me(rt, conv, m, text): return HELP

def selftest():
    import tempfile
    from pathlib import Path
    from bridle import config
    from bridle.assistant import Runtime
    from bridle.selftest import scripted, NOW
    old_home, old_now, config.HOME, globals()["now"] = config.HOME, now, Path(tempfile.mkdtemp()), lambda: NOW   # Wed 2026-03-11 10:00
    rt = Runtime(cfg=config.load(), modules=["bridle.routes", "bridle.scheduler"], chat=scripted("model 1", "model 2", "model 2b", "model 3", "model 4"))
    ask = lambda t: rt.handle("test", "me", t)
    assert {t.name for t in rt.tools} >= {"list_scheduled", "cancel_scheduled", "schedule_reminder"}
    assert ask("remind me to call the dentist tomorrow at 9") == "Reminder set: call the dentist — Thu Mar 12, 9:00 AM"
    assert ask("Remind me at 5pm to call mom") == "Reminder set: call mom — Wed Mar 11, 5:00 PM"
    assert ask("set an alarm for 7am") == "Alarm set — Thu Mar 12, 7:00 AM"
    assert ask("wake me at 6:30") == "Alarm set — Thu Mar 12, 6:30 AM"
    assert ask("timer for 10 minutes") == "Timer set — Wed Mar 11, 10:10 AM"
    assert ask("set a 5 minute timer") == "Timer set — Wed Mar 11, 10:05 AM"
    r = ask("every weekday at 8 send me my agenda for the day")
    assert r == "Scheduled: send me my agenda for the day — Thu Mar 12, 8:00 AM, then every weekday", r
    assert next(j for j in scheduler.list() if j["kind"] == "recipe")["spec"]["prompt"] == "send me my agenda for the day"
    assert ask("remind me to buy milk") == "model 1"   # no time: the model asks
    assert ask("remind me at 5pm to call mom and text Maya: hi") == "model 2\n\nmodel 2b"   # compound: the agent splits it, one model turn per part
    assert ask("every day at 7") == "model 3"
    out = ask("what's scheduled?")
    assert "call the dentist" in out and "send me my agenda" in out, out
    assert ask("cancel the dentist reminder") == "Cancelled: call the dentist — Thu Mar 12, 9:00 AM"
    assert ask("cancel the dentist reminder").startswith("I don't see")
    assert ask("cancel the reminder").startswith("Which one?")   # call mom, alarm, wake, agenda...
    assert ask("cancel the timer").startswith("Which one?")   # two timers running
    assert ask("what time is it") == "It's 10:00 AM." and ask("What's the date?") == "It's Wednesday, March 11, 2026."
    assert ask("what day is it") == "It's Wednesday, March 11, 2026."
    assert ask("what time is it in Tokyo") == "model 4"   # not the local clock
    assert "Reminders and timers" in ask("help") and "\n" in HELP
    config.HOME, globals()["now"] = old_home, old_now
    print("routes selftest: ok")
