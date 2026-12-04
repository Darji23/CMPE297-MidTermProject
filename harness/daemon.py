"""The always-on loop. One process, one event at a time (no parallel spending).

Every tick:
  1. kill switch?          data/STOP exists -> idle
  2. timers                due timers become inbox events (source='timer')
  3. approvals             human-approved actions run (no model call, $0)
  4. rate limit            > MAX_EVENTS_PER_HOUR -> wait
  5. inbox                 take the oldest pending event -> engine -> outbox

Failed events are NEVER retried automatically. Budget exhaustion or
repeated failures write data/STOP, which needs a human `agentctl resume`.

Run:  python3 -m harness.daemon
"""
import time
from datetime import timedelta
import traceback

from . import budget, config, db, engines, memory, tools

SYSTEM = """You are a small always-on personal assistant running inside a harness on the user's computer.
Messages arrive in your inbox from the user (source=cli) or from timers you set earlier (source=timer).
Your final text answer is delivered to the user's outbox automatically.

Rules:
- Be brief (max ~120 words). Every model call costs the user real money.
- Use a tool only when needed. Never call the same tool twice with the same arguments.
- memory_write: only for durable facts the user wants remembered (preferences, names, deadlines).
- create_timer: only when the user explicitly asks for a reminder or a recurring check.
- write_file and run_shell need human approval: request once, then tell the user it is pending.
- If a tool returns DENIED, PENDING or ERROR, do not retry it; explain briefly and stop.
- When a timer fires, just do what its prompt says and reply; do not schedule anything new.

Current time (UTC): {now}
Budget: ${spent:.4f} spent of ${limit:.2f}

Long-term memory (MEMORY.md):
{memory}
"""


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def pause(reason: str):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.STOP_FILE.write_text(reason + "\n")
    db.add_outbox(f"HARNESS PAUSED: {reason}\n    fix it, then: python3 -m harness.agentctl resume",
                  kind="system")
    db.audit("pause", reason)
    log("PAUSED:", reason)


def fire_due_timers():
    fired_today = db.one("SELECT COUNT(*) n FROM audit WHERE kind='timer_fire' AND ts LIKE ?",
                         (db.today() + "%",))["n"]
    for t in db.q("SELECT * FROM timers WHERE status='active' AND due_at<=? ORDER BY due_at",
                  (db.iso(),)):
        if fired_today >= config.MAX_TIMER_FIRES_PER_DAY:
            db.x("UPDATE timers SET status='cancelled' WHERE id=?", (t["id"],))
            db.add_outbox(f"timer #{t['id']} cancelled: daily timer cap "
                          f"({config.MAX_TIMER_FIRES_PER_DAY}) reached", kind="system")
            continue
        fired_today += 1
        db.add_event("timer", f"(timer #{t['id']}) {t['prompt']}", can_schedule=False)
        db.audit("timer_fire", f"timer {t['id']}")
        if t["every_min"]:  # next run is computed from NOW: a sleeping laptop never "catches up"
            nxt = db.iso(db.now() + timedelta(minutes=t["every_min"]))
            db.x("UPDATE timers SET due_at=?, fires=fires+1 WHERE id=?", (nxt, t["id"]))
        else:
            db.x("UPDATE timers SET status='done', fires=fires+1 WHERE id=?", (t["id"],))
        log(f"timer #{t['id']} fired")


def run_approvals():
    db.x("UPDATE approvals SET status='expired' WHERE status='pending' AND created_at<?",
         (db.iso_ago(hours=config.APPROVAL_TTL_HOURS),))
    for a in db.q("SELECT * FROM approvals WHERE status='approved'"):
        result = tools.run_approved(a)
        db.x("UPDATE approvals SET status='executed', result=? WHERE id=?", (result, a["id"]))
        db.add_outbox(f"approval #{a['id']} ({a['tool']}) executed:\n{result}",
                      kind="approval", event_id=a["event_id"])
        log(f"approval #{a['id']} executed")


def process(engine, ev) -> bool:
    log(f"event #{ev['id']} [{ev['source']}] {ev['text'][:80]!r}")
    system = SYSTEM.format(now=db.iso(), spent=budget.spent_total(), limit=config.BUDGET_USD,
                           memory=memory.for_prompt())
    ctx = tools.Ctx(event_id=ev["id"], can_schedule=bool(ev["can_schedule"]))
    try:
        reply = engine.run(ev, system, memory.history_messages(ev["id"]), ctx)
    except budget.BudgetExceeded as e:
        db.x("UPDATE events SET status='failed', error=?, finished_at=? WHERE id=?",
             (str(e), db.iso(), ev["id"]))
        pause(f"budget guard: {e}")
        return False
    except Exception as e:
        db.x("UPDATE events SET status='failed', error=?, finished_at=? WHERE id=?",
             (f"{type(e).__name__}: {e}", db.iso(), ev["id"]))
        db.add_outbox(f"event #{ev['id']} failed (not retried): {type(e).__name__}: {e}",
                      kind="error", event_id=ev["id"])
        log("FAILED:", e)
        traceback.print_exc()
        return False
    db.x("UPDATE events SET status='done', reply=?, finished_at=? WHERE id=?",
         (reply, db.iso(), ev["id"]))
    db.add_outbox(reply, kind="reply", event_id=ev["id"])
    spent = db.one("SELECT COALESCE(SUM(cost_usd),0) s, COUNT(*) n FROM usage WHERE event_id=?",
                   (ev["id"],))
    log(f"event #{ev['id']} done: {spent['n']} model calls, ${spent['s']:.5f}")
    return True


def main():
    db.connect().close()
    db.x("UPDATE events SET status='failed', error='interrupted (daemon restart; not retried)'"
             " WHERE status='processing'")
    engine = engines.get(config.ENGINE)
    model = config.FIREWORKS_MODEL if config.ENGINE == "fireworks" else ""
    log(f"harness up | engine={config.ENGINE} {model}")
    log(f"budget: {budget.status()}")
    if config.STOP_FILE.exists():
        log("STOP file present -> paused. Run: python3 -m harness.agentctl resume")
    failures, was_paused = 0, False
    while True:
        try:
            if config.STOP_FILE.exists():
                if not was_paused:
                    log("paused (data/STOP exists)")
                was_paused = True
                time.sleep(config.POLL_SECONDS)
                continue
            if was_paused:
                log("resumed")
                was_paused, failures = False, 0

            fire_due_timers()
            run_approvals()

            recent = db.one("SELECT COUNT(*) n FROM events WHERE finished_at>=?",
                            (db.iso_ago(hours=1),))["n"]
            if recent >= config.MAX_EVENTS_PER_HOUR:
                time.sleep(config.POLL_SECONDS * 5)
                continue

            ev = db.one("SELECT * FROM events WHERE status='pending' ORDER BY id LIMIT 1")
            if not ev:
                time.sleep(config.POLL_SECONDS)
                continue
            db.x("UPDATE events SET status='processing' WHERE id=?", (ev["id"],))
            if process(engine, ev):
                failures = 0
            else:
                failures += 1
                if failures >= config.MAX_CONSECUTIVE_FAILURES and not config.STOP_FILE.exists():
                    pause(f"{failures} failures in a row - check the log")
        except KeyboardInterrupt:
            log("bye")
            return


if __name__ == "__main__":
    main()
