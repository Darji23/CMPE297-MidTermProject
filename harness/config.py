"""All settings in one place. Values come from .env / environment variables.

Every cost-related limit is CLAMPED to a hard ceiling in code, so a typo in
.env (e.g. BUDGET_USD=50) cannot let the agent burn real money.
"""
import os
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    p = ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


def _f(name: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(os.environ.get(name, default))
    except ValueError:
        v = default
    return max(lo, min(v, hi))


def _i(name: str, default: int, lo: int, hi: int) -> int:
    return int(_f(name, default, lo, hi))


# ---------- paths ----------
DATA_DIR = pathlib.Path(os.environ.get("HARNESS_DATA", ROOT / "data"))
DB_PATH = DATA_DIR / "harness.db"
WORKSPACE = DATA_DIR / "workspace"          # the only folder file/shell tools may touch
MEMORY_FILE = DATA_DIR / "memory" / "MEMORY.md"
STOP_FILE = DATA_DIR / "STOP"               # kill switch: if this file exists the daemon idles
PERMISSIONS_FILE = ROOT / "permissions.json"

# ---------- engine ----------
ENGINE = os.environ.get("ENGINE", "mock")   # mock | fireworks | claude_code

FIREWORKS_API_KEY = os.environ.get("FIREWORKS_API_KEY", "")
FIREWORKS_URL = os.environ.get(
    "FIREWORKS_URL", "https://api.fireworks.ai/inference/v1/chat/completions")
FIREWORKS_MODEL = os.environ.get(
    "FIREWORKS_MODEL", "accounts/fireworks/models/glm-5p3-flash")
# For reasoning models (gpt-oss): low | medium | high. Empty = don't send the field.
FIREWORKS_REASONING_EFFORT = os.environ.get("FIREWORKS_REASONING_EFFORT", "low")
# USD per 1M tokens. Defaults are deliberately pessimistic so the local ledger
# over-estimates spend (safe direction). Set to your model's real price if you like.
PRICE_IN_PER_M = _f("PRICE_IN_PER_M", 0.90, 0.01, 20)
PRICE_OUT_PER_M = _f("PRICE_OUT_PER_M", 0.90, 0.01, 60)

CLAUDE_BIN = os.environ.get("CLAUDE_BIN", "claude")
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "haiku")
CLAUDE_MAX_TURNS = _i("CLAUDE_MAX_TURNS", 3, 1, 5)

# ---------- COST GUARDS (hard ceilings in the 4th argument) ----------
BUDGET_USD = _f("BUDGET_USD", 0.50, 0.0, 2.00)              # lifetime, across restarts
DAILY_BUDGET_USD = _f("DAILY_BUDGET_USD", 0.25, 0.0, 1.00)
MAX_LLM_CALLS_PER_EVENT = _i("MAX_LLM_CALLS_PER_EVENT", 4, 1, 6)
MAX_TOOL_CALLS_PER_EVENT = _i("MAX_TOOL_CALLS_PER_EVENT", 5, 0, 8)
MAX_LLM_CALLS_PER_DAY = _i("MAX_LLM_CALLS_PER_DAY", 150, 1, 400)
MAX_EVENTS_PER_HOUR = _i("MAX_EVENTS_PER_HOUR", 30, 1, 60)
MAX_OUTPUT_TOKENS = _i("MAX_OUTPUT_TOKENS", 400, 64, 1024)
MAX_REQUEST_CHARS = _i("MAX_REQUEST_CHARS", 24000, 2000, 48000)  # ~8k tokens
MAX_CONSECUTIVE_FAILURES = _i("MAX_CONSECUTIVE_FAILURES", 3, 1, 5)
HTTP_TIMEOUT = _i("HTTP_TIMEOUT", 60, 5, 120)

# ---------- timers ----------
MAX_ACTIVE_TIMERS = _i("MAX_ACTIVE_TIMERS", 3, 0, 10)
MIN_TIMER_EVERY_MIN = _i("MIN_TIMER_EVERY_MIN", 10, 1, 1440)
MAX_TIMER_FIRES_PER_DAY = _i("MAX_TIMER_FIRES_PER_DAY", 24, 0, 100)

# ---------- memory / context ----------
MEMORY_PROMPT_CHARS = _i("MEMORY_PROMPT_CHARS", 3000, 0, 8000)
MEMORY_FILE_MAX_CHARS = _i("MEMORY_FILE_MAX_CHARS", 8000, 500, 50000)
HISTORY_TURNS = _i("HISTORY_TURNS", 4, 0, 10)
TOOL_RESULT_MAX_CHARS = 2000

# ---------- misc ----------
POLL_SECONDS = _f("POLL_SECONDS", 2, 0.5, 60)
SHELL_TIMEOUT = _i("SHELL_TIMEOUT", 20, 1, 120)
APPROVAL_TTL_HOURS = _i("APPROVAL_TTL_HOURS", 24, 1, 168)
