"""Cost ledger + hard spending stop.

check_before_call() runs BEFORE every model request. It estimates the worst
case cost of the request (prompt + max output tokens) and refuses if that
would cross the lifetime budget, the daily budget, or the daily call count.
The ledger lives in SQLite, so restarting the daemon does not reset it.
"""
from . import config, db


class BudgetExceeded(Exception):
    pass


def cost(prompt_tokens: int, completion_tokens: int) -> float:
    return (prompt_tokens * config.PRICE_IN_PER_M
            + completion_tokens * config.PRICE_OUT_PER_M) / 1_000_000


def spent_total() -> float:
    return db.one("SELECT COALESCE(SUM(cost_usd),0) s FROM usage")["s"]


def spent_today() -> float:
    return db.one("SELECT COALESCE(SUM(cost_usd),0) s FROM usage WHERE ts LIKE ?",
                  (db.today() + "%",))["s"]


def calls_today() -> int:
    return db.one("SELECT COUNT(*) n FROM usage WHERE ts LIKE ?", (db.today() + "%",))["n"]


def check_before_call(est_prompt_tokens: int, max_out: int | None = None) -> None:
    est = cost(est_prompt_tokens, max_out if max_out is not None else config.MAX_OUTPUT_TOKENS)
    total, today, n = spent_total(), spent_today(), calls_today()
    if total + est > config.BUDGET_USD:
        raise BudgetExceeded(
            f"lifetime budget ${config.BUDGET_USD:.2f} reached (spent ${total:.4f})")
    if today + est > config.DAILY_BUDGET_USD:
        raise BudgetExceeded(
            f"daily budget ${config.DAILY_BUDGET_USD:.2f} reached (spent today ${today:.4f})")
    if n >= config.MAX_LLM_CALLS_PER_DAY:
        raise BudgetExceeded(f"daily call cap {config.MAX_LLM_CALLS_PER_DAY} reached")


def record(event_id, engine: str, model: str, prompt_tokens: int,
           completion_tokens: int, cost_usd: float | None = None) -> float:
    c = cost(prompt_tokens, completion_tokens) if cost_usd is None else float(cost_usd)
    db.x("INSERT INTO usage(ts, event_id, engine, model, prompt_tokens, completion_tokens, cost_usd)"
         " VALUES(?,?,?,?,?,?,?)",
         (db.iso(), event_id, engine, model, prompt_tokens, completion_tokens, c))
    return c


def status() -> dict:
    return {
        "spent_total_usd": round(spent_total(), 5),
        "budget_usd": config.BUDGET_USD,
        "spent_today_usd": round(spent_today(), 5),
        "daily_budget_usd": config.DAILY_BUDGET_USD,
        "calls_today": calls_today(),
        "max_calls_per_day": config.MAX_LLM_CALLS_PER_DAY,
        "max_llm_calls_per_event": config.MAX_LLM_CALLS_PER_EVENT,
        "max_output_tokens": config.MAX_OUTPUT_TOKENS,
        "price_in_out_per_M": (config.PRICE_IN_PER_M, config.PRICE_OUT_PER_M),
    }


def over_budget() -> str | None:
    try:
        check_before_call(0, 0)
        return None
    except BudgetExceeded as e:
        return str(e)
