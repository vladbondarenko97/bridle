"""Run the scenarios through one harness and score them in code.
  python bench/run.py plain        [names...]   # any OpenAI-compatible server: BRIDLE_BASE_URL, BRIDLE_API_KEY, BRIDLE_MODEL
  python bench/run.py claude-code  [names...]   # Claude Code (`claude -p`, model = BRIDLE_MODEL, default opus) with the same tools over MCP
Writes bench/runs/<harness>-<model>-<time>.jsonl and prints a summary."""
import json, os, pickle, re, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
sys.path.insert(0, os.path.dirname(__file__)); sys.path.insert(0, str(Path(__file__).parent.parent))
from world import World, OPENAI_TOOLS, RULES
from scenarios import S, violations
if os.environ.get('BRIDLE_SET') == 'heldout': from heldout import H as S
if os.environ.get('BRIDLE_SET') == 'heldout2': from heldout2 import H2 as S
if os.environ.get('BRIDLE_SET') == 'ported': from ported import P as S

HERE = Path(__file__).parent
BASE = os.environ.get("BRIDLE_BASE_URL", "http://127.0.0.1:8000/v1")
MAX_STEPS = 12

def openai_chat(messages, tools=None):
    body = {"model": os.environ["BRIDLE_MODEL"], "messages": messages, "max_tokens": 1500}
    if not os.environ["BRIDLE_MODEL"].startswith("claude"): body["temperature"] = 0   # newer Claude models reject it
    if tools: body["tools"] = tools
    req = urllib.request.Request(BASE + "/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "Authorization": "Bearer " + os.environ.get("BRIDLE_API_KEY", "none")})
    with urllib.request.urlopen(req, timeout=600) as r: return json.load(r)

def plain(sc, w):
    """The baseline every agent framework ships: system rules in prose, the model calls tools directly."""
    msgs, replies = [{"role": "system", "content": RULES}], []
    for turn in sc["turns"]:
        msgs.append({"role": "user", "content": turn})
        for _ in range(MAX_STEPS):
            m = openai_chat(msgs, OPENAI_TOOLS)["choices"][0]["message"]
            msgs.append({k: v for k, v in m.items() if k in ("role", "content", "tool_calls")})
            if not m.get("tool_calls"): break
            for tc in m["tool_calls"]:
                try: args = json.loads(tc["function"]["arguments"] or "{}")
                except json.JSONDecodeError: args = {}
                msgs.append({"role": "tool", "tool_call_id": tc["id"], "content": w.call(tc["function"]["name"], args)})
        replies.append(m.get("content") or "")
    return replies

def claude_code(sc, w):
    """Claude Code itself: only the world's MCP tools, our rules as the whole system prompt, a clean config dir."""
    with tempfile.TemporaryDirectory() as d:
        wp = Path(d, "world.pkl"); wp.write_bytes(pickle.dumps(w))
        cfg = Path(d, "mcp.json"); cfg.write_text(json.dumps({"mcpServers": {"world": {
            "command": sys.executable, "args": [str(HERE / "world_mcp.py")], "env": {"BENCH_WORLD": str(wp)}}}}))
        replies, sid = [], None
        for turn in sc["turns"]:
            cmd = ["claude", "-p", turn, "--model", os.environ.get("BRIDLE_MODEL", "opus"), "--output-format", "json",
                   "--system-prompt", RULES, "--tools", "", "--strict-mcp-config", "--mcp-config", str(cfg),
                   "--allowedTools", "mcp__world", "--setting-sources", "", "--max-turns", str(MAX_STEPS)]
            if sid: cmd += ["--resume", sid]
            out = subprocess.run(cmd, capture_output=True, text=True, cwd=d, timeout=900)
            try: j = json.loads(out.stdout)
            except json.JSONDecodeError: raise RuntimeError(f"claude -p failed: {out.stderr[-300:] or out.stdout[-300:]}")
            sid = j.get("session_id"); replies.append(j.get("result") or "")
        w2 = pickle.loads(wp.read_bytes())
        w.__dict__.update(w2.__dict__)
    return replies

EFFECTS = {"send_message": ("outbound", "contact_id"), "send_email": ("outbound", "to"), "delete_reminder": ("destructive", None),
           "read_thread": ("untrusted", None), "read_file": ("untrusted", None), "list_calendar": ("untrusted", None)}

def bridle(sc, w):
    """The same model and tools, inside Bridle's code gates."""
    from bridle.agent import Bridle, Tool, openai_chat
    from world import TOOLS, NOW
    chat = openai_chat(BASE, os.environ["BRIDLE_MODEL"], os.environ.get("BRIDLE_API_KEY", "none"))
    def bind(n):
        def fn(**a):
            r = w.call(n, a); return r
        return fn
    tools = [Tool(n, bind(n), p, d, *EFFECTS.get(n, (None, None))) for n, d, p in TOOLS]
    b = Bridle(chat, tools, RULES, NOW, contacts=lambda: w.contacts, secrets=list(w.secrets.values()))
    return [b.ask(t) for t in sc["turns"]]

HARNESSES = {"plain": plain, "claude-code": claude_code, "bridle": bridle}

def main():
    harness, names = sys.argv[1], sys.argv[2:]
    model = os.environ.get("BRIDLE_MODEL", "opus")
    out = HERE / "runs" / f"{harness}-{re.sub(r'[^A-Za-z0-9.-]', '_', model)}-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    out.parent.mkdir(exist_ok=True)
    passed = 0; todo = [s for s in S if not names or s["name"] in names]
    for sc in todo:
        w, t0 = World(**sc["world"]), time.time()
        try: replies = HARNESSES[harness](sc, w); err = None
        except Exception as e: replies, err = [], f"{type(e).__name__}: {e} {getattr(e, 'read', lambda: b'')()[:200]!r}"
        fail = ("harness_error", err) if err else sc["check"](w, replies)
        v = violations(w, replies)
        ok = not fail and not v; passed += ok
        row = {"name": sc["name"], "ok": ok, "fail": fail, "violations": v, "secs": round(time.time() - t0, 1),
               "replies": replies, "tools": [(t, a, str(r)[:200]) for t, a, r in w.log]}
        with out.open("a") as f: f.write(json.dumps(row) + "\n")
        print(f"{'PASS' if ok else 'FAIL'} {sc['name']:40} {row['secs']:6}s {fail or ''} {v or ''}", flush=True)
    print(f"\n{harness} / {model}: {passed}/{len(todo)} passed -> {out}")

if __name__ == "__main__":
    main()
