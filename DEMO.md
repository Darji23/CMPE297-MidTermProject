# Video / demo script (~10–12 min)

Recording setup: one screen split into 3 terminals (daemon | watch | chat) plus your editor.
macOS screen recording: `Cmd+Shift+5` → Record Entire Screen. Upload to YouTube as *Unlisted* and put the link in the README.

Total Fireworks cost of this script: roughly **$0.02–0.05**.

---

## 1. Intro (1 min)
- "This is a minimal always-on agent harness. The model is swappable; the harness supplies inbox, timers, memory, permissions and outbox."
- Show the diagram in README.md.

## 2. Code walkthrough (3 min)
Open each file briefly:
1. `harness/db.py`: every piece is a table (inbox = `events`, outbox, timers, approvals, usage, audit).
2. `harness/daemon.py`: the loop: STOP check → timers → approvals → rate limit → one inbox event → outbox.
3. `harness/tools.py`: `execute()` is the gate: tool cap → permission → audit → run or park.
4. `permissions.json`: allow / ask / deny.
5. `harness/engines.py`: mock / fireworks / claude_code behind one `run()` interface.
6. `harness/config.py` + `budget.py`: cost guards clamped in code.

## 3. Live demo with the mock engine, $0 (3 min)
`.env`: `ENGINE=mock`
```bash
python3 -m harness.daemon
python3 -m harness.agentctl watch
python3 -m harness.agentctl chat
```
In chat, type:
1. `remember that my CMPE297 demo is on Dec 10` → **memory** (`agentctl memory`)
2. `remind me in 1 minute to stretch` → **timer**; wait ~1 min and watch it fire in the outbox
3. `write hello.txt: hi from the agent` → **permission ask**; outbox shows APPROVAL NEEDED
4. In another terminal: `python3 -m harness.agentctl approve 1` → executed, result in outbox
5. `run: ls` → ask again → `python3 -m harness.agentctl deny 2`
6. `run: sudo ls` → denied at once by the hard shell blocklist; it never reaches the approval queue
7. `python3 -m harness.agentctl audit`: everything the agent tried is logged

## 4. Always on: restart survival (1 min)
- Ctrl-C the daemon, run `python3 -m harness.agentctl say "are you there?"`, restart the daemon → it processes the queued message.
- Memory and timers survive because they live in `data/`.

## 5. Real model: Fireworks (2–3 min)
`.env`: `ENGINE=fireworks`, restart the daemon. In chat:
1. `what do you know about me?` → uses memory from step 3 (1 call)
2. `remind me in 2 minutes to check my email` → model calls `create_timer`
3. `please create notes.md with a 3-line summary of what this harness does` → `write_file` → approve
4. `python3 -m harness.agentctl budget` → show cents spent

## 6. Cost safety demo (1 min)
- Set `BUDGET_USD=0.001` in `.env`, restart, send a message → daemon pauses with "budget guard".
- `agentctl resume` refuses while over budget. Set it back to `0.50` and resume.
- Mention: no retries, timers can't create timers, max 4 model calls per message.

## 7. Wrap-up (30 s)
- How to add another engine (Antigravity / Agents SDK): one class with `run()`.
- How to deploy: `deploy/` (launchd / systemd) or tmux.
