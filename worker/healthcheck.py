#!/usr/bin/env python3
"""Docker healthcheck: worker heartbeat має бути свіжим."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.health import WORKER_HEARTBEAT_MAX_AGE, heartbeat_age_seconds  # noqa: E402


async def main() -> int:
    age = await heartbeat_age_seconds("worker")
    if age is None or age > WORKER_HEARTBEAT_MAX_AGE:
        print(f"unhealthy age={age}", file=sys.stderr)
        return 1
    print(f"ok age={int(age)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
