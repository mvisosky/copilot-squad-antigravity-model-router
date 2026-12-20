"""Async-safe JSONL audit logger for Squad routing invocations."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_LOCKS: dict[Path, asyncio.Lock] = {}


def _get_lock(log_path: Path) -> asyncio.Lock:
    resolved = log_path.resolve()
    lock = _LOCKS.get(resolved)
    if lock is None:
        lock = asyncio.Lock()
        _LOCKS[resolved] = lock
    return lock


async def append_audit_record(repo_root: Path, record: dict[str, Any]) -> Path:
    """Append a single JSONL audit record to ``.squad/logs/routing-audit.jsonl``."""
    log_path = repo_root / ".squad" / "logs" / "routing-audit.jsonl"
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **record,
    }
    line = json.dumps(payload, ensure_ascii=False) + "\n"

    lock = _get_lock(log_path)
    async with lock:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)
            fh.flush()
    return log_path
