#!/usr/bin/env python3
"""Ремонт отруєної черги Telegram-моніторингу + нормалізація parser:settings.

Причини (бекап 2026-12-03):
  - ~36k unsent listing_match у користувачів з telegram_connected (спроби не рахувались /
    permanent block не знімав картки) → бот API 75–99% err, черга глухла для всіх;
  - parser:settings: notification_max_published_hours=1, max_listings_per_group=10.

Локально:
  cd carbit
  PYTHONPATH=backend:. python backend/scripts/repair_telegram_queue.py --dry-run

Docker (VPS):
  docker compose exec -T backend python backend/scripts/repair_telegram_queue.py
  docker compose exec -T backend python backend/scripts/repair_telegram_queue.py --apply
"""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.orm.attributes import flag_modified

from app.core.database import AsyncSessionLocal
from app.core.timezone import now_kyiv
from app.models.models import Notification, NotificationType, SearchListing, User
from app.services.notifications.service import TELEGRAM_GIVE_UP_ATTEMPTS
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
    # Якщо адмін навмисно поставив > default — лишаємо більше для max_listings.
    if int(current.get("max_listings_per_group") or 0) > patch["max_listings_per_group"]:
        patch["max_listings_per_group"] = int(current["max_listings_per_group"])
    print("parser:settings before:", json.dumps(current, ensure_ascii=False))
    print("parser:settings patch:", json.dumps(patch, ensure_ascii=False))
    if dry_run:
        return {**current, **patch}
    return await save_parser_settings(patch)


async def abandon_stale_unsent(
    db,
    *,
    older_than_hours: int,
    dry_run: bool,
) -> dict:
    cutoff = now_kyiv() - timedelta(hours=max(1, older_than_hours))
    rows = (
        await db.scalars(
            select(Notification).where(
                Notification.type == NotificationType.listing_match,
                Notification.sent_telegram.is_(False),
                Notification.created_at < cutoff,
            )
        )
    ).all()

    abandon_payload_touch = 0
    search_ids: set[str] = set()
    listing_ids: set[str] = set()
    for note in rows:
        payload = dict(note.payload or {})
        if payload.get("telegram_abandoned") and int(
            payload.get("telegram_attempts") or 0
        ) >= TELEGRAM_GIVE_UP_ATTEMPTS:
            continue
        abandon_payload_touch += 1
        if note.search_id:
            search_ids.add(note.search_id)
        if note.listing_id:
            listing_ids.add(note.listing_id)
        if dry_run:
            continue
        payload["telegram_abandoned"] = True
        payload["telegram_abandon_reason"] = f"stale_unsent>{older_than_hours}h"
        payload["telegram_attempts"] = max(
            int(payload.get("telegram_attempts") or 0),
            TELEGRAM_GIVE_UP_ATTEMPTS,
        )
        note.payload = payload
        flag_modified(note, "payload")

    cleared_new = 0
    if search_ids and listing_ids:
        match = (
            SearchListing.search_id.in_(list(search_ids)),
            SearchListing.listing_id.in_(list(listing_ids)),
            SearchListing.is_new.is_(True),
        )
        if dry_run:
            cleared_new = int(
                await db.scalar(
                    select(func.count()).select_from(SearchListing).where(*match)
                )
                or 0
            )
        else:
            result = await db.execute(
                update(SearchListing)
                .where(*match)
                .values(is_new=False, notified_at=now_kyiv())
            )
            cleared_new = int(getattr(result, "rowcount", 0) or 0)

    return {
        "stale_unsent_scanned": len(rows),
        "abandoned": abandon_payload_touch,
        "cleared_is_new": cleared_new,
    }


async def disconnect_heavy_backlog_users(
    db,
    *,
    min_unsent: int,
    dry_run: bool,
) -> list[dict]:
    """Юзери з величезним unsent backlog майже напевно blocked/chat not found."""
    sql = text(
        """
        SELECT u.id, u.telegram_username, u.telegram_id, COUNT(*) AS unsent
        FROM notifications n
        JOIN users u ON u.id = n.user_id
        WHERE n.type = 'listing_match'
          AND n.sent_telegram = false
          AND u.telegram_connected = true
          AND u.telegram_id IS NOT NULL
        GROUP BY u.id, u.telegram_username, u.telegram_id
        HAVING COUNT(*) >= :min_unsent
        ORDER BY COUNT(*) DESC
        """
    )
    result = await db.execute(sql, {"min_unsent": min_unsent})
    heavy = [
        {
            "id": row.id,
            "telegram_username": row.telegram_username,
            "telegram_id": row.telegram_id,
            "unsent": int(row.unsent),
        }
        for row in result
    ]
    if dry_run or not heavy:
        return heavy
    ids = [row["id"] for row in heavy]
    await db.execute(
        update(User)
        .where(User.id.in_(ids))
        .values(telegram_connected=False)
    )
    return heavy


async def run(*, dry_run: bool, older_than_hours: int, min_unsent: int) -> None:
    settings_after = await restore_parser_settings(dry_run=dry_run)
    async with AsyncSessionLocal() as db:
        abandon_stats = await abandon_stale_unsent(
            db,
            older_than_hours=older_than_hours,
            dry_run=dry_run,
        )
        heavy = await disconnect_heavy_backlog_users(
            db,
            min_unsent=min_unsent,
            dry_run=dry_run,
        )
        if not dry_run:
            await db.commit()
    print("abandon:", json.dumps(abandon_stats, ensure_ascii=False))
    print("heavy_users_disconnected:", json.dumps(heavy, ensure_ascii=False))
    print("parser:settings after:", json.dumps(settings_after, ensure_ascii=False))
    print("mode:", "dry-run" if dry_run else "applied")


def main() -> int:
    parser = argparse.ArgumentParser(description="Repair Telegram monitor queue")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Записати зміни (без прапорця — лише dry-run)",
    )
    parser.add_argument(
        "--older-than-hours",
        type=int,
        default=12,
        help="Unsent listing_match старіші за N годин → abandon",
    )
    parser.add_argument(
        "--min-unsent",
        type=int,
        default=500,
        help="Вимкнути telegram_connected юзерам із ≥N unsent",
    )
    args = parser.parse_args()
    dry_run = not args.apply
    asyncio.run(
        run(
            dry_run=dry_run,
            older_than_hours=args.older_than_hours,
            min_unsent=args.min_unsent,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
