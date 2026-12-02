"""Settings in ~/.bridle/config.toml (BRIDLE_HOME overrides the folder); secrets in the macOS Keychain, never in the file."""
import os, subprocess, tomllib
from pathlib import Path

HOME = Path(os.environ.get("BRIDLE_HOME", "~/.bridle")).expanduser()

DEFAULTS = {
    "model": {"base_url": "http://127.0.0.1:11434/v1", "model": "", "key": ""},          # key = Keychain service name, or ""
    "cloud": {"base_url": "", "model": "", "key": "", "daily_usd_cap": 1.0},          # optional escalation
    "owner": {"name": "", "handles": []},                                             # iMessage phone/email that count as you
    "imessage": {"enabled": False, "chat": ""},                                       # the thread you text Bridle in
    "web": {"enabled": True, "port": 8788},
    "notify": {"ntfy_url": ""},                                                       # optional phone push (approvals, reminders)
    "mcp": [],                                                                        # [{name, command: [...], effects: {tool: [effect, arg]}}]
}

def load():
    """DEFAULTS overlaid with the user's config.toml, one level deep."""
    cfg = {k: (dict(v) if isinstance(v, dict) else list(v)) for k, v in DEFAULTS.items()}
    f = HOME / "config.toml"
    if f.exists():
        for k, v in tomllib.loads(f.read_text()).items():
            cfg[k] = {**cfg.get(k, {}), **v} if isinstance(v, dict) and isinstance(cfg.get(k), dict) else v
    return cfg

def secret(service):
    """A Keychain generic password (account 'bridle'); '' if missing or not on macOS."""
    if not service: return ""
    try:
        r = subprocess.run(["security", "find-generic-password", "-s", service, "-a", "bridle", "-w"], capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else ""
    except FileNotFoundError:
        return ""

def set_secret(service, value):
    subprocess.run(["security", "add-generic-password", "-U", "-s", service, "-a", "bridle", "-w", value], check=True, capture_output=True)
