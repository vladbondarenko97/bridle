"""The web channel: a phone-friendly page on 127.0.0.1 (chat, approvals, activity, status).

Loopback only. Every request must carry a loopback Host (DNS rebinding), and every POST a same-origin Origin plus the
per-process token embedded in the page, so another site open in the owner's browser can't drive the assistant."""
import datetime as dt, json, secrets, threading, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from bridle import config, store

PAGE = Path(__file__).with_name("web.html")
LOCK = threading.Lock()   # Bridle holds per-conversation state and isn't thread-safe; one request at a time

def pending(rt):
    """Held actions, each with WHO it goes to: an approval you can't attribute isn't an approval."""
    names = {p["id"]: p["name"] for p in rt.contacts()} if any(t.recipient for t in rt.tools) else {}
    # every address (a cc too) and everything sent (subject, attachments), the way the agent's gates see them
    return [{"conv": f"{ch}\t{who}", "tool": t.name, "args": a,
             "to": ", ".join(str(names.get(r, r)) for r in c.agent.rids(t, a)) if t.effect == "outbound" else "",
             "text": c.agent.body(t, a) if t.effect == "outbound" else None}
            for (ch, who), c in list(rt.convs.items()) for t, a in c.agent.pending]

def activity():
    out = []
    for t in store.traces(50):
        try: steps = json.loads(t["steps"] or "[]")
        except ValueError: steps = []
        tools = [tc["function"]["name"] for m in steps if isinstance(m, dict) for tc in m.get("tool_calls") or []]
        out.append({"at": t["at"], "channel": t["channel"], "route": t["route"], "ask": t["ask"], "reply": t["reply"], "tools": tools})
    return out

def status(rt):
    m, s = rt.cfg["model"], {}
    s["model"], s["base_url"] = m["model"], m["base_url"]
    try:
        key = config.secret(m.get("key", ""))   # a server that wants a key isn't "down"
        urllib.request.urlopen(urllib.request.Request(m["base_url"].rstrip("/") + "/models", headers={"Authorization": f"Bearer {key}"} if key else {}), timeout=2).close(); s["up"] = True
    except Exception: s["up"] = False
    for k, q in (("jobs", "SELECT COUNT(*) FROM jobs WHERE enabled=1"), ("memories", "SELECT COUNT(*) FROM memory")):
        try: s[k] = store.db().execute(q).fetchone()[0]
        except Exception: s[k] = None
    return s

def make_handler(rt, port, token):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def send(self, code, body, ctype="application/json"):
            b = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store"); self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'")
            self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            if self.headers.get("Host") not in hosts: return self.send(403, {"error": "bad host"})
            if self.path == "/": return self.send(200, PAGE.read_text().replace("__TOKEN__", token).encode(), "text/html; charset=utf-8")
            if self.path == "/api/pending": return self.send(200, pending(rt))
            if self.path == "/api/activity": return self.send(200, activity())
            if self.path == "/api/status": return self.send(200, status(rt))
            self.send(404, {"error": "not found"})

        def do_POST(self):
            if self.headers.get("Host") not in hosts or self.headers.get("Origin") not in {f"http://{h}" for h in hosts}:
                return self.send(403, {"error": "bad origin"})
            if not secrets.compare_digest(self.headers.get("X-CSRF", ""), token): return self.send(403, {"error": "bad token"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 100_000: raise ValueError
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError: return self.send(400, {"error": "bad json"})
            if self.path == "/api/chat" and str(body.get("text", "")).strip():
                with LOCK: return self.send(200, {"reply": rt.handle("web", "owner", str(body["text"]).strip())})
            if self.path == "/api/decide" and body.get("decision") in ("yes", "no"):
                key = next((k for k, c in rt.convs.items() if f"{k[0]}\t{k[1]}" == body.get("conv") and c.agent.pending), None)
                if not key: return self.send(404, {"error": "nothing held there"})
                rt.convs[key].agent.held_at = dt.datetime.now()   # the page shows what's held: a tap is a fresh yes
                with LOCK: return self.send(200, {"reply": rt.handle(key[0], key[1], body["decision"])})
            self.send(404, {"error": "not found"})
    return H

def start(rt):
    w = rt.cfg["web"]
    if not w.get("enabled"): return None
    token = secrets.token_urlsafe(24)
    try: srv = ThreadingHTTPServer(("127.0.0.1", w["port"]), make_handler(rt, w["port"], token))   # never 0.0.0.0
    except OSError as e:   # another app has the port: say how to move, keep the rest of Bridle running
        return print(f"Mac app not started: port {w['port']} is in use ({e.strerror}). Set [web] port = <another> in {config.HOME / 'config.toml'}.")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"Mac app: http://127.0.0.1:{w['port']}")
    return srv

def selftest():
    import tempfile, urllib.error
    from bridle import config
    from bridle.assistant import Runtime
    from bridle.agent import Tool
    from bridle.selftest import scripted
    config.HOME = Path(tempfile.mkdtemp())
    def req(port, path, body=None, headers=None):
        r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", json.dumps(body).encode() if body is not None else None, headers or {})
        try:
            with urllib.request.urlopen(r, timeout=5) as x: return x.status, x.read().decode()
        except urllib.error.HTTPError as e: return e.code, e.read().decode()
    def boot(rt):
        cfg = {**rt.cfg, "web": {"enabled": True, "port": 0}}
        rt.cfg = cfg
        srv = ThreadingHTTPServer(("127.0.0.1", 0), None)   # grab a free port, then build the real handler for it
        port = srv.server_address[1]; srv.RequestHandlerClass = make_handler(rt, port, "tok123")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, port, {"Origin": f"http://127.0.0.1:{port}", "X-CSRF": "tok123", "Content-Type": "application/json"}

    rt = Runtime(cfg=config.load(), modules=[], chat=scripted("hi"))
    srv, port, h = boot(rt)
    code, page = req(port, "/"); assert code == 200 and "tok123" in page and "__TOKEN__" not in page
    assert req(port, "/api/chat", {"text": "yo"}, {"Content-Type": "application/json"})[0] == 403          # no Origin
    assert req(port, "/api/chat", {"text": "yo"}, {**h, "Origin": "http://evil.example"})[0] == 403          # wrong Origin
    assert req(port, "/api/chat", {"text": "yo"}, {**h, "X-CSRF": "nope"})[0] == 403                         # wrong token
    code, out = req(port, "/api/chat", {"text": "yo"}, h); assert code == 200 and json.loads(out)["reply"] == "hi", out
    assert req(port, "/api/pending")[1] == "[]"
    act = json.loads(req(port, "/api/activity")[1]); assert act[0]["ask"] == "yo" and act[0]["route"] == "agent"
    st = json.loads(req(port, "/api/status")[1]); assert st["up"] is False and st["jobs"] == 0 and st["memories"] == 0, st
    srv.shutdown()

    sent = []
    send = Tool("send", lambda contact_id, text: sent.append(text) or "delivered",
                {"type": "object", "properties": {"contact_id": {"type": "string"}, "text": {"type": "string"}}}, "", "outbound", "contact_id")
    rt = Runtime(cfg=config.load(), modules=[], chat=scripted([("send", {"contact_id": "c3", "text": "Sounds great, see you at 7"})], "Draft ready, send?"))
    rt.tools = [send]; rt.contacts = lambda: [{"id": "c3", "name": "Maya Patel"}]
    srv, port, h = boot(rt)
    req(port, "/api/chat", {"text": "reply to Maya for me"}, h); assert sent == []
    rt.convs[("web", "owner")].agent.held_at -= dt.timedelta(hours=3)   # held for hours: the tap still decides
    held = json.loads(req(port, "/api/pending")[1])
    assert len(held) == 1 and held[0]["args"]["text"] == "Sounds great, see you at 7", held
    rt.convs[("web", "owner")].agent.pending[0][1]["cc"] = "c9"   # a cc and a subject are shown, not just the main recipient and text
    rt.convs[("web", "owner")].agent.pending[0][1]["subject"] = "re: 7"
    shown = json.loads(req(port, "/api/pending")[1])[0]; assert shown["to"] == "Maya Patel, c9" and shown["text"] == "Sounds great, see you at 7 re: 7", shown
    for k in ("cc", "subject"): del rt.convs[("web", "owner")].agent.pending[0][1][k]
    assert req(port, "/api/decide", {"conv": "web\tnobody", "decision": "yes"}, h)[0] == 404
    assert req(port, "/api/decide", {"conv": held[0]["conv"], "decision": "yes"}, h)[0] == 200
    assert sent == ["Sounds great, see you at 7"], sent
    assert req(port, "/api/pending")[1] == "[]"
    srv.shutdown()
    print("bridle web selftest: ok")

if __name__ == "__main__":
    selftest()
