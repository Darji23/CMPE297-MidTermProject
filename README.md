# Always-On Agent Harness (minimal)

## 🎥 Demo video

**▶ Video Link: [Click Here](https://drive.google.com/file/d/1HtHhdhA7itSq5ujkTPKYqsMnIvdaC6Ap/view?usp=sharing)**

What the video covers: architecture walkthrough, a live demo of the inbox, timers, memory, permissions and outbox, restart survival, and the cost guards. The script is in [DEMO.md](DEMO.md).

---

A small personal agent that keeps running on a server or laptop. It shows the
five parts such an agent needs, built around a swappable model engine:

| Piece | What it is here | Where |
|---|---|---|
| **Inbox** | `events` table: messages from you (`cli`) or from timers (`timer`) | `harness/db.py` |
| **Timers** | `timers` table: one-shot or repeating prompts the agent sets for itself | `harness/daemon.py` → `fire_due_timers` |
| **Memory** | `data/memory/MEMORY.md` (long-term) + last N inbox turns (short-term) | `harness/memory.py` |
| **Permissions** | each tool is `allow` / `ask` / `deny`; `ask` waits for `agentctl approve` | `permissions.json`, `harness/permissions.py` |
| **Outbox** | `outbox` table: replies, approval requests, alerts | `agentctl watch` |
| **Engine** | `mock` ($0), `fireworks` (any Fireworks model), `claude_code` (Claude Code CLI) | `harness/engines.py` |

Pure Python standard library. **No `pip install`, no dependencies.** Needs Python 3.10+.

```
                 ┌──────────────── harness/daemon.py (always on, 1 event at a time) ───────────────┐
 you ──agentctl──►  INBOX (events)  ──►  ENGINE (mock | fireworks | claude_code)  ──►  OUTBOX  ──► agentctl watch
                 │     ▲                    │  tool calls                                  ▲       │
                 │     │                    ▼                                              │       │
                 │  TIMERS ◄── create_timer   PERMISSIONS ── allow ─► run tool ─────────────┤       │
                 │                            │                                             │       │
                 │                            └── ask ─► APPROVALS ─► you: agentctl approve ┘       │
                 │  MEMORY.md ◄── memory_write        BUDGET LEDGER (checked before every call)     │
                 └──────────────────────────────────────────────────────────────────────────────────┘
```

## Cost safety (why this cannot burn $10)

Every guard is enforced **in code**, not by asking the model nicely:

| Guard | Default | Hard ceiling in code |
|---|---|---|
| Lifetime budget (SQLite ledger, survives restarts) | $0.50 | $2.00 |
| Daily budget | $0.25 | $1.00 |
| Model calls per message | 4 | 6 |
| Tool calls per message | 5 | 8 |
| Model calls per day | 150 | 400 |
| Messages processed per hour | 30 | 60 |
| Max output tokens per call | 400 | 1024 |
| Max request size | ~8k tokens | ~16k tokens |

Plus loop breakers:
- The budget is checked **before** each request, using the worst-case cost (prompt + max output) at a deliberately high price ($0.90/M).
- **No automatic retries.** A failed message stays failed. A restart marks in-flight messages failed rather than re-running them.
- 3 failures in a row, or any budget limit → the daemon writes `data/STOP` and **pauses**. `agentctl resume` refuses while you are over budget.
- The outbox never feeds back into the inbox, so the agent cannot talk to itself.
- Timer-fired runs **cannot create timers** (no timer chains). Repeating timers ≥ 10 min, max 3 active, max 24 fires/day. A laptop waking from sleep fires a missed timer once; it does not catch up.
- An identical tool call (same name + args) in one message is blocked.
- Approved actions run **without** another model call ($0).
- Kill switch: `agentctl pause` (or `touch data/STOP`).

Worst case per message ≈ 4 calls × (~3k in + 400 out tokens) × $0.90/M ≈ **$0.013**.
A normal message is 1–2 calls ≈ **$0.002–0.005**. The $0.50 default budget covers well over 100 messages.

## Setup

```bash
git clone <your-repo-url> always-on-harness && cd always-on-harness
cp .env.example .env        # then edit .env
```

Start with `ENGINE=mock` (no API calls, $0). Switch to `ENGINE=fireworks` once the plumbing works.

Check that your Fireworks model exists. Listing models is free:
```bash
curl -s https://api.fireworks.ai/inference/v1/models -H "Authorization: Bearer $FIREWORKS_API_KEY" | python3 -m json.tool | grep '"id"'
```
Pick a model that supports **function calling** (default: `glm-5p3-flash`; run `python3 -m harness.probe` to see which models your key can use) and put its full id in `FIREWORKS_MODEL`.

## Run (3 terminals)

```bash
python3 -m harness.daemon                 # terminal 1: the always-on loop
python3 -m harness.agentctl watch         # terminal 2: live outbox
python3 -m harness.agentctl chat          # terminal 3: talk to it
```

Other commands:
```bash
python3 -m harness.agentctl say "remember that my midterm demo is Dec 10"
python3 -m harness.agentctl inbox
python3 -m harness.agentctl timers
python3 -m harness.agentctl approvals
python3 -m harness.agentctl approve 1
python3 -m harness.agentctl deny 1
python3 -m harness.agentctl memory
python3 -m harness.agentctl budget
python3 -m harness.agentctl audit
python3 -m harness.agentctl pause
python3 -m harness.agentctl resume
```

## Keep it always on

- **Quick:** `tmux new -s agent 'python3 -m harness.daemon'`, then detach with `Ctrl-b d`.
- **macOS:** `deploy/com.harness.agent.plist` (launchd, restarts on crash and at login).
- **Linux server:** `deploy/harness.service` (systemd).

## Engines (any SDK)

An engine is a class with `run(event, system, history, ctx) -> str` (`harness/engines.py`).
- `mock`: regex rules, demonstrates every piece at $0.
- `fireworks`: OpenAI-compatible chat API with the harness's own capped tool loop.
- `claude_code`: runs `claude -p ... --max-turns 3`. Claude Code reaches the harness tools only via
  `python3 -m harness.agentctl tool ...`, which is the only Bash command it may run, so the same permission gate applies.
  This engine bills your Anthropic account, not Fireworks.
- Antigravity, OpenAI Agents SDK, and others: add a class and register it in `get()`.

## Layout
```
harness/
  config.py       settings + clamped cost limits
  db.py           SQLite: events, outbox, timers, approvals, usage, audit
  budget.py       ledger + pre-call spending check
  permissions.py  allow / ask / deny + shell blocklist
  memory.py       MEMORY.md + short-term history
  tools.py        tool specs, the permission gate, implementations
  engines.py      mock / fireworks / claude_code
  daemon.py       the always-on loop
  agentctl.py     human CLI
permissions.json  edit to change what the agent may do
data/             runtime state (git-ignored): harness.db, memory/, workspace/, STOP
```

Inspired by the architecture of [avbiswas/neural-agent](https://github.com/avbiswas/neural-agent). This is a much smaller re-implementation for teaching.
