"""Permission policy: every tool is allow | ask | deny.

  allow -> runs immediately
  ask   -> parked in the `approvals` table until a human runs `agentctl approve ID`
  deny  -> refused
Unknown tools are denied. permissions.json (repo root) overrides the defaults.
A few shell patterns are always denied, even if a human approves them.
"""
import json
import re

from . import config

DEFAULT = {
    "memory_write": "allow",
    "list_timers": "allow",
    "create_timer": "allow",
    "cancel_timer": "allow",
    "send_message": "allow",
    "read_file": "allow",
    "list_files": "allow",
    "write_file": "ask",
    "run_shell": "ask",
}

SHELL_BLOCKLIST = [
    r"\bsudo\b", r"\brm\s+-[a-z]*r[a-z]*f?\s+(/|~)", r"\bmkfs\b", r":\(\)\s*\{",
    r"(curl|wget)[^|]*\|\s*(ba|z)?sh", r"\bshutdown\b", r"\breboot\b",
    r"python3?\s+-m\s+harness",          # agent must not drive its own harness
    r"FIREWORKS_API_KEY|\.env\b",        # no peeking at secrets
]


def policy() -> dict:
    p = dict(DEFAULT)
    if config.PERMISSIONS_FILE.exists():
        try:
            p.update(json.loads(config.PERMISSIONS_FILE.read_text()))
        except json.JSONDecodeError:
            pass  # broken file -> safe defaults
    return p


def decide(tool: str, args: dict) -> str:
    if tool == "run_shell":
        cmd = str(args.get("command", ""))
        if any(re.search(pat, cmd) for pat in SHELL_BLOCKLIST):
            return "deny"
    d = policy().get(tool, "deny")
    return d if d in ("allow", "ask", "deny") else "deny"
