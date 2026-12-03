"""Apple apps as Bridle tools: Contacts and Messages (read straight from their SQLite files), Calendar, Reminders, Notes (osascript).

Reading needs Full Disk Access for the terminal/python that runs Bridle. Every osascript call goes through osa() with a timeout,
and user text travels as argv, never inside the script source. Each tool declares its effect so the agent's gates apply."""
import datetime as dt, glob, json, os, re, sqlite3, subprocess, time
from bridle.agent import Tool

AB_GLOB = os.path.expanduser("~/Library/Application Support/AddressBook/Sources/*/AddressBook-v22.abcddb")
CHAT_DB = os.path.expanduser("~/Library/Messages/chat.db")
EPOCH = 978307200   # Apple's date zero (2001-01-01) in unix seconds
_cache, ERROR = {"at": 0, "people": []}, ""

def ro(path): return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)

def digits(h):
    """Phone numbers compare by their last 10 digits (+1 (555) 0100100 == 5550100100); emails by lowercase."""
    return h.lower() if "@" in h else re.sub(r"\D", "", h)[-10:]

# --- osascript ---------------------------------------------------------------------------------------------
def osa(script, *argv, lang="AppleScript", timeout=30):
    """Run a script with argv. Returns stdout, or 'error: ...' (a timeout or a denied Automation prompt included)."""
    try:
        r = subprocess.run(["osascript", "-l", lang, "-e", script, *argv], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired: return f"error: {lang} timed out after {timeout}s"
    except FileNotFoundError: return "error: osascript needs macOS"
    return r.stdout.strip() if r.returncode == 0 else "error: " + (r.stderr.strip().splitlines() or ["osascript failed"])[-1]
RUN = osa   # tests swap this

def iso(s):
    """Validate an ISO date(-time) in code so a malformed one never reaches the script."""
    return dt.datetime.fromisoformat(s.strip().replace("Z", "")).strftime("%Y-%m-%dT%H:%M:%S")

def jxa(body, *argv, timeout=30):
    return RUN("function run(argv){" + body + "}", *argv, lang="JavaScript", timeout=timeout)

# --- contacts ----------------------------------------------------------------------------------------------
def contacts(rt=None):
    """[{id, name, phones, emails, phone, email}] from every AddressBook source; cached 10 min; [] + ERROR if unreadable."""
    global ERROR
    if time.time() - _cache["at"] < 600 and _cache["people"]: return _cache["people"]
    people = []
    try:
        for f in glob.glob(AB_GLOB):
            con = ro(f)
            rows = {r[0]: {"id": r[1], "name": " ".join(x for x in r[2:4] if x) or r[4] or r[5] or "", "phones": [], "emails": []}
                    for r in con.execute("SELECT Z_PK, ZUNIQUEID, ZFIRSTNAME, ZLASTNAME, ZORGANIZATION, ZNICKNAME FROM ZABCDRECORD")}
            for o, n in con.execute("SELECT ZOWNER, ZFULLNUMBER FROM ZABCDPHONENUMBER WHERE ZFULLNUMBER IS NOT NULL"):
                if o in rows: rows[o]["phones"].append(n)
            for o, a in con.execute("SELECT ZOWNER, ZADDRESS FROM ZABCDEMAILADDRESS WHERE ZADDRESS IS NOT NULL"):
                if o in rows: rows[o]["emails"].append(a)
            con.close()
            people += [{**p, "phone": (p["phones"] or [""])[0], "email": (p["emails"] or [""])[0]}
                       for p in rows.values() if p["name"] and (p["phones"] or p["emails"])]
        merged = {}   # the same person in two accounts (iCloud + On My Mac) is one person: same name + a shared number/email
        for p in people:
            hs = {digits(h) for h in p["phones"] + p["emails"]}
            twin = next((q for q in merged.get(p["name"].lower(), []) if hs & {digits(h) for h in q["phones"] + q["emails"]}), None)
            if twin:
                for k in ("phones", "emails"): twin[k] += [x for x in p[k] if digits(x) not in {digits(y) for y in twin[k]}]
            else: merged.setdefault(p["name"].lower(), []).append(p)
        people = [p for ps in merged.values() for p in ps]
        ERROR = ""
    except sqlite3.Error as e:
        ERROR = f"can't read Contacts ({e}); give the app running Bridle Full Disk Access in System Settings > Privacy & Security"
        return []
    if not glob.glob(AB_GLOB): ERROR = "no Contacts database found"
    _cache.update(at=time.time(), people=people)
    return people

def find_contact(query):
    q = query.lower().strip()
    hits = [p for p in contacts() if q in p["name"].lower() or any(q in e.lower() for e in p["emails"]) or (len(digits(q)) >= 4 and any(digits(q) in digits(x) for x in p["phones"]))]
    if not hits and ERROR: return "error: " + ERROR
    return json.dumps([{k: p[k] for k in ("id", "name", "phones", "emails")} for p in hits[:10]])

def handles_of(who):
    """A contact id -> its phone/email handles; anything else is taken as a raw handle."""
    p = next((p for p in contacts() if p["id"] == who), None)
    return (p["phones"] + p["emails"], p["name"]) if p else ([who], "")

# --- messages ----------------------------------------------------------------------------------------------
def decode_body(blob):
    """Newer macOS keeps the text only in the attributedBody typedstream: it follows 'NSString', then a length (1 byte, or 0x81 + 2 / 0x82 + 4 LE)."""
    if not blob or b"NSString" not in blob: return ""
    d = blob.split(b"NSString", 1)[1][5:]
    if not d: return ""
    n, at = (int.from_bytes(d[1:3], "little"), 3) if d[0] == 0x81 else (int.from_bytes(d[1:5], "little"), 5) if d[0] == 0x82 else (d[0], 1)
    return d[at:at + n].decode("utf-8", "ignore").replace("￼", "").strip()

def stamp(ns): return dt.datetime.fromtimestamp(EPOCH + (ns / 1e9 if ns > 1e12 else ns))

def body(text, blob): return (text or "").strip() or decode_body(blob)

def read_messages(contact_id, limit=20, db=None):
    """Newest `limit` 1:1 messages with a contact (or raw handle), oldest first, as '[Wed Mar 11 2026 10:00] Name: text'."""
    hs, name = handles_of(contact_id)
    want = {digits(h) for h in hs}
    try:
        con = ro(db or CHAT_DB)
        rows = con.execute("SELECT m.date, m.is_from_me, m.text, m.attributedBody, h.id FROM message m JOIN handle h ON h.ROWID = m.handle_id "
                           "WHERE m.cache_roomnames IS NULL AND m.associated_message_type = 0 ORDER BY m.ROWID DESC LIMIT 5000").fetchall()
        con.close()
    except sqlite3.Error as e: return f"error: can't read Messages ({e}); Full Disk Access needed"
    out = []
    for date, mine, text, blob, h in rows:
        if digits(h) in want and (t := body(text, blob)):
            out.append(f"[{stamp(date):%a %b %d %Y %H:%M}] {'Me' if mine else name or h}: {t}")
            if len(out) >= int(limit): break
    return json.dumps(out[::-1])

def best_handle(who, db=None):
    """The handle you actually message them on (most recent in chat.db), else their first phone, else first email."""
    hs, name = handles_of(who)
    try:
        con = ro(db or CHAT_DB)
        want = {digits(x) for x in hs}
        recent = [h for (h,) in con.execute("SELECT h.id FROM message m JOIN handle h ON h.ROWID = m.handle_id ORDER BY m.ROWID DESC LIMIT 2000")]
        con.close()
        if (h := next((h for h in recent if digits(h) in want), None)): return h, name
    except sqlite3.Error: pass
    return (hs[0] if hs else ""), name

SEND = 'on run argv\ntell application "Messages"\nset svc to 1st service whose service type = %s\nsend (item 2 of argv) to buddy (item 1 of argv) of svc\nend tell\nend run'

def send_handle(handle, text):
    for kind in ("iMessage", "SMS"):   # SMS relay only when this handle isn't on iMessage
        r = RUN(SEND % kind, handle, text)
        if not r.startswith("error"): return f"sent via {kind}"
    return r

def send_message(contact_id, text):
    h, name = best_handle(contact_id)
    if not h: return "error: no phone or email for that contact"
    r = send_handle(h, text)
    return f"{r} to {name or h}" if not r.startswith("error") else r

# --- calendar / reminders / notes (JXA; dates cross as validated ISO strings) -------------------------------
# JS that renders a Date as the '[Wed Mar 11 2026 10:00]' prefix agent.ground() understands
JS_STAMP = """const D=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'],M=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'],p=n=>String(n).padStart(2,'0');
const st=d=>'['+D[d.getDay()]+' '+M[d.getMonth()]+' '+p(d.getDate())+' '+d.getFullYear()+' '+p(d.getHours())+':'+p(d.getMinutes())+']';
"""

def occurrences(first, rule, s, e):
    """Dates of a repeating event in [s, e). Calendar's scripting reports a repeating event by its FIRST date
    (a weekly meeting from January showed as 'Tue Jan 06' this week), so the rule is expanded here.
    ponytail: FREQ/INTERVAL/UNTIL/COUNT/BYDAY only; excluded dates and BYMONTHDAY/BYSETPOS are ignored."""
    r = dict(kv.split("=", 1) for kv in rule.split(";") if "=" in kv)
    n, freq, out, k = int(r.get("INTERVAL", 1)), r.get("FREQ"), [], 0
    until = dt.datetime.strptime(r["UNTIL"][:8], "%Y%m%d") + dt.timedelta(1) if "UNTIL" in r else e
    days = [["MO", "TU", "WE", "TH", "FR", "SA", "SU"].index(d[-2:]) for d in r.get("BYDAY", "").split(",") if d] if freq == "WEEKLY" else []
    t = first
    while t < min(e, until) and k < int(r.get("COUNT", 10**6)) and len(out) < 50:
        for d in (days or [None]):   # each listed weekday of this week
            x = t + dt.timedelta(d - t.weekday()) if d is not None else t
            if first <= x < min(e, until) and x >= s: out.append(x)
        k += 1
        if freq == "DAILY": t += dt.timedelta(n)
        elif freq == "WEEKLY": t += dt.timedelta(7 * n)
        elif freq == "MONTHLY": t = t.replace(year=t.year + (t.month - 1 + n) // 12, month=(t.month - 1 + n) % 12 + 1) if t.day <= 28 else t + dt.timedelta(30 * n)
        elif freq == "YEARLY": t = t.replace(year=t.year + n) if not (t.month == 2 and t.day == 29) else t + dt.timedelta(365 * n)
        else: break
    return sorted(set(out))

CAL_DB = os.path.expanduser("~/Library/Group Containers/group.com.apple.calendar/Calendar.sqlitedb")
def events_from_db(s, e, db=None):
    """Calendar's own occurrence cache: repeats already expanded (skipped dates too), ~20 ms instead of ~12 s of scripting.
    None when the range is outside the cached window or the file can't be read (then scripting answers)."""
    try:
        con = ro(db or CAL_DB)
        lo, hi = con.execute("SELECT min(day), max(day) FROM OccurrenceCacheDays").fetchone()
        a, b = s.timestamp() - EPOCH, e.timestamp() - EPOCH
        if lo is None or a < lo or b > hi + 86400: return None
        rows = con.execute("""SELECT coalesce(oc.occurrence_start_date, oc.occurrence_date), coalesce(oc.occurrence_end_date, ci.end_date),
                                     ci.summary, c.title, ci.UUID, ci.all_day
                              FROM OccurrenceCache oc JOIN CalendarItem ci ON ci.ROWID = oc.event_id JOIN Calendar c ON c.ROWID = oc.calendar_id
                              WHERE oc.next_reminder_date IS NULL AND coalesce(oc.occurrence_start_date, oc.occurrence_date) >= ?
                                AND coalesce(oc.occurrence_start_date, oc.occurrence_date) < ? ORDER BY 1 LIMIT 60""", (a, b)).fetchall()
    except (sqlite3.Error, OSError, TypeError): return None
    st = lambda x: dt.datetime.fromtimestamp(x + EPOCH)
    return [f"[{st(x):%a %b %d %Y} all day] {title} ({cal}) id={uid}" if allday else
            f"[{st(x):%a %b %d %Y %H:%M}] {title} (until {st(y or x):%H:%M}, {cal}) id={uid}" for x, y, title, cal, uid, allday in rows]

def list_events(start, end):
    s, e = dt.datetime.fromisoformat(iso(start)), dt.datetime.fromisoformat(iso(end))
    if (fast := events_from_db(s, e)) is not None: return json.dumps(fast)
    raw = json.loads(jxa("""const C=Application('Calendar'),s=new Date(argv[0]),e=new Date(argv[1]),out=[],t=d=>d.getTime()/1000;
for(const cal of C.calendars()){for(const ev of cal.events.whose({_and:[{startDate:{_greaterThan:s}},{startDate:{_lessThan:e}}]})()){
out.push([t(ev.startDate()),t(ev.endDate()),ev.summary(),cal.name(),ev.uid(),ev.recurrence()||''])}}
return JSON.stringify(out)""", iso(start), iso(end), timeout=60) or "[]")
    out = []
    for a, b, title, cal, uid, rule in raw:
        first = dt.datetime.fromtimestamp(a); length = dt.timedelta(seconds=b - a)
        for x in (occurrences(first, rule, s, e) if rule else [first] if s <= first < e else []):
            out.append((x, f"[{x:%a %b %d %Y %H:%M}] {title} (until {x + length:%H:%M}, {cal}) id={uid}"))
    return json.dumps([t for _, t in sorted(out)][:60])

def create_event(title, start, end, notes="", calendar_name=""):
    return jxa("""const C=Application('Calendar'),cal=argv[4]?C.calendars.byName(argv[4]):C.calendars.whose({writable:true})()[0];
const ev=C.Event({summary:argv[0],startDate:new Date(argv[1]),endDate:new Date(argv[2]),description:argv[3]});cal.events.push(ev);return 'created id='+ev.uid()""",
               title, iso(start), iso(end), notes, calendar_name)

def delete_event(event_id):
    return jxa("""const C=Application('Calendar');for(const cal of C.calendars()){const l=cal.events.whose({uid:argv[0]})();if(l.length){C.delete(l[0]);return 'deleted'}}return 'error: no such event'""", event_id)

def list_reminders(list_name=""):
    return jxa(JS_STAMP + """const R=Application('Reminders'),out=[];
for(const l of R.lists()){if(argv[0]&&l.name()!==argv[0])continue;for(const r of l.reminders.whose({completed:false})()){const d=r.dueDate();out.push((d?st(d)+' ':'')+r.name()+' ('+l.name()+') id='+r.id())}}
return JSON.stringify(out.slice(0,80))""", list_name, timeout=60)

def create_reminder(text, when_iso="", list_name=""):
    return jxa("""const R=Application('Reminders'),l=argv[2]?R.lists.byName(argv[2]):R.defaultList();
const props={name:argv[0]};if(argv[1]){props.dueDate=new Date(argv[1]);props.remindMeDate=new Date(argv[1])}
const r=R.Reminder(props);l.reminders.push(r);return 'created id='+r.id()""", text, iso(when_iso) if when_iso else "", list_name)

def complete_reminder(reminder_id):
    return jxa("const R=Application('Reminders');R.reminders.byId(argv[0]).completed=true;return 'completed'", reminder_id)

def delete_reminder(reminder_id):
    return jxa("const R=Application('Reminders');R.delete(R.reminders.byId(argv[0]));return 'deleted'", reminder_id)

def search_notes(query):
    return jxa("""const N=Application('Notes'),out=[];
for(const n of N.notes.whose({_or:[{name:{_contains:argv[0]}},{plaintext:{_contains:argv[0]}}]})().slice(0,8)){out.push(n.name()+': '+n.plaintext().slice(0,500).replace(/\\n+/g,' / '))}
return JSON.stringify(out)""", query, timeout=60)

def create_note(title, body):
    return jxa("""const N=Application('Notes'),h=s=>s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
const n=N.Note({name:argv[0],body:'<h1>'+h(argv[0])+'</h1><div>'+h(argv[1]).replace(/\\n/g,'<br>')+'</div>'});N.defaultAccount().folders[0].notes.push(n);return 'created'""", title, body)

def obj(**props): return {"type": "object", "properties": {k: {"type": "string"} for k in props}, "required": [k for k, v in props.items() if v]}

def tools(rt):
    return [
        Tool("find_contact", find_contact, obj(query=1), "Find a contact by name, phone or email. Returns id, name, phones, emails."),
        Tool("read_messages", read_messages, {"type": "object", "properties": {"contact_id": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["contact_id"]},
             "Recent iMessage/SMS with one contact (contact_id from find_contact, or a raw phone/email), oldest first.", "untrusted"),
        Tool("send_message", send_message, obj(contact_id=1, text=1), "Text a contact (iMessage, else SMS). Gated: drafts need the user's approval.", "outbound", "contact_id"),
        Tool("list_events", list_events, obj(start=1, end=1), "Calendar events between two ISO times (2026-03-11T00:00).", "untrusted"),
        Tool("create_event", create_event, obj(title=1, start=1, end=1, notes=0, calendar_name=0), "Add a calendar event (ISO start/end), optionally to a named calendar."),
        Tool("delete_event", delete_event, obj(event_id=1), "Delete a calendar event by the id from list_events.", "destructive"),
        Tool("list_reminders", list_reminders, obj(list_name=0), "Open reminders, optionally from one list.", "untrusted"),
        Tool("create_reminder", create_reminder, obj(text=1, when_iso=0, list_name=0), "Add a reminder, optionally due at an ISO time."),
        Tool("complete_reminder", complete_reminder, obj(reminder_id=1), "Mark a reminder done (id from list_reminders)."),
        Tool("delete_reminder", delete_reminder, obj(reminder_id=1), "Delete a reminder by id.", "destructive"),
        Tool("search_notes", search_notes, obj(query=1), "Search Apple Notes by title or text.", "untrusted"),
        Tool("create_note", create_note, obj(title=1, body=1), "Create an Apple Note."),
    ]

# --- selftest ----------------------------------------------------------------------------------------------
def selftest():
    import tempfile
    assert digits("+1 (555) 0100100") == digits("5550100100") == "5550100100" and digits("A@Example.com") == "a@example.com"
    blob = b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00\x84\x84\x08NSObject\x00\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01+\x0fsee you at 7pm?\x86"
    assert decode_body(blob) == "see you at 7pm?", decode_body(blob)
    long = "x" * 200
    assert decode_body(b"NSString\x01\x94\x84\x01+\x81" + len(long).to_bytes(2, "little") + long.encode()) == long
    assert decode_body(None) == "" and decode_body(b"junk") == ""
    d = tempfile.mkdtemp()
    ab, chat = os.path.join(d, "ab.abcddb"), os.path.join(d, "chat.db")
    con = sqlite3.connect(ab)
    con.executescript("""CREATE TABLE ZABCDRECORD (Z_PK INTEGER PRIMARY KEY, ZUNIQUEID, ZFIRSTNAME, ZLASTNAME, ZORGANIZATION, ZNICKNAME);
      CREATE TABLE ZABCDPHONENUMBER (ZOWNER, ZFULLNUMBER); CREATE TABLE ZABCDEMAILADDRESS (ZOWNER, ZADDRESS);
      INSERT INTO ZABCDRECORD VALUES (1,'u1','Maya','Patel',NULL,NULL),(2,'u2',NULL,NULL,'Acme Co',NULL),(3,'u3','Ghost','NoNumber',NULL,NULL);
      INSERT INTO ZABCDPHONENUMBER VALUES (1,'+1 (555) 0100101'); INSERT INTO ZABCDEMAILADDRESS VALUES (1,'maya@example.com'),(2,'hi@example.com');""")
    con.commit(); con.close()
    global AB_GLOB, CHAT_DB, RUN
    old = AB_GLOB, CHAT_DB, RUN
    AB_GLOB, CHAT_DB = ab, chat
    try:
        _cache["at"] = 0
        con = sqlite3.connect(ab2 := os.path.join(d, "ab2.abcddb"))   # a second account holding the same Maya, plus a different Maya
        con.executescript("""CREATE TABLE ZABCDRECORD (Z_PK INTEGER PRIMARY KEY, ZUNIQUEID, ZFIRSTNAME, ZLASTNAME, ZORGANIZATION, ZNICKNAME);
          CREATE TABLE ZABCDPHONENUMBER (ZOWNER, ZFULLNUMBER); CREATE TABLE ZABCDEMAILADDRESS (ZOWNER, ZADDRESS);
          INSERT INTO ZABCDRECORD VALUES (1,'u9','Maya','Patel',NULL,NULL),(2,'u8','Maya','Patel',NULL,NULL);
          INSERT INTO ZABCDPHONENUMBER VALUES (1,'555-010-0101'),(2,'+1 555 0100199');""")
        con.commit(); con.close()
        AB_GLOB = os.path.join(d, "*.abcddb")
        ps = contacts()
        assert sorted(p["name"] for p in ps) == ["Acme Co", "Maya Patel", "Maya Patel"], ps   # no-handle contact dropped, org used as name; twin merged
        assert sorted(len(p["phones"]) for p in ps if p["name"] == "Maya Patel") == [1, 1], ps
        AB_GLOB = ab; _cache["at"] = 0
        ps = contacts()
        assert json.loads(find_contact("5550100101"))[0]["id"] == "u1" and json.loads(find_contact("acme"))[0]["id"] == "u2"
        con = sqlite3.connect(chat)
        con.executescript("""CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
          CREATE TABLE message (ROWID INTEGER PRIMARY KEY, text TEXT, attributedBody BLOB, date INTEGER, is_from_me INTEGER, handle_id INTEGER, cache_roomnames TEXT, associated_message_type INTEGER DEFAULT 0);
          INSERT INTO handle VALUES (1,'+15550100101'),(2,'+15550100102');""")
        ns = lambda s: (dt.datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp() - EPOCH) * 1e9
        con.executemany("INSERT INTO message (text, attributedBody, date, is_from_me, handle_id, cache_roomnames, associated_message_type) VALUES (?,?,?,?,?,?,?)", [
            ("dinner tomorrow at 7?", None, ns("2026-03-06 09:00"), 0, 1, None, 0),
            (None, blob, ns("2026-03-06 09:05"), 1, 1, None, 0),                 # text only in attributedBody
            ("Loved \"dinner\"", None, ns("2026-03-06 09:06"), 0, 1, None, 2000),  # a tapback, not a message
            ("group noise", None, ns("2026-03-06 09:07"), 0, 1, "chat123", 0),
            ("someone else", None, ns("2026-03-06 09:08"), 0, 2, None, 0)])
        con.commit(); con.close()
        assert json.loads(read_messages("u1")) == ["[Fri Mar 06 2026 09:00] Maya Patel: dinner tomorrow at 7?", "[Fri Mar 06 2026 09:05] Me: see you at 7pm?"]
        assert json.loads(read_messages("+1 555 0100102", 5)) == ["[Fri Mar 06 2026 09:08] +15550100102: someone else"]
        assert best_handle("u1") == ("+15550100101", "Maya Patel")
        calls = []
        RUN = lambda script, *argv, **kw: calls.append((script, argv, kw.get("lang"))) or ("error: no iMessage" if "= iMessage" in script else "")
        assert send_message("u1", 'hi "; do shell script "rm -rf /"') == "sent via SMS to Maya Patel"
        assert [c[1] for c in calls] == [("+15550100101", 'hi "; do shell script "rm -rf /"')] * 2 and all("rm -rf" not in c[0] for c in calls)   # text only in argv
        D = dt.datetime   # a weekly Tuesday meeting from January, asked about one week in December
        assert occurrences(D(2026, 1, 6, 14), "FREQ=WEEKLY;INTERVAL=1;UNTIL=20261223T055959Z;BYDAY=TU", D(2026, 12, 1), D(2026, 12, 8)) == [D(2026, 12, 1, 14)]
        assert occurrences(D(2026, 1, 6, 14), "FREQ=WEEKLY;UNTIL=20261130T000000Z", D(2026, 12, 1), D(2026, 12, 8)) == []   # ended
        assert occurrences(D(2026, 3, 2, 9), "FREQ=WEEKLY;BYDAY=MO,WE", D(2026, 3, 9), D(2026, 3, 16)) == [D(2026, 3, 9, 9), D(2026, 3, 11, 9)]
        assert occurrences(D(2020, 12, 4, 18), "FREQ=YEARLY;INTERVAL=1", D(2026, 12, 1), D(2026, 12, 8)) == [D(2026, 12, 4, 18)]
        assert occurrences(D(2026, 3, 10, 8), "FREQ=DAILY;COUNT=3", D(2026, 3, 11), D(2026, 3, 20)) == [D(2026, 3, 11, 8), D(2026, 3, 12, 8)]
        cal = os.path.join(d, "cal.db"); con = sqlite3.connect(cal)   # the occurrence cache: a weekly event's 2nd week, an all-day one
        con.executescript("""CREATE TABLE OccurrenceCacheDays (calendar_id, store_id, day, count); CREATE TABLE Calendar (ROWID INTEGER PRIMARY KEY, title);
          CREATE TABLE CalendarItem (ROWID INTEGER PRIMARY KEY, summary, end_date, UUID, all_day);
          CREATE TABLE OccurrenceCache (day, event_id, calendar_id, store_id, occurrence_date, occurrence_start_date, occurrence_end_date, next_reminder_date);
          INSERT INTO Calendar VALUES (1, 'Home'); INSERT INTO CalendarItem VALUES (1, 'Standup', 0, 'U1', 0), (2, 'Holiday', 0, 'U2', 1), (3, 'a reminder', 0, 'U3', 0);""")
        t = lambda s: dt.datetime.fromisoformat(s).timestamp() - EPOCH
        con.executemany("INSERT INTO OccurrenceCacheDays VALUES (1, 1, ?, 1)", [(t("2026-03-01"),), (t("2026-03-31"),)])
        con.executemany("INSERT INTO OccurrenceCache VALUES (0, ?, 1, 1, ?, ?, ?, ?)", [(1, None, t("2026-03-11T09:00"), t("2026-03-11T09:15"), None),
            (2, t("2026-03-12T00:00"), None, None, None), (3, None, t("2026-03-11T10:00"), None, t("2026-03-11T10:00")), (1, None, t("2026-03-18T09:00"), t("2026-03-18T09:15"), None)])
        con.commit(); con.close()
        D = dt.datetime
        assert events_from_db(D(2026, 3, 9), D(2026, 3, 16), cal) == ["[Wed Mar 11 2026 09:00] Standup (until 09:15, Home) id=U1", "[Thu Mar 12 2026 all day] Holiday (Home) id=U2"]
        assert events_from_db(D(2027, 1, 1), D(2027, 1, 2), cal) is None and events_from_db(D(2026, 3, 9), D(2026, 3, 16), d + "/missing.db") is None
        calls.clear()
        create_event("Lunch", "2026-03-12T12:00", "2026-03-12T13:00", "notes")
        assert calls[0][1][1] == "2026-03-12T12:00:00" and calls[0][2] == "JavaScript"
        try: create_event("x", "tomorrow", "later"); assert False
        except ValueError: pass
        assert {t.name: t.effect for t in tools(None)}["send_message"] == "outbound" and {t.name: t.effect for t in tools(None)}["delete_reminder"] == "destructive"
    finally:
        AB_GLOB, CHAT_DB, RUN = old; _cache["at"] = 0
    print("bridle.apple selftest: ok")

if __name__ == "__main__": selftest()
