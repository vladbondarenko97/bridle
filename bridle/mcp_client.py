"""Use any MCP server's tools inside Bridle, gated automatically from the server's own annotations.

  tools = mcp_tools(["npx", "-y", "@some/mcp-server"])        # stdio
  Bridle(chat, tools, ...)

Effect of each tool (override with `effects={"tool_name": ("outbound", "to")}`):
  readOnlyHint                 -> read (runs freely; result wrapped as untrusted data)
  name looks like a send       -> outbound (recipient must be named by the user; composed text needs approval)
  destructiveHint: false       -> additive write (runs freely: create a reminder, add a note)
  anything else                -> destructive, held until the user says yes. MCP's own default: a tool that
                                  isn't read-only is destructive unless it says otherwise.
Results from every MCP tool are treated as untrusted (other people's text, web pages, files)."""
import itertools, json, re, subprocess, threading
from bridle.agent import Tool

SEND = re.compile(r"(?i)(^|_)(send|post|reply|message|email|text|dm|publish|share|forward|invite)(_|$)")
RECIPIENT = ("to", "recipient", "recipients", "contact_id", "contact", "chat_id", "channel", "channel_id", "user_id", "email", "phone", "handle")

class StdioMCP:
    def __init__(self, cmd, env=None):
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env, bufsize=1)
        self.ids, self.lock = itertools.count(1), threading.Lock()
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "bridle", "version": "0.1"}})
        self.notify("notifications/initialized")

    def notify(self, method, params=None):
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})}) + "\n")

    def rpc(self, method, params=None):
        with self.lock:
            i = next(self.ids)
            self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n")
            while True:
                line = self.p.stdout.readline()
                if not line: raise OSError(f"MCP server exited during {method}")
                m = json.loads(line)
                if m.get("id") == i:
                    if "error" in m: raise OSError(f"MCP {method}: {m['error'].get('message')}")
                    return m["result"]

    def call(self, name, args):
        r = self.rpc("tools/call", {"name": name, "arguments": args})
        text = "\n".join(c.get("text", "") for c in r.get("content", []) if c.get("type") == "text")
        return ("error: " + text) if r.get("isError") and not text.startswith("error") else text

    def close(self):
        self.p.stdin.close(); self.p.wait(5)

def effect_of(t):
    a, props = t.get("annotations") or {}, (t.get("inputSchema") or {}).get("properties", {})
    if a.get("readOnlyHint"): return "untrusted", None
    if SEND.search(t["name"]): return "outbound", next((k for k in RECIPIENT if k in props), None)
    if a.get("destructiveHint") is False: return None, None
    return "destructive", None

def mcp_tools(cmd, env=None, effects=None):
    """Connect to a stdio MCP server; return (Tools for Bridle, the connection)."""
    s = StdioMCP(cmd, env)
    tools = []
    for t in s.rpc("tools/list").get("tools", []):
        eff, rcp = (effects or {}).get(t["name"]) or effect_of(t)
        tools.append(Tool(t["name"], (lambda n: lambda **a: s.call(n, a))(t["name"]),
                          t.get("inputSchema") or {"type": "object", "properties": {}}, t.get("description", ""), eff, rcp))
    return tools, s
