"""Find which Fireworks models your key can actually call AND that support tool calls.

A model can appear in /v1/models but still return 404 (not deployed serverless
for your account). This sends ONE tiny request per model:
  - a 1-line prompt, one dummy tool, max_tokens=300
  - no retries; a 404 costs $0
  - every successful call is recorded in the budget ledger
Worst case: ~400 tokens per model, about $0.0004 each.

  python3 -m harness.probe                       # built-in shortlist
  python3 -m harness.probe MODEL_ID [MODEL_ID...] # your own list
"""
import json
import sys
import urllib.error
import urllib.request

from . import budget, config

SHORTLIST = [
    "accounts/fireworks/models/deepseek-v4p1-flash",
    "accounts/fireworks/models/glm-5p3-flash",
    "accounts/fireworks/models/minimax-m3p1-flash",
    "accounts/fireworks/models/qwen3p8-max",
    "accounts/fireworks/models/kimi-k3",
    "accounts/fireworks/models/glm-5p3",
    "accounts/fireworks/models/gpt-oss-120b",
]

TOOL = [{"type": "function", "function": {
    "name": "ping", "description": "Call this tool.",
    "parameters": {"type": "object", "properties": {"msg": {"type": "string"}},
                   "required": ["msg"]}}}]


def call(model: str, effort: str):
    payload = {"model": model, "max_tokens": 300, "temperature": 0, "tools": TOOL,
               "messages": [{"role": "user", "content": "Call the ping tool with msg='hi'."}]}
    if effort:
        payload["reasoning_effort"] = effort
    req = urllib.request.Request(config.FIREWORKS_URL, data=json.dumps(payload).encode(),
                                 method="POST", headers={
                                     "Authorization": f"Bearer {config.FIREWORKS_API_KEY}",
                                     "Content-Type": "application/json",
                                     "User-Agent": "always-on-harness/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return 200, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:200].decode(errors="replace")
    except urllib.error.URLError as e:
        return 0, str(e.reason)


def main():
    if not config.FIREWORKS_API_KEY:
        raise SystemExit("FIREWORKS_API_KEY is not set in .env")
    models = sys.argv[1:] or SHORTLIST
    for m in models:
        if reason := budget.over_budget():
            print("stopping:", reason)
            return
        effort = config.FIREWORKS_REASONING_EFFORT
        code, body = call(m, effort)
        if code == 400 and effort and "reason" in str(body).lower():
            effort = ""                       # model rejects reasoning_effort
            code, body = call(m, effort)
        if code != 200:
            print(f"  NO   {m}  -> HTTP {code}")
            continue
        u = body.get("usage") or {}
        cost = budget.record(None, "probe", m, int(u.get("prompt_tokens") or 0),
                             int(u.get("completion_tokens") or 0))
        msg = (body.get("choices") or [{}])[0].get("message") or {}
        tools_ok = bool(msg.get("tool_calls"))
        print(f"  {'YES' if tools_ok else 'TEXT'}  {m}  tool_call={tools_ok}  "
              f"reasoning_effort={'low' if effort else 'EMPTY'}  "
              f"tokens={u.get('prompt_tokens')}/{u.get('completion_tokens')}  ~${cost:.5f}")
    print("\nUse a YES model. If it says reasoning_effort=EMPTY, set FIREWORKS_REASONING_EFFORT= in .env")


if __name__ == "__main__":
    main()
