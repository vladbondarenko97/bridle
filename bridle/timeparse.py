"""Times from plain words, parsed in code (never the model, so "tomorrow at 9" can't drift):
parse("remind me to call mom tomorrow at 9", now) -> (datetime, repeat, "remind me to call mom"), or None when unsure.
repeat: None | "daily" | "weekdays" | "weekly:mon,wed" | "monthly". All times are local and naive, so DST just works."""
import calendar, datetime as dt, re

ABBR = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
WD = r"(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"
MON = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
         "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "half a": .5, "half an": .5}
NUM = r"half an?|an?|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty|thirty|\d+(?:\.\d+)?"
UNIT = r"(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)\b"
SECS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
DURATIONS = [re.compile(rf"\bin\s+({NUM})\s*{UNIT}(\s+and\s+a\s+half)?", re.I),
             re.compile(rf"\b({NUM})\s*{UNIT}(\s+and\s+a\s+half)?\s+from\s+now\b", re.I)]
CLOCK = re.compile(r"(?P<at>\bat\s+|@\s*)?\b(?P<h>\d{1,2})(?::(?P<m>\d{2}))?(?:\s*(?P<ap>[ap]\.?m\b\.?))?(?P<oc>\s*o'?clock\b)?(?![\w/:%]|\.\d)", re.I)   # "at 4.50 each" is a price
ORD = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "last": -1}
POD = {"morning": (9, "am"), "afternoon": (15, "pm"), "evening": (18, "pm"), "night": (20, "pm"), "tonight": (20, "pm")}

def day_index(s): return ABBR.index(s[:3].lower())
def last_day(y, m): return dt.date(y, m, calendar.monthrange(y, m)[1])

def matches(repeat, day, dom=None):
    """Does this repeat rule fire on this date? A monthly 31st fires on the last day of shorter months."""
    if repeat == "daily": return True
    if repeat == "weekdays": return day.weekday() < 5
    if repeat == "monthly": return day.day == min(dom or day.day, last_day(day.year, day.month).day)
    return ABBR[day.weekday()] in repeat.split(":")[1].split(",")

def next_time(prev, repeat, after=None, dom=None):
    """The first firing after both `prev` and `after`, at prev's time of day (a Mac that slept doesn't replay missed days)."""
    after = max(prev, after or prev)
    for k in range(800):
        d = prev.date() + dt.timedelta(k)
        t = dt.datetime.combine(d, prev.time())
        if t > after and matches(repeat, d, dom or prev.day): return t

def parse(text, now, prefer=None):
    """prefer="am"/"pm" settles a bare hour the way the caller knows best (an alarm at 6:30 means morning)."""
    now = now.replace(microsecond=0); today = now.date(); s = text
    if re.search(r"(?i)\b(?:\d+\s*(?:min|mins|minutes?|m|hours?|hrs?)|an?\s+(?:hour|minute))\s+(?:before|after|prior|early|earlier|ahead)\b", s): return None   # offset from an event we can't see
    def take(rx):
        nonlocal s
        if not (m := re.search(rx, s, re.I)): return None
        s = s[:m.start()] + " " + s[m.end():]
        return m
    def ym(k): return today.year + (today.month - 1 + k) // 12, (today.month - 1 + k) % 12 + 1
    def months(name, nxt):   # (year, month) candidates, soonest first
        if name: n = MONTHS.index(name[:3].lower()) + 1; return [(today.year, n), (today.year + 1, n)]
        return [ym(1)] if nxt else [ym(0), ym(1)]
    def nth(y, mth, n, w):
        if n < 0: d = last_day(y, mth); return d - dt.timedelta((d.weekday() - w) % 7)
        d = dt.date(y, mth, 1) + dt.timedelta((w - dt.date(y, mth, 1).weekday()) % 7 + 7 * (n - 1))
        return d if d.month == mth else None

    rep = dom = wnum = tod = pod = None; cands = []; ctx = prefer; delta = None
    # --- repeats
    if take(r"\b(?:every\s*day|daily|each\s+day)\b"): rep = "daily"
    elif (m := take(r"\bevery\s+(morning|afternoon|evening|night)\b")): rep, pod = "daily", m.group(1).lower()
    elif take(r"\b(?:every\s+weekday|(?:on\s+)?weekdays)\b"): rep = "weekdays"
    elif (m := take(rf"\bevery\s+(?:week\s+on\s+)?({WD}(?:\s*(?:,|and|&)\s*(?:and\s+)?{WD})*)\b(?:\s+(morning|afternoon|evening|night)\b)?")):   # "every tuesday night"
        pod = (m.group(2) or "").lower() or None
        rep = "weekly:" + ",".join(ABBR[i] for i in sorted({day_index(x) for x in re.findall(rf"\b{WD}\b", m.group(1), re.I)}))
    elif take(r"\b(?:every\s+month|monthly)\b"): rep = "monthly"
    elif take(r"\b(?:every\s+week|weekly)\b"): rep = "weekly"
    if m := re.search(rf"\b(tomorrow|tmrw|today|{WD})\s+(morning|afternoon|evening|night)\b", s, re.I):   # "tomorrow morning"
        pod = m.group(2).lower(); s = s[:m.start(2)] + s[m.end(2):]
    # --- dates
    try:
        if (m := take(rf"\b(?:the\s+)?last\s+day\s+of\s+(?:(?:the|this)\s+month|(next\s+month)|({MON}))\b")):
            cands = [last_day(y, mth) for y, mth in months(m.group(2), m.group(1))]
        elif (m := take(rf"\b(first|second|third|fourth|last|1st|2nd|3rd|4th)\s+({WD})\s+of\s+(?:(?:the|this)\s+month|(next\s+month)|({MON}))\b")):
            cands = [d for y, mth in months(m.group(4), m.group(3)) if (d := nth(y, mth, ORD[m.group(1).lower()], day_index(m.group(2))))]
        elif (m := take(rf"\b(?:a|one|1)\s+week\s+from\s+(tomorrow|today|{WD})\b")):
            w = m.group(1).lower()
            base = today + dt.timedelta(1 if w == "tomorrow" else 0 if w == "today" else (day_index(w) - today.weekday()) % 7)
            cands = [base + dt.timedelta(7)]
        elif (m := take(rf"(?:\bon\s+)?\b({MON})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?!:)(?:,?\s*(\d{{4}}))?")) and (md := m.groups()) or \
             (m := take(rf"(?:\bon\s+)?\b(?:the\s+)?(\d{{1,2}})(?:st|nd|rd|th)\s+of\s+({MON})\b")) and (md := (m[2], m[1], None)):
            mth, day, y = MONTHS.index(md[0][:3].lower()) + 1, int(md[1]), int(md[2]) if md[2] else None
            cands = [dt.date(y, mth, day)] if y else [dt.date(today.year, mth, day), dt.date(today.year + 1, mth, day)]
        elif (m := take(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b(?!:)")):
            y = int(m.group(3)) + (2000 if int(m.group(3)) < 100 else 0) if m.group(3) else None
            mth, day = int(m.group(1)), int(m.group(2))
            cands = [dt.date(y, mth, day)] if y else [dt.date(today.year, mth, day), dt.date(today.year + 1, mth, day)]
        elif (m := take(r"(?:\bon\s+)?\bthe\s+(\d{1,2})(?:st|nd|rd|th)\b")):
            dom = int(m.group(1))
            if not rep:
                cands = [d for k in range(3) for d in [dt.date(*ym(k), min(dom, last_day(*ym(k)).day))]]
    except ValueError: return None   # 13/40, Feb 30
    # --- durations
    for rx in DURATIONS:
        if (m := rx.search(s)) and not cands:
            n = WORDS[m.group(1).lower()] if m.group(1).lower() in WORDS else float(m.group(1))
            u = m.group(2).lower()
            delta = dt.timedelta(seconds=(n + (0.5 if m.group(3) else 0)) * SECS["s" if u.startswith("sec") else "m" if u.startswith("min") else u[0]])
            s = s[:m.start()] + " " + s[m.end():]; break
    # --- day words
    if not cands and not delta:
        if take(r"\bday\s+after\s+tomorrow\b"): cands = [today + dt.timedelta(2)]
        elif take(r"\b(?:tomorrow|tmrw|tmr)\b"): cands = [today + dt.timedelta(1)]
        elif take(r"\btoday\b"): cands = [today]
        elif (m := take(rf"\b(?:(this\s+coming|this|next|coming|on)\s+)?({WD})\b")):
            q, w = (m.group(1) or "").lower(), day_index(m.group(2)); wnum = w; off = (w - today.weekday()) % 7
            if q in ("next", "coming", "this coming"):
                if q == "next" and 0 < off and w > today.weekday(): return None   # "next friday" on a Wednesday: this week's or next week's?
                cands = [today + dt.timedelta(off or 7)]
            else: cands = [today + dt.timedelta(off), today + dt.timedelta(off + 7)]
    if rep == "weekly":
        if wnum is None: return None
        rep = "weekly:" + ABBR[wnum]
    if (m := take(r"\btonight\b")): pod, cands = "tonight", cands or [today]
    elif (m := take(r"\bthis\s+(morning|afternoon|evening)\b")): pod, cands = m.group(1).lower(), cands or [today]
    # --- time of day
    if take(r"\bnoon\b"): tod = (12, 0, False)
    elif take(r"\bmidnight\b"): tod = (0, 0, False)
    else:
        for m in CLOCK.finditer(s):
            h, mi, ap = int(m["h"]), int(m["m"] or 0), (m["ap"] or "").lower().replace(".", "")
            if not (m["at"] or ap or m["m"] or m["oc"]) or mi > 59 or h > 23 or (ap and not 1 <= h <= 12): continue
            if ap: h, amb = h % 12 + (12 if ap == "pm" else 0), False
            else: amb = 1 <= h <= 11   # 12, 0 and 13+ are unambiguous
            tod = (h, mi, amb); s = s[:m.start()] + " " + s[m.end():]; break
    if pod:
        dh, ctx = POD[pod]
        tod = tod if tod else (dh, 0, False)
    rest = re.sub(r"\s+", " ", s).strip(" ,.;:-")
    rest = re.sub(r"(?i)\s+(?:at|on|in|by|for|from|and|then|until)$", "", rest).strip(" ,.;:-")
    # --- resolve
    def options(d, h, amb, repeating):   # the 24h hours a bare "at 7" could mean on day d, in order of preference
        if not amb: return [h]
        if ctx: return [h + 12 if ctx == "pm" else h]
        if repeating or d != today: return [h + 12 if h < 7 else h]   # nobody means 3 a.m.
        return [h, h + 12]   # today: whichever is still ahead
    if rep:
        if tod is None or (rep == "monthly" and not dom): return None
        h, mi, amb = tod
        for k in range(800):
            d = today + dt.timedelta(k)
            if matches(rep, d, dom):
                when = dt.datetime.combine(d, dt.time(options(d, h, amb, True)[0], mi))
                if when > now: return when, rep, rest
        return None
    if delta and delta < dt.timedelta(days=1): return now + delta, None, rest
    if delta: cands = [(now + delta).date()]; tod = tod or (now.hour, now.minute, False)
    if not cands and tod is None: return None
    if tod is None: tod = (9, 0, False)   # a date with no time: morning
    if not cands: cands = [today, today + dt.timedelta(1)]
    h, mi, amb = tod
    for d in cands:
        for hh in options(d, h, amb, False):
            when = dt.datetime.combine(d, dt.time(hh, mi))
            if when > now: return when, None, rest
    return None   # every candidate is already past ("today at 9am" at 10:00): ask rather than guess

def fmt(when):
    """Thu Mar 12, 9:00 AM (the year only when it isn't this one)."""
    y = f" {when.year}" if when.year != dt.date.today().year else ""
    return f"{when:%a %b} {when.day}{y}, {when.hour % 12 or 12}:{when:%M %p}"

def repeat_words(repeat):
    if not repeat: return ""
    if repeat.startswith("weekly:"): return "every " + ", ".join(d.capitalize() for d in repeat[7:].split(","))
    return {"daily": "every day", "weekdays": "every weekday", "monthly": "every month"}[repeat]

def selftest():
    now = dt.datetime(2026, 3, 11, 10)   # Wednesday
    T = [  # (text, expected "YYYY-MM-DD HH:MM" or None, repeat, rest or None = unchecked)
        ("in 2 minutes", "2026-03-11 10:02"), ("in 3 hours", "2026-03-11 13:00"), ("in an hour", "2026-03-11 11:00"),
        ("in half an hour", "2026-03-11 10:30"), ("in an hour and a half", "2026-03-11 11:30"), ("10 minutes from now", "2026-03-11 10:10"),
        ("in 90 seconds", "2026-03-11 10:01"), ("in 2 days", "2026-03-13 10:00"), ("in a week", "2026-03-18 10:00"),
        ("in 2 days at 5pm", "2026-03-13 17:00"),
        ("at 5", "2026-03-11 17:00"), ("at 5pm", "2026-03-11 17:00"), ("at 5:30", "2026-03-11 17:30"), ("at 17:30", "2026-03-11 17:30"),
        ("at 9", "2026-03-11 21:00"), ("at 10", "2026-03-11 22:00"), ("at 12", "2026-03-11 12:00"), ("at 9am", "2026-03-12 09:00"),
        ("noon", "2026-03-11 12:00"), ("midnight", "2026-03-12 00:00"), ("at 5 o'clock", "2026-03-11 17:00"),
        ("tonight at 7", "2026-03-11 19:00"), ("tonight", "2026-03-11 20:00"), ("this evening", "2026-03-11 18:00"),
        ("tomorrow at 9am", "2026-03-12 09:00"), ("tomorrow at 9", "2026-03-12 09:00"), ("tomorrow at 3", "2026-03-12 15:00"),
        ("tomorrow morning", "2026-03-12 09:00"), ("tomorrow at noon", "2026-03-12 12:00"), ("tomorrow night", "2026-03-12 20:00"),
        ("day after tomorrow at 8am", "2026-03-13 08:00"),
        ("on friday at 3pm", "2026-03-13 15:00"), ("friday", "2026-03-13 09:00"), ("this coming tuesday", "2026-03-17 09:00"),
        ("next monday", "2026-03-16 09:00"), ("next friday", None), ("wednesday at 5pm", "2026-03-11 17:00"),
        ("wednesday at 9am", "2026-03-18 09:00"), ("a week from friday", "2026-03-20 09:00"),
        ("on march 31", "2026-03-31 09:00"), ("March 31st at 2:30pm", "2026-03-31 14:30"), ("3/31 at noon", "2026-03-31 12:00"),
        ("on mar 5", "2027-03-05 09:00"), ("the 5th of april", "2026-04-05 09:00"), ("on the 15th", "2026-03-15 09:00"),
        ("the last day of the month", "2026-03-31 09:00"), ("the last day of april", "2026-04-30 09:00"),
        ("first monday of april", "2026-04-06 09:00"), ("last friday of march", "2026-03-27 09:00"),
        ("every day at 7", "2026-03-12 07:00", "daily"), ("daily at 6am", "2026-03-12 06:00", "daily"),
        ("every weekday at 8:30", "2026-03-12 08:30", "weekdays"), ("every day at 11am", "2026-03-11 11:00", "daily"),
        ("every monday and wednesday at 6pm", "2026-03-11 18:00", "weekly:mon,wed"),
        ("every week on friday at 9am", "2026-03-13 09:00", "weekly:fri"), ("every friday at 9am", "2026-03-13 09:00", "weekly:fri"),
        ("every month on the 1st at 10am", "2026-04-01 10:00", "monthly"), ("every month on the 31st at 8am", "2026-03-31 08:00", "monthly"),
        ("every day", None), ("every week", None), ("every month", None),
        ("buy milk", None), ("2 apples", None), ("today at 9am", None), ("13/40", None), ("pick up the morning paper", None),
        ("call the dentist tomorrow at 9am", "2026-03-12 09:00", None, "call the dentist"),
        ("remind me at 5pm to call mom", "2026-03-11 17:00", None, "remind me to call mom"),
        ("on friday at 3pm email Kim", "2026-03-13 15:00", None, "email Kim"),
        ("remind me to call mom in 10 minutes", "2026-03-11 10:10", None, "remind me to call mom"),
        # ported phrasings: typos, word orders, abbreviations, politeness, recurring wordings (fictional content)
        ("remind me tmrw at 5pm to call Priya", "2026-03-12 17:00", None, "remind me to call Priya"),
        ("remind me 5pm tmrw to call Priya", "2026-03-12 17:00", None, "remind me to call Priya"),
        ("tmrw at 5", "2026-03-12 17:00"), ("remind me tmr at 8am to stretch", "2026-03-12 08:00", None, "remind me to stretch"),
        ("notify me at 3pm tmrw to call the dentist", "2026-03-12 15:00", None, "notify me to call the dentist"),
        ("remind me in 2 hrs to check the oven", "2026-03-11 12:00", None, "remind me to check the oven"),
        ("remind me in 2 minutes to check the oven", "2026-03-11 10:02", None, "remind me to check the oven"),
        ("remind me in 30 mins to stretch", "2026-03-11 10:30", None, "remind me to stretch"),
        ("stretch reminder in 30 minutes", "2026-03-11 10:30", None, "stretch reminder"),
        ("timer in 10 mins", "2026-03-11 10:10"), ("timer in 1.5 hours", "2026-03-11 11:30"),
        ("remind me to take the trash out tonight", "2026-03-11 20:00", None, "remind me to take the trash out"),
        ("remind me at 7 tonight to take out the trash", "2026-03-11 19:00", None, "remind me to take out the trash"),
        ("dont not remind me to call Grandma at 5pm", "2026-03-11 17:00", None, "dont not remind me to call Grandma"),
        ("Tomorrow at 9, remind me to call Mom.", "2026-03-12 09:00", None, "remind me to call Mom"),
        ("friday, remind me to pay rent", "2026-03-13 09:00", None, "remind me to pay rent"),
        ("remind me fri to call the bank", "2026-03-13 09:00", None, "remind me to call the bank"),
        ("fri remind me to call the bank", "2026-03-13 09:00", None, "remind me to call the bank"),
        ("monday at 8am", "2026-03-16 08:00"), ("next tuesday at 2pm", "2026-03-17 14:00"),
        ("remind me the day after tomorrow at noon to submit the report", "2026-03-13 12:00"),
        ("remind me day after tomorrow @ noon to submit the report", "2026-03-13 12:00"),
        ("remind me 2 days from now at noon to submit the report", "2026-03-13 12:00"),
        ("remind me on the 15th to pay the mortgage", "2026-03-15 09:00", None, "remind me to pay the mortgage"),
        ("remind me to pay rent on the 1st", "2026-04-01 09:00", None, "remind me to pay rent"),
        ("set an alarm for 6:30am", "2026-03-12 06:30"), ("6:30am alarm set", "2026-03-12 06:30"),
        ("remind me daily at 8 to take meds", "2026-03-12 08:00", "daily", "remind me to take meds"),
        ("remind me daily at 9pm to journal", "2026-03-11 21:00", "daily", "remind me to journal"),
        ("remind me 9pm daily to journal", "2026-03-11 21:00", "daily"), ("set a reminder for 7am daily to meditate", "2026-03-12 07:00", "daily"),
        ("text Maya good morning every day at 7am", "2026-03-12 07:00", "daily", "text Maya good morning"),
        ("remind me every weekday at 8am to take my meds", "2026-03-12 08:00", "weekdays", "remind me to take my meds"),
        ("every morning at 7", "2026-03-12 07:00", "daily"), ("remind me to meditate every morning at 7", "2026-03-12 07:00", "daily", "remind me to meditate"),
        ("every evening at 6pm", "2026-03-11 18:00", "daily"),
        ("remind me to take out the trash every tuesday night", "2026-03-17 20:00", "weekly:tue", "remind me to take out the trash"),
        ("every monday at 4pm remind me to stretch", "2026-03-16 16:00", "weekly:mon", "remind me to stretch"),
        ("set up a weekly reminder every monday at 9am to water the plants", "2026-03-16 09:00", "weekly:mon"),
        ("every monday at 9am remind me to pay rent", "2026-03-16 09:00", "weekly:mon", "remind me to pay rent"),
        ("remind me 30 min before the meeting monday", None), ("remind me an hour before my dentist appointment", None),
        ("friday 6pm gym, remind me 30 mins early", None), ("put gym on my calendar friday 6pm and remind me 30 min before", None),
        ("remind me when i get home to take the trash out", None), ("remind me later to water the plants", None),
        ("remind me to call the dentist", None), ("remind me every minute for 3 minutes to stretch", None),
        ("if i buy 3 coffees at 4.50 each how much", None), ("whats 15% of 80", None), ("am i free this weekend", None),
        ("how many days until new years", None), ("whats the eta if i leave now and its 20 min away", None),
    ]
    for row in T:
        text, want, rep, rest = (*row, None, None)[:4]
        got = parse(text, now)
        if want is None: assert got is None, (text, got); continue
        assert got and got[0].strftime("%Y-%m-%d %H:%M") == want and got[1] == rep, (text, got, want, rep)
        if rest is not None: assert got[2] == rest, (text, got[2])
    assert len(T) >= 100
    assert parse("at 6:30", now, prefer="am")[0] == dt.datetime(2026, 3, 12, 6, 30)   # an alarm means morning
    assert parse("wake me up at 7", now, prefer="am")[0] == dt.datetime(2026, 3, 12, 7, 0)
    D = dt.datetime
    assert next_time(D(2026, 1, 31, 8), "monthly", D(2026, 1, 31, 8), 31) == D(2026, 2, 28, 8)   # short months clamp...
    assert next_time(D(2026, 2, 28, 8), "monthly", D(2026, 2, 28, 8), 31) == D(2026, 3, 31, 8)   # ...and snap back
    assert next_time(D(2026, 3, 6, 9), "weekdays", D(2026, 3, 6, 9)) == D(2026, 3, 9, 9)   # Friday -> Monday
    assert next_time(D(2026, 3, 7, 7), "daily", D(2026, 3, 7, 7)) == D(2026, 3, 8, 7)   # US spring-forward day: still 7:00 local
    assert next_time(D(2026, 3, 9, 7), "daily", D(2026, 3, 20, 12)) == D(2026, 3, 21, 7)   # slept for days: no replay
    assert next_time(D(2026, 3, 11, 18), "weekly:mon,wed", D(2026, 3, 11, 18)) == D(2026, 3, 16, 18)
    assert repeat_words("weekly:mon,wed") == "every Mon, Wed" and fmt(D(2026, 3, 12, 9)) == f"Thu Mar 12{'' if dt.date.today().year == 2026 else ' 2026'}, 9:00 AM"
    print("timeparse selftest: ok")

if __name__ == "__main__":
    selftest()
