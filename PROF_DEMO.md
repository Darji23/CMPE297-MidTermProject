# Live demo cheat sheet (Fireworks, about $0.01–0.02 total)

## Before the professor arrives: fresh start (so the numbers below match)
```bash
cd /Users/abhishekdarji/MyDrive/CMPE297-MidTermProject
```
```bash
rm -rf data
```

## Open 3 terminals (all in the project folder)

**Terminal 1: the always-on agent**
```bash
python3 -m harness.daemon
```

**Terminal 2: the outbox, live (replies, timer fires, approval requests)**
```bash
python3 -m harness.agentctl watch
```

**Terminal 3: chat**
```bash
python3 -m harness.agentctl chat
```

## In the chat (Terminal 3), type one line at a time

Lines starting with `/` are **control commands**. They run locally, are never sent to the model, and cost $0.

| # | Type | What it shows |
|---|---|---|
| 1 | `remember that my CMPE297 midterm demo is on Dec 10` | **Memory**: the agent calls `memory_write` |
| 2 | `what do you know about me?` | Memory is fed back into the prompt |
| 3 | `remind me in 1 minute to drink water` | **Timer**: the reminder arrives by itself about 1 minute later |
| 4 | `create plan.md with 3 bullet points for my demo` | **Permission "ask"**: APPROVAL NEEDED **#1** |
| 5 | `run the command: ls` | Another ask: APPROVAL NEEDED **#2** |
| 6 | `/approvals` | Lists the pending requests #1 and #2 |
| 7 | `/approve 1` | The human approves; the file is written with **no** extra model call |
| 8 | `/deny 2` | The human denies; `ls` never runs |
| 9 | `/memory` | The MEMORY.md file |
| 10 | `/timers` | The timer shows `done`, `fires=1` |
| 11 | `/audit` | Every tool call the agent attempted, with its permission decision |
| 12 | `/budget` | What the demo cost (cents) and all the limits |

Show the approved file (any terminal):
```bash
cat data/workspace/plan.md
```

## Always-on: survives restarts
1. Press Ctrl-C in Terminal 1 (the agent is now down).
2. In chat, type: `are you still there?` (it waits; nothing answers).
3. Restart Terminal 1:
   ```bash
   python3 -m harness.daemon
   ```
   The queued message is answered right away. Memory and timers were kept on disk.

## Kill switch (in chat)
`/pause` → the agent stops doing anything. `/resume` → it continues.

## If something goes wrong
- No reply → type `/budget` and look at the `paused:` line, then `/resume`.
- A model error → nothing is retried, so it costs $0. Check which models work (about $0.002):
  ```bash
  python3 -m harness.probe
  ```
- No internet / no credits → set `ENGINE=mock` in `.env`, restart Terminal 1. Everything works at $0.
  Mock phrases: `remember X`, `remind me in 1 minute to X`, `write plan.md: hello`, `run: ls`.
