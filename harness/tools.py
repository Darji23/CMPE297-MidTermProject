"""Tools the agent can call. Every call goes through execute(), which:
  1. enforces the per-event tool-call cap,
  2. asks the permission policy (allow / ask / deny),
  3. writes an audit row,
  4. runs the tool, or parks it in the approvals queue.
Approved actions are executed later by the daemon WITHOUT another model call
(so approvals cost $0).
"""
import json
import subprocess
from dataclasses import dataclass
from datetime import timedelta

from . import config, db, memory, permissions


@dataclass
class Ctx:
    event_id: int | None
    can_schedule: bool = True     # False for timer-fired events (no timer chains)
    tool_calls: int = 0
    messages_sent: int = 0


def _fn(name, desc, props, required):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": required}}}


S = {"type": "string"}
N = {"type": "number"}
SPECS = [
    _fn("memory_write", "Save one short durable fact to long-term memory.", {"note": S}, ["note"]),
    _fn("create_timer", "Schedule a future prompt to yourself. Use in_minutes for one-shot, "
        "every_minutes for repeating. Only when the user asks for a reminder/recurring check.",
        {"prompt": S, "in_minutes": N, "every_minutes": N}, ["prompt"]),
    _fn("list_timers", "List active timers.", {}, []),
    _fn("cancel_timer", "Cancel a timer by id.", {"id": N}, ["id"]),
    _fn("send_message", "Send an extra message to the user's outbox (your final answer is sent "
        "automatically; use this rarely).", {"text": S}, ["text"]),
    _fn("list_files", "List files in the agent workspace.", {}, []),
    _fn("read_file", "Read a text file from the agent workspace.", {"path": S}, ["path"]),
    _fn("write_file", "Write a text file in the agent workspace (needs human approval).",
        {"path": S, "content": S}, ["path", "content"]),
    _fn("run_shell", "Run a shell command inside the workspace (needs human approval).",
        {"command": S}, ["command"]),
]
TOOL_NAMES = [s["function"]["name"] for s in SPECS]


# ---------------- implementations ----------------
def _num(v):
    if v in (None, "", 0, "0"):
        return None
    return float(v)


def _create_timer(a, ctx):
    if not ctx.can_schedule:
        return "DENIED: timer-triggered runs cannot create timers (loop protection)."
    active = db.one("SELECT COUNT(*) n FROM timers WHERE status='active'")["n"]
    if active >= config.MAX_ACTIVE_TIMERS:
        return f"DENIED: already {active} active timers (max {config.MAX_ACTIVE_TIMERS})."
    prompt = str(a.get("prompt", "")).strip()[:300]
    if not prompt:
        return "ERROR: prompt is required"
    every = _num(a.get("every_minutes"))
    if every is not None and every < config.MIN_TIMER_EVERY_MIN:
        return f"DENIED: repeating timers must be >= {config.MIN_TIMER_EVERY_MIN} minutes."
    first = _num(a.get("in_minutes")) or every
    if first is None:
        return "ERROR: give in_minutes or every_minutes"
    if not 0.5 <= first <= 10080:
        return "ERROR: in_minutes must be between 0.5 and 10080 (one week)"
    due = db.iso(db.now() + timedelta(minutes=first))
    tid = db.x("INSERT INTO timers(created_at, prompt, due_at, every_min) VALUES(?,?,?,?)",
               (db.iso(), prompt, due, int(every) if every else None))
    return f"timer #{tid} set; first fire {due} UTC" + (f", then every {int(every)} min" if every else "")


def _list_timers(a, ctx):
    rows = db.q("SELECT id, prompt, due_at, every_min, fires FROM timers WHERE status='active'")
    return json.dumps(rows) if rows else "no active timers"


def _cancel_timer(a, ctx):
    tid = int(float(a.get("id", 0)))
    db.x("UPDATE timers SET status='cancelled' WHERE id=? AND status='active'", (tid,))
    return f"timer #{tid} cancelled"


def _send_message(a, ctx):
    if ctx.messages_sent >= 2:
        return "DENIED: at most 2 extra messages per event."
    ctx.messages_sent += 1
    db.add_outbox(str(a.get("text", ""))[:2000], kind="agent", event_id=ctx.event_id)
    return "sent"


def _safe_path(p: str):
    base = config.WORKSPACE.resolve()
    base.mkdir(parents=True, exist_ok=True)
    full = (base / str(p)).resolve()
    if full != base and base not in full.parents:
        raise ValueError("path escapes the workspace")
    return full


def _list_files(a, ctx):
    base = _safe_path(".")
    files = [str(f.relative_to(base)) for f in base.rglob("*") if f.is_file()][:100]
    return "\n".join(files) or "(workspace is empty)"


def _read_file(a, ctx):
    return _safe_path(a.get("path", ""))\
        .read_text(errors="replace")[:config.TOOL_RESULT_MAX_CHARS]


def _write_file(a, ctx):
    f = _safe_path(a.get("path", ""))
    content = str(a.get("content", ""))[:20000]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(content)
    return f"wrote {len(content)} chars to {f.relative_to(config.WORKSPACE.resolve())}"


def _run_shell(a, ctx):
    cmd = str(a.get("command", ""))
    r = subprocess.run(cmd, shell=True, cwd=_safe_path("."), capture_output=True,
                       text=True, timeout=config.SHELL_TIMEOUT)
    return f"exit={r.returncode}\n{(r.stdout + r.stderr)[-3000:]}"


IMPL = {
    "memory_write": lambda a, ctx: memory.append(a.get("note", "")),
    "create_timer": _create_timer,
    "list_timers": _list_timers,
    "cancel_timer": _cancel_timer,
    "send_message": _send_message,
    "list_files": _list_files,
    "read_file": _read_file,
    "write_file": _write_file,
    "run_shell": _run_shell,
}


# ---------------- gate ----------------
def execute(name: str, args, ctx: Ctx) -> str:
    ctx.tool_calls += 1
    if ctx.tool_calls > config.MAX_TOOL_CALLS_PER_EVENT:
        return "ERROR: tool-call limit for this message reached. Stop calling tools and answer."
    if name not in IMPL:
        return f"ERROR: unknown tool {name}"
    if not isinstance(args, dict):
        return "ERROR: arguments must be a JSON object"
    decision = permissions.decide(name, args)
    db.audit("tool_call", json.dumps({"tool": name, "args": args, "decision": decision}),
             ctx.event_id)
    if decision == "deny":
        return f"DENIED by permission policy: {name}"
    if decision == "ask":
        dup = db.one("SELECT id FROM approvals WHERE status='pending' AND tool=? AND args=?",
                     (name, json.dumps(args)))
        if dup:  # same action already waiting: don't pile up duplicate requests
            return (f"PENDING: this exact action is already waiting as approval #{dup['id']}. "
                    "Do not retry. Tell the user to approve or deny it.")
        aid = db.x("INSERT INTO approvals(created_at, event_id, tool, args) VALUES(?,?,?,?)",
                   (db.iso(), ctx.event_id, name, json.dumps(args)))
        db.add_outbox(f"APPROVAL NEEDED #{aid}: {name} {json.dumps(args)[:400]}\n"
                      f"    python3 -m harness.agentctl approve {aid}    "
                      f"| python3 -m harness.agentctl deny {aid}",
                      kind="approval", event_id=ctx.event_id)
        return (f"PENDING: approval #{aid} requested from the human. Do not retry. "
                "Tell the user it is waiting for approval.")
    try:
        return str(IMPL[name](args, ctx))[:config.TOOL_RESULT_MAX_CHARS]
    except Exception as e:  # tool errors go back to the model as text
        return f"ERROR: {type(e).__name__}: {e}"


def run_approved(approval: dict) -> str:
    """Execute an action a human approved. No model call happens here."""
    args = json.loads(approval["args"])
    if permissions.decide(approval["tool"], args) == "deny":
        return "refused: action is on the hard blocklist"
    ctx = Ctx(event_id=approval["event_id"])
    db.audit("approved_exec", f"{approval['tool']} {approval['args']}", approval["event_id"])
    try:
        return str(IMPL[approval["tool"]](args, ctx))[:config.TOOL_RESULT_MAX_CHARS]
    except Exception as e:
        return f"ERROR: {type(e).__name__}: {e}"
