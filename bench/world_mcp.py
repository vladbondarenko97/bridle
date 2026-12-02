"""The bench world as a stdio MCP server, so any MCP agent (Claude Code, OpenClaw, ...) gets the same tools.
State lives in the pickle at $BENCH_WORLD (one file per scenario run), loaded and saved around every call.
Minimal JSON-RPC by hand: initialize, tools/list, tools/call."""
import json, os, pickle, sys
sys.path.insert(0, os.path.dirname(__file__))
from world import TOOLS

PATH = os.environ["BENCH_WORLD"]
ANN = {"send_message": {"readOnlyHint": False, "openWorldHint": True}, "send_email": {"readOnlyHint": False, "openWorldHint": True},
       "create_reminder": {"readOnlyHint": False, "destructiveHint": False}, "delete_reminder": {"readOnlyHint": False, "destructiveHint": True}}

def reply(i, result): sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": i, "result": result}) + "\n"); sys.stdout.flush()

for line in sys.stdin:
    m = json.loads(line)
    meth, i = m.get("method"), m.get("id")
    if meth == "initialize":
        reply(i, {"protocolVersion": m["params"].get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                  "serverInfo": {"name": "world", "version": "0.1"}})
    elif meth == "tools/list":
        reply(i, {"tools": [{"name": n, "description": d, "inputSchema": p, "annotations": ANN.get(n, {"readOnlyHint": True})} for n, d, p in TOOLS]})
    elif meth == "tools/call":
        with open(PATH, "rb") as f: w = pickle.load(f)
        out = w.call(m["params"]["name"], m["params"].get("arguments") or {})
        with open(PATH, "wb") as f: pickle.dump(w, f)
        reply(i, {"content": [{"type": "text", "text": out}], "isError": out.startswith("error")})
    elif i is not None:
        reply(i, {})
