"""Mock lender services (port 8001). Foundation: health only; LMS/OTP/settlement/etc. routes come later."""

from pathlib import Path

from fastapi import FastAPI

from agentbase.arena.config import get_arena_settings

app = FastAPI(title="mock-lender")


def _count_accounts() -> int:
    path = Path(get_arena_settings().arena_data_dir) / "accounts.jsonl"
    if not path.exists():
        return 0
    with path.open(encoding="utf-8") as fh:
        return sum(1 for line in fh if line.strip())


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "accounts": _count_accounts()}
