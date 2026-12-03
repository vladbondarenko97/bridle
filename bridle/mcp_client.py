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
from bridle.agent import Tool, RCPT as RECIPIENT

# annotations are the server's word, and MCP calls them untrusted hints: a name that says send or delete wins over them
DESTROY = re.compile(r"(?i)(^|_)(delete|remove|drop|destroy|purge|erase|wipe|trash|revoke|pay|transfer|refund|terminate|kill)(_|$)")
READ = re.compile(r"(?i)^(get|list|read|search|find|fetch|view|show)(_|$)")   # "get_post" is a read, not a post
SEND = re.compile(r"(?i)(^|_)(send|post|reply|message|email|text|dm|publish|share|forward|invite|comment|tweet|sms)(_|$)")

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
    n = re.sub(r"[-.\s]", "_", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", t["name"]))   # sendMessage, send-a-new-message -> send_...
    if not READ.search(n):
        if SEND.search(n): return "outbound", next((k for k in RECIPIENT if k in props), None)
        if DESTROY.search(n): return "destructive", None
    if a.get("readOnlyHint"): return "untrusted", None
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

def selftest():
    e = lambda name, **a: effect_of({"name": name, "annotations": a, "inputSchema": {"properties": {"to": {}, "body": {}}}})
    assert e("send_email", readOnlyHint=True) == ("outbound", "to") and e("delete_file", readOnlyHint=True) == ("destructive", None)
    assert e("delete_file", destructiveHint=False) == ("destructive", None) and e("get_post", readOnlyHint=True) == ("untrusted", None)
    assert e("create_note", destructiveHint=False) == (None, None) and e("list_files", readOnlyHint=True) == ("untrusted", None) and e("update_row") == ("destructive", None)
    assert e("sendMessage", destructiveHint=False)[0] == e("conversations_send-a-new-message", destructiveHint=False)[0] == "outbound"
    assert e("add_comment", destructiveHint=False)[0] == "outbound" and e("create_tweet", destructiveHint=False)[0] == "outbound"   # they reach other people
