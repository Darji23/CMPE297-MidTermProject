"""Long-term memory = one markdown file the agent appends to.

Short-term memory = the last few inbox turns, pulled from SQLite (see daemon.py).
Both are size-capped so the prompt (and the bill) can never grow without bound.
"""
from . import config, db

HEADER = "# MEMORY\nDurable facts the agent chose to remember.\n\n"


def read() -> str:
    f = config.MEMORY_FILE
    return f.read_text() if f.exists() else ""


def for_prompt() -> str:
    t = read().replace(HEADER, "").strip()
    if not t:
        return "(empty)"
    return t[-config.MEMORY_PROMPT_CHARS:]


def append(note: str) -> str:
    note = " ".join(str(note).split())[:300]
    if not note:
        return "ERROR: empty note"
    f = config.MEMORY_FILE
    f.parent.mkdir(parents=True, exist_ok=True)
    lines = read().replace(HEADER, "").strip().splitlines()
    if any(note.lower() in ln.lower() for ln in lines):
        return "already remembered"
    lines.append(f"- [{db.today()}] {note}")
    body = "\n".join(lines)
    while len(body) > config.MEMORY_FILE_MAX_CHARS and len(lines) > 1:
        lines.pop(0)                      # forget the oldest line
        body = "\n".join(lines)
    f.write_text(HEADER + body + "\n")
    return f"saved to memory: {note}"


def history_messages(exclude_event_id: int) -> list[dict]:
    rows = db.q("SELECT text, reply FROM events WHERE status='done' AND id<>? "
                "ORDER BY id DESC LIMIT ?", (exclude_event_id, config.HISTORY_TURNS))
    msgs: list[dict] = []
    for r in reversed(rows):
        msgs.append({"role": "user", "content": (r["text"] or "")[:500]})
        msgs.append({"role": "assistant", "content": (r["reply"] or "")[:500]})
    return msgs
