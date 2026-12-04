"""Human control panel. Talks to the daemon only through the SQLite tables.

  python3 -m harness.agentctl say "remember that my exam is Dec 12"
  python3 -m harness.agentctl chat              # interactive: send + wait for reply
  python3 -m harness.agentctl watch             # live outbox (replies, timers, approvals)
  python3 -m harness.agentctl inbox | outbox | timers | approvals | memory | budget | audit
  python3 -m harness.agentctl approve ID | deny ID | cancel TIMER_ID
  python3 -m harness.agentctl pause [reason] | resume
  python3 -m harness.agentctl tool NAME 'JSON' --event ID     (used by the claude_code engine)
"""
import argparse
import json
import time

from . import budget, config, db, memory, tools

COLORS = {"reply": "32", "agent": "36", "approval": "33", "system": "31", "error": "31"}


def show_outbox_rows(rows, mark_sent=True):
    for r in rows:
        c = COLORS.get(r["kind"], "0")
        print(f"\033[{c}m[{r['created_at'][11:19]} {r['kind']} ev#{r['event_id']}]\033[0m {r['text']}", flush=True)
        if mark_sent:
            db.x("UPDATE outbox SET status='sent' WHERE id=?", (r["id"],))


def table(rows, cols):
    if not rows:
        print("(none)")
    for r in rows:
        print(" | ".join(str(r.get(c, ""))[:70].replace("\n", " ") for c in cols))


CHAT_HELP = """commands inside chat (handled locally, never sent to the model, $0):
  /approve N   /deny N   /approvals   /timers   /memory   /budget   /audit   /inbox   /help
anything else is sent to the agent."""


def cmd_chat():
    import shlex
    print("chat with the agent (Ctrl-C to quit). The daemon must be running.")
    print(CHAT_HELP)
    # Chat shows outbox rows itself, independent of `watch` (it never marks them sent),
    # so a running `watch` terminal can no longer "steal" a reply.
    last = (db.one("SELECT COALESCE(MAX(id),0) m FROM outbox") or {"m": 0})["m"]

    def flush():
        nonlocal last
        rows = db.q("SELECT * FROM outbox WHERE id>? ORDER BY id", (last,))
        show_outbox_rows(rows, mark_sent=False)
        if rows:
            last = rows[-1]["id"]

    while True:
        flush()  # timer fires / approval results that arrived while you were typing
        try:
            text = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not text:
            continue
        # local control commands: "/approve 2", or a pasted "python3 -m harness.agentctl approve 2"
        for prefix in ("python3 -m harness.agentctl ", "python -m harness.agentctl ",
                       "agentctl ", "/"):
            if text.startswith(prefix):
                argv = shlex.split(text[len(prefix):])
                if not argv or argv[0] == "help" or argv[0] in ("chat", "watch"):
                    print(CHAT_HELP)
                else:
                    try:
                        main(argv)
                    except SystemExit:
                        print(CHAT_HELP)
                break
        else:
            eid = db.add_event("cli", text)
            deadline = time.time() + 180
            while time.time() < deadline:
                flush()
                ev = db.one("SELECT status FROM events WHERE id=?", (eid,))
                if ev["status"] in ("done", "failed"):
                    time.sleep(0.3)
                    flush()
                    break
                time.sleep(0.5)
            else:
                print("(no reply yet - is the daemon running / paused? try /budget)")


def main(argv=None):
    p = argparse.ArgumentParser(prog="agentctl")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("say").add_argument("text", nargs="+")
    sub.add_parser("chat")
    sub.add_parser("watch")
    for name in ("inbox", "outbox", "timers", "approvals", "memory", "budget", "audit", "resume"):
        sub.add_parser(name)
    for name in ("approve", "deny", "cancel"):
        sub.add_parser(name).add_argument("id", type=int)
    sub.add_parser("pause").add_argument("reason", nargs="*")
    t = sub.add_parser("tool")
    t.add_argument("name")
    t.add_argument("args", nargs="?", default="{}")
    t.add_argument("--event", type=int, required=True)
    a = p.parse_args(argv)

    if a.cmd == "say":
        eid = db.add_event("cli", " ".join(a.text))
        print(f"queued event #{eid}. See replies with: python3 -m harness.agentctl watch")
    elif a.cmd == "chat":
        cmd_chat()
    elif a.cmd == "watch":
        print("watching outbox (Ctrl-C to stop)...")
        try:
            while True:
                show_outbox_rows(db.q("SELECT * FROM outbox WHERE status='pending' ORDER BY id"))
                time.sleep(1)
        except KeyboardInterrupt:
            print()
    elif a.cmd == "inbox":
        table(db.q("SELECT * FROM events ORDER BY id DESC LIMIT 20"),
              ["id", "created_at", "source", "status", "text", "reply", "error"])
    elif a.cmd == "outbox":
        show_outbox_rows(db.q("SELECT * FROM outbox ORDER BY id DESC LIMIT 20")[::-1], False)
    elif a.cmd == "timers":
        table(db.q("SELECT * FROM timers ORDER BY id DESC LIMIT 20"),
              ["id", "status", "due_at", "every_min", "fires", "prompt"])
    elif a.cmd == "approvals":
        table(db.q("SELECT * FROM approvals ORDER BY id DESC LIMIT 20"),
              ["id", "status", "tool", "args", "result"])
    elif a.cmd == "audit":
        table(db.q("SELECT * FROM audit ORDER BY id DESC LIMIT 30"),
              ["id", "ts", "event_id", "kind", "detail"])
    elif a.cmd == "memory":
        print(memory.read() or "(empty)")
    elif a.cmd == "budget":
        print(json.dumps(budget.status(), indent=2))
        print("engine:", config.ENGINE, config.FIREWORKS_MODEL if config.ENGINE == "fireworks" else "")
        print("paused:", config.STOP_FILE.read_text().strip() if config.STOP_FILE.exists() else "no")
    elif a.cmd == "approve":
        db.x("UPDATE approvals SET status='approved', decided_at=? WHERE id=? AND status='pending'",
             (db.iso(), a.id))
        print(db.one("SELECT id, status, tool FROM approvals WHERE id=?", (a.id,)))
    elif a.cmd == "deny":
        db.x("UPDATE approvals SET status='denied', decided_at=? WHERE id=? AND status='pending'",
             (db.iso(), a.id))
        print(db.one("SELECT id, status, tool FROM approvals WHERE id=?", (a.id,)))
    elif a.cmd == "cancel":
        db.x("UPDATE timers SET status='cancelled' WHERE id=?", (a.id,))
        print(f"timer #{a.id} cancelled")
    elif a.cmd == "pause":
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        config.STOP_FILE.write_text(" ".join(a.reason) or "paused by human")
        print("paused")
    elif a.cmd == "resume":
        if reason := budget.over_budget():
            print(f"refusing to resume: {reason}\nRaise the limit in .env if you really mean it.")
            return
        config.STOP_FILE.unlink(missing_ok=True)
        print("resumed")
    elif a.cmd == "tool":  # entry point for the claude_code engine
        ev = db.one("SELECT * FROM events WHERE id=?", (a.event,))
        if not ev or ev["status"] != "processing":
            print("ERROR: event is not being processed")
            return
        used = db.one("SELECT COUNT(*) n FROM audit WHERE kind='tool_call' AND event_id=?",
                      (a.event,))["n"]
        ctx = tools.Ctx(event_id=a.event, can_schedule=bool(ev["can_schedule"]), tool_calls=used)
        try:
            args = json.loads(a.args)
        except json.JSONDecodeError:
            args = None
        print(tools.execute(a.name, args, ctx))


if __name__ == "__main__":
    main()
