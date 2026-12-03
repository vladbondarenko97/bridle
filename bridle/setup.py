"""bridle setup / doctor / up / install / status: getting Bridle running on a Mac and keeping it healthy."""
import json, os, platform, plistlib, sqlite3, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from bridle import config, store

LABEL = "dev.bridle.agent"
PORTS = (8000, 11434, 1234, 8080)   # oMLX, Ollama, LM Studio, llama.cpp
FDA = "System Settings > Privacy & Security > Full Disk Access: add and enable your terminal (or the Python running Bridle)."
AUTOMATION = "System Settings > Privacy & Security > Automation: allow your terminal to control {app}."

# --- detectors: each small and replaceable in tests ------------------------------------------------------
NEEDS_KEY = "(needs an API key)"
def detect_models(key=""):
    """[(base_url, model_id)] from any local OpenAI-compatible server that answers; NEEDS_KEY for one that wants a key."""
    found = []
    for port in PORTS:
        base = f"http://127.0.0.1:{port}/v1"
        try:
            req = urllib.request.Request(base + "/models", headers={"Authorization": f"Bearer {key}"} if key else {})
            with urllib.request.urlopen(req, timeout=2) as r: found += [(base, m["id"]) for m in json.load(r).get("data", [])]
        except urllib.error.HTTPError as e:   # a server that wants a key is still a server (oMLX, LM Studio with auth)
            if e.code in (401, 403): found.append((base, NEEDS_KEY))
        except (OSError, ValueError, KeyError): pass
    return found

def can_read_db(path):
    try: sqlite3.connect(f"file:{path}?mode=ro", uri=True).execute("select 1 from sqlite_master limit 1").fetchall(); return True
    except (sqlite3.Error, OSError): return False

def contacts_readable():
    return any(can_read_db(p) for p in (Path.home() / "Library/Application Support/AddressBook").glob("**/AddressBook-v22.abcddb"))

def automation_ok(app, what):
    # JavaScript launches the app if it isn't open (AppleScript's 'tell' failed with -600 when Calendar was closed)
    try: return subprocess.run(["osascript", "-l", "JavaScript", "-e", f"Application('{app}').{what}().length"], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired): return False

def checks():
    """[(name, ok, how to fix)]; nothing here changes anything."""
    chat = Path.home() / "Library/Messages/chat.db"
    return [
        ("macOS on Apple Silicon", platform.system() == "Darwin" and platform.machine() == "arm64", "Bridle targets Apple Silicon Macs."),
        ("Python 3.11 or newer", sys.version_info >= (3, 11), "Install Python 3.11+ (brew install python)."),
        ("local model server", bool(detect_models()), "Start Ollama, LM Studio, oMLX or llama.cpp (ports 11434, 1234, 8000, 8080), or use a cloud model."),
        ("Messages database (Full Disk Access)", can_read_db(chat), FDA),
        ("Contacts database", contacts_readable(), FDA),
        ("Automation: Calendar", automation_ok("Calendar", "calendars"), AUTOMATION.format(app="Calendar")),
        ("Automation: Reminders", automation_ok("Reminders", "lists"), AUTOMATION.format(app="Reminders")),
        ("Automation: Messages", automation_ok("Messages", "services"), AUTOMATION.format(app="Messages")),
    ]

def doctor(a=None):
    bad = 0
    for name, ok, fix in checks():
        print(f"  {'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f"\n       fix: {fix}")); bad += not ok
    print("all good" if not bad else f"{bad} thing(s) to fix")
    return bad

# --- setup -----------------------------------------------------------------------------------------------
def toml_str(s): return json.dumps(s)   # JSON strings are valid TOML basic strings

def render(model, handles, chat, cloud=None, cloud_key="", model_key=""):
    base, name = model
    out = f"[model]\nbase_url = {toml_str(base)}\nmodel = {toml_str(name)}\nkey = {toml_str(model_key)}\n\n[owner]\nhandles = {json.dumps(handles)}\n\n"
    out += f"[imessage]\nenabled = {'true' if handles and chat else 'false'}\nchat = {toml_str(chat)}\n"
    if cloud: out += f"\n[cloud]\nbase_url = {toml_str(cloud[0])}\nmodel = {toml_str(cloud[1])}\nkey = {toml_str(cloud_key)}\n"
    return out

def setup(a):
    ask = (lambda q, d="": d) if a.yes else (lambda q, d="": input(f"{q}{f' [{d}]' if d else ''}: ").strip() or d)
    doctor()
    f = config.HOME / "config.toml"
    if f.exists() and not (a.force or (not a.yes and ask(f"{f} exists. Overwrite? (y/N)", "n").lower().startswith("y"))):
        return print(f"Kept your existing {f} (use --force to overwrite).")
    models, mkey = detect_models(), ""
    if any(m == NEEDS_KEY for _, m in models):   # ask once, keep it in the Keychain, list that server's models with it
        if (k := os.environ.get("BRIDLE_API_KEY") or ("" if a.yes else ask("Your model server wants an API key (stored in your Keychain)"))):
            config.set_secret(mkey := "bridle-model", k); models = detect_models(k)
        models = [x for x in models if x[1] != NEEDS_KEY]
        if not models: return print("Your model server needs an API key: run `bridle setup` again and enter it (or set BRIDLE_API_KEY).")
    if models:
        for i, (b, m) in enumerate(models): print(f"  {i + 1}. {m}  ({b})")
        model = models[int(ask("Which model", "1")) - 1]
    else:
        model = (ask("Model server URL", "http://127.0.0.1:11434/v1"), ask("Model name", a.model))
    cloud, key = None, ""
    if not a.yes and ask("Add a cloud model as a fallback? (y/N)", "n").lower().startswith("y"):
        cloud = (ask("Cloud base URL (e.g. https://api.openai.com/v1)"), ask("Cloud model"))
        if (secret := ask("API key (stored in your Keychain, not the file)")): config.set_secret(key := "bridle-cloud", secret)
    handle = a.handle or ask("Your iMessage phone number or email (so Bridle knows which texts are yours; blank to skip)")
    chat = a.chat or (ask("The chat to watch (a name or number; blank to skip)") if handle else "")
    config.HOME.mkdir(parents=True, exist_ok=True)
    f.write_text(render(model, [handle] if handle else [], chat, cloud, key, mkey))
    print(f"Wrote {f}. Next: `bridle up` to try it, `bridle install` to run it at login.")

# --- running it ------------------------------------------------------------------------------------------
def up(a):
    from bridle.assistant import Runtime
    rt = Runtime(); rt.start(); print("bridle is running (Ctrl-C to stop)")
    try:
        while True: time.sleep(3600)
    except KeyboardInterrupt: pass

PLIST = Path("~/Library/LaunchAgents/dev.bridle.agent.plist").expanduser()
def plist_bytes(python=None):
    logs = config.HOME / "logs"
    return plistlib.dumps({"Label": LABEL, "ProgramArguments": [python or sys.executable, "-u", "-m", "bridle.cli", "up"], "RunAtLoad": True,
                           "KeepAlive": True, "StandardOutPath": str(logs / "bridle.log"), "StandardErrorPath": str(logs / "bridle.err.log")})

def launchctl(*args): return subprocess.run(["launchctl", *args], capture_output=True, text=True, timeout=30)
DOMAIN = f"gui/{os.getuid()}"

def install(a):
    (config.HOME / "logs").mkdir(parents=True, exist_ok=True); PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_bytes(plist_bytes()); launchctl("bootout", f"{DOMAIN}/{LABEL}")
    r = launchctl("bootstrap", DOMAIN, str(PLIST)); print("installed; runs at login" if r.returncode == 0 else f"launchctl said: {r.stderr.strip()}")

def uninstall(a):
    launchctl("bootout", f"{DOMAIN}/{LABEL}"); PLIST.unlink(missing_ok=True); print("uninstalled")

def restart(a): print(launchctl("kickstart", "-k", f"{DOMAIN}/{LABEL}").stderr.strip() or "restarted")

def status(a):
    r = launchctl("print", f"{DOMAIN}/{LABEL}")
    state = next((l.split("=", 1)[1].strip() for l in r.stdout.splitlines() if l.strip().startswith("state =")), "not installed") if r.returncode == 0 else "not installed"
    print(f"service: {state}")
    m = config.load()["model"]
    try: urllib.request.urlopen(m["base_url"] + "/models", timeout=3); print(f"model: {m['model'] or '(unset)'} reachable")
    except OSError: print(f"model: {m['base_url']} NOT reachable")
    for t in reversed(store.traces(5)): print(f"  {time.strftime('%m-%d %H:%M', time.localtime(t['at']))} {t['route']:<10} {t['ask'][:60]!r}")

def logs(a):
    f = config.HOME / "logs" / "bridle.log"
    os.execvp("tail", ["tail", "-n", "50", "-f", str(f)]) if f.exists() else print(f"no log yet at {f}")

def selftest():
    import contextlib, io
    from types import SimpleNamespace as NS
    config.HOME = Path(tempfile.mkdtemp())
    global detect_models, checks
    real = detect_models, checks
    detect_models = lambda key="": [("http://127.0.0.1:11434/v1", "fake-model:7b")]
    checks = lambda: [("a", True, ""), ("b", False, "go to System Settings")]
    try:
        out = io.StringIO()
        with contextlib.redirect_stdout(out): assert doctor() == 1
        assert "FAIL b" in out.getvalue() and "fix: go to System Settings" in out.getvalue(), out.getvalue()
        with contextlib.redirect_stdout(io.StringIO()):
            setup(NS(yes=True, force=False, model="", handle="me@example.com", chat="Me"))
            before = (config.HOME / "config.toml").read_text()
            setup(NS(yes=True, force=False, model="", handle="other", chat=""))   # must not overwrite
        assert (config.HOME / "config.toml").read_text() == before
        c = config.load()
        assert c["model"]["model"] == "fake-model:7b" and c["owner"]["handles"] == ["me@example.com"] and c["imessage"] == {"enabled": True, "chat": "Me"}, c
        config.HOME = Path(tempfile.mkdtemp())   # a server that wants a key: the key goes to the Keychain, never the placeholder into the file
        saved = []; real_set = config.set_secret; config.set_secret = lambda k, v: saved.append((k, v))
        detect_models = lambda key="": [("http://127.0.0.1:8000/v1", "gemma:12b")] if key == "sk-test" else [("http://127.0.0.1:8000/v1", NEEDS_KEY)]
        os.environ["BRIDLE_API_KEY"] = "sk-test"
        try:
            with contextlib.redirect_stdout(io.StringIO()): setup(NS(yes=True, force=False, model="", handle="", chat=""))
        finally: config.set_secret = real_set; del os.environ["BRIDLE_API_KEY"]
        c = config.load()
        assert c["model"] == {**c["model"], "model": "gemma:12b", "key": "bridle-model"} and saved == [("bridle-model", "sk-test")], (c, saved)
        p = plistlib.loads(plist_bytes("/usr/bin/python3"))
        assert p["Label"] == LABEL and p["KeepAlive"] and p["ProgramArguments"] == ["/usr/bin/python3", "-u", "-m", "bridle.cli", "up"], p
    finally: detect_models, checks = real
