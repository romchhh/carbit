#!/usr/bin/env python3
"""Ремонт отруєної черги Telegram-моніторингу + нормалізація parser:settings.

Локально:
  PYTHONPATH=backend:. python backend/scripts/repair_telegram_queue.py
  PYTHONPATH=backend:. python backend/scripts/repair_telegram_queue.py --apply

Docker (VPS):
  docker compose exec -T backend python backend/scripts/repair_telegram_queue.py --apply
"""
from __future__ import annotations

import argparse
import asyncio
import json

from sqlalchemy import text

from app.core.database import AsyncSessionLocal
from app.services.notifications.queue_hygiene import (
    HEAVY_UNSENT_MIN,
    STALE_UNSENT_HOURS,
    count_deliverable_unsent,
    run_telegram_queue_hygiene,
)
from app.services.parser.settings import DEFAULT_SETTINGS, get_parser_settings, save_parser_settings


async def restore_parser_settings(*, dry_run: bool) -> dict:
    current = await get_parser_settings()
    patch = {
        "max_listings_per_group": max(
            int(current.get("max_listings_per_group") or 0),
            int(DEFAULT_SETTINGS["max_listings_per_group"]),
        ),
        "notification_max_published_hours": int(
            DEFAULT_SETTINGS["notification_max_published_hours"]
        ),
        "telegram_history_limit": max(
            int(current.get("telegram_history_limit") or 0),
            int(DEFAULT_SETTINGS["telegram_history_limit"]),
        ),
        "notify_telegram": True,
        "telegram_enabled": True,
    }
    if int(current.get("max_listings_per_group") or 0) > patch["max_listings_per_group"]:
        patch["max_listings_per_group"] = int(current["max_listings_per_group"])
    print("parser:settings before:", json.dumps(current, ensure_ascii=False))
    print("parser:settings patch:", json.dumps(patch, ensure_ascii=False))
    if dry_run:
        return {**current, **patch}
    return await save_parser_settings(patch)


async def run(*, dry_run: bool, older_than_hours: int, min_unsent: int) -> None:
    settings_after = await restore_parser_settings(dry_run=dry_run)
    async with AsyncSessionLocal() as db:
        if dry_run:
            deliverable = await count_deliverable_unsent(db)
            heavy = await db.execute(
                text(
                    """
                    SELECT u.telegram_username, COUNT(*) AS unsent
                    FROM notifications n
                    JOIN users u ON u.id = n.user_id
                    WHERE n.type = 'listing_match'
                      AND n.sent_telegram = false
                      AND u.telegram_connected = true
                      AND u.telegram_id IS NOT NULL
                    GROUP BY u.id, u.telegram_username
                    HAVING COUNT(*) >= :min_unsent
                    ORDER BY COUNT(*) DESC
                    LIMIT 10
                    """
                ),
                {"min_unsent": min_unsent},
            )
            print(
                "dry-run snapshot:",
                json.dumps(
                    {
                        "deliverable_unsent": deliverable,
                        "heavy_users": [
                            {"telegram_username": r.telegram_username, "unsent": int(r.unsent)}
                            for r in heavy
                        ],
                        "older_than_hours": older_than_hours,
                        "min_unsent": min_unsent,
                    },
                    ensure_ascii=False,
                ),
            )
        else:
            stats = await run_telegram_queue_hygiene(
                db,
                force=True,
                older_than_hours=older_than_hours,
                min_unsent=min_unsent,
            )
            await db.commit()
            print("hygiene:", json.dumps(stats, ensure_ascii=False))
    print("parser:settings after:", json.dumps(settings_after, ensure_ascii=False))
    print("mode:", "dry-run" if dry_run else "applied")


def main() -> int:
    parser = argparse.ArgumentParser(description="Repair Telegram monitor queue")
    parser.add_argument("--apply", action="store_true", help="Записати зміни")
    parser.add_argument(
        "--older-than-hours",
        type=int,
        default=STALE_UNSENT_HOURS,
        help="Unsent listing_match старіші за N годин → abandon",
    )
    parser.add_argument(
        "--min-unsent",
        type=int,
        default=HEAVY_UNSENT_MIN,
        help="Вимкнути telegram_connected юзерам із ≥N unsent",
    )
    args = parser.parse_args()
    asyncio.run(
        run(
            dry_run=not args.apply,
            older_than_hours=args.older_than_hours,
            min_unsent=args.min_unsent,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
