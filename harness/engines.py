"""Pluggable "brains". The harness does not care which one runs:

  mock        - regex rules, no network, $0. Use it to demo the plumbing.
  fireworks   - any Fireworks model via the OpenAI-compatible chat API,
                with our own small tool loop (hard-capped).
  claude_code - shells out to the `claude` CLI (Claude Code). Harness tools are
                reached through `python3 -m harness.agentctl tool ...`.
                Billed to your Anthropic account, not Fireworks.

To add another SDK (Antigravity, OpenAI Agents, ...), write a class with
`run(event, system, history, ctx) -> str` and register it in get().
"""
import json
import re
import subprocess
import urllib.error
import urllib.request

from . import budget, config, memory, tools


class EngineError(Exception):
    pass


# ------------------------------------------------------------------ mock
class MockEngine:
    name = "mock"

    def run(self, event, system, history, ctx) -> str:
        t = event["text"].strip()
        if event["source"] == "timer":
            return f"[mock] Reminder fired: {t}"
        if m := re.match(r"remember (?:that )?(.+)", t, re.I):
            return "[mock] " + tools.execute("memory_write", {"note": m.group(1)}, ctx)
        if m := re.match(r"remind me in (\d+(?:\.\d+)?) ?min(?:ute)?s? (?:to )?(.+)", t, re.I):
            return "[mock] " + tools.execute(
                "create_timer", {"prompt": m.group(2), "in_minutes": float(m.group(1))}, ctx)
        if m := re.match(r"every (\d+) ?min(?:ute)?s? (.+)", t, re.I):
            return "[mock] " + tools.execute(
                "create_timer", {"prompt": m.group(2), "every_minutes": int(m.group(1))}, ctx)
        if m := re.match(r"run:\s*(.+)", t, re.I):
            return "[mock] " + tools.execute("run_shell", {"command": m.group(1)}, ctx)
        if m := re.match(r"write ([\w./-]+):\s*(.+)", t, re.I | re.S):
            return "[mock] " + tools.execute(
                "write_file", {"path": m.group(1), "content": m.group(2)}, ctx)
        if t.lower() in ("timers", "list timers"):
            return "[mock] " + tools.execute("list_timers", {}, ctx)
        if "what do you remember" in t.lower():
            return "[mock] " + memory.for_prompt()
        return (f"[mock] got: {t!r}. Try: 'remember X', 'remind me in 1 minute to X', "
                "'every 10 minutes X', 'run: ls', 'write notes.txt: hi', 'timers', "
                "'what do you remember'.")


# ------------------------------------------------------------- fireworks
class FireworksEngine:
    name = "fireworks"

    def __init__(self):
        if not config.FIREWORKS_API_KEY:
            raise SystemExit("FIREWORKS_API_KEY is not set (put it in .env)")

    def _post(self, payload: dict) -> dict:
        body = json.dumps(payload).encode()
        req = urllib.request.Request(config.FIREWORKS_URL, data=body, method="POST", headers={
            "Authorization": f"Bearer {config.FIREWORKS_API_KEY}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "always-on-harness/0.1",
        })
        try:  # NO automatic retries, on purpose: retries are how bills explode
            with urllib.request.urlopen(req, timeout=config.HTTP_TIMEOUT) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise EngineError(f"HTTP {e.code}: {e.read()[:300]!r}") from None
        except urllib.error.URLError as e:
            raise EngineError(f"network error: {e.reason}") from None

    def run(self, event, system, history, ctx) -> str:
        messages = [{"role": "system", "content": system}, *history,
                    {"role": "user", "content": f"[{event['source']}] {event['text']}"}]
        seen: set[tuple] = set()
        for i in range(config.MAX_LLM_CALLS_PER_EVENT):
            last = i == config.MAX_LLM_CALLS_PER_EVENT - 1
            payload = {"model": config.FIREWORKS_MODEL, "messages": messages,
                       "max_tokens": config.MAX_OUTPUT_TOKENS, "temperature": 0.2}
            if config.FIREWORKS_REASONING_EFFORT:
                payload["reasoning_effort"] = config.FIREWORKS_REASONING_EFFORT
            if config.MAX_TOOL_CALLS_PER_EVENT > 0:
                payload["tools"] = tools.SPECS     # tool calls on the final round are ignored
            size = len(json.dumps(payload))
            if size > config.MAX_REQUEST_CHARS:
                raise EngineError(f"request too large ({size} chars) - refusing to send")
            budget.check_before_call(size // 3)  # pessimistic: ~3 chars per token

            resp = self._post(payload)
            u = resp.get("usage") or {}
            budget.record(event["id"], self.name, config.FIREWORKS_MODEL,
                          int(u.get("prompt_tokens") or size // 3),
                          int(u.get("completion_tokens") or config.MAX_OUTPUT_TOKENS))

            msg = (resp.get("choices") or [{}])[0].get("message") or {}
            calls = msg.get("tool_calls") or []
            text = (msg.get("content") or "").strip()
            if not calls or last:
                if text:
                    return text
                done = [m["content"][:200] for m in messages if m.get("role") == "tool"]
                return "Done. " + " | ".join(done) if done else "(no reply)"

            messages.append({"role": "assistant", "content": msg.get("content") or "",
                             "tool_calls": calls})
            for c in calls:
                fn = c.get("function") or {}
                name, raw = fn.get("name", ""), fn.get("arguments") or "{}"
                sig = (name, raw)
                if sig in seen:
                    result = "ERROR: identical call already made. Do not repeat; answer now."
                else:
                    seen.add(sig)
                    try:
                        args = json.loads(raw) if isinstance(raw, str) else raw
                    except json.JSONDecodeError:
                        args = None
                    result = tools.execute(name, args, ctx)
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                 "content": result})
        return "(stopped: model-call limit for this message reached)"


# ----------------------------------------------------------- claude code
class ClaudeCodeEngine:
    name = "claude_code"

    def run(self, event, system, history, ctx) -> str:
        budget.check_before_call(0)
        hist = "\n".join(f"{m['role']}: {m['content']}" for m in history) or "(none)"
        prompt = (
            f"{system}\n\nRecent conversation:\n{hist}\n\n"
            "To use harness tools, run via Bash exactly:\n"
            f"  python3 -m harness.agentctl tool <name> '<json args>' --event {event['id']}\n"
            f"Tool names: {', '.join(tools.TOOL_NAMES)}.\n\n"
            f"New message [{event['source']}]: {event['text']}")
        cmd = [config.CLAUDE_BIN, "-p", prompt, "--output-format", "json",
               "--max-turns", str(config.CLAUDE_MAX_TURNS), "--model", config.CLAUDE_MODEL,
               "--allowedTools", "Bash(python3 -m harness.agentctl tool:*)"]
        try:
            r = subprocess.run(cmd, cwd=config.ROOT, capture_output=True, text=True, timeout=300)
            data = json.loads(r.stdout)
        except (subprocess.TimeoutExpired, json.JSONDecodeError, FileNotFoundError) as e:
            raise EngineError(f"claude CLI failed: {e}") from None
        u = data.get("usage") or {}
        budget.record(event["id"], self.name, config.CLAUDE_MODEL,
                      int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0),
                      cost_usd=float(data.get("total_cost_usd") or 0))
        return str(data.get("result") or "(no reply)")


def get(name: str):
    return {"mock": MockEngine, "fireworks": FireworksEngine,
            "claude_code": ClaudeCodeEngine}[name]()
