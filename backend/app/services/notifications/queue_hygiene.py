"""Авто-гігієна черги Telegram: stale unsent + «важкі» blocked backlog."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.redis import get_redis
from app.core.timezone import now_kyiv
from app.models.models import Notification, NotificationType, SearchListing, User
from app.services.notifications.service import TELEGRAM_GIVE_UP_ATTEMPTS

logger = logging.getLogger(__name__)

STALE_UNSENT_HOURS = 12
HEAVY_UNSENT_MIN = 500
HYGIENE_COOLDOWN_SECONDS = 3600
_HYGIENE_LOCK_KEY = "monitor:telegram_queue_hygiene"


async def _claim_hygiene_slot(*, force: bool = False) -> bool:
    if force:
        return True
    try:
        redis = await get_redis()
        return bool(await redis.setnx_ex(_HYGIENE_LOCK_KEY, HYGIENE_COOLDOWN_SECONDS, "1"))
    except Exception:
        logger.debug("telegram queue hygiene lock failed", exc_info=True)
        return True


async def abandon_stale_unsent_notifications(
    db: AsyncSession,
    *,
    older_than_hours: int = STALE_UNSENT_HOURS,
    limit: int = 5000,
) -> dict:
    """Знімає з черги старі unsent listing_match, щоб не глушити Bot API."""
    cutoff = now_kyiv() - timedelta(hours=max(1, older_than_hours))
    rows = (
        await db.scalars(
            select(Notification)
            .where(
                Notification.type == NotificationType.listing_match,
                Notification.sent_telegram.is_(False),
                Notification.created_at < cutoff,
            )
            .order_by(Notification.created_at.asc())
            .limit(max(1, limit))
        )
    ).all()

    abandoned = 0
    search_ids: set[str] = set()
    listing_ids: set[str] = set()
    for note in rows:
        payload = dict(note.payload or {})
        if payload.get("telegram_abandoned") and int(
            payload.get("telegram_attempts") or 0
        ) >= TELEGRAM_GIVE_UP_ATTEMPTS:
            continue
        payload["telegram_abandoned"] = True
        payload["telegram_abandon_reason"] = f"stale_unsent>{older_than_hours}h"
        payload["telegram_attempts"] = max(
            int(payload.get("telegram_attempts") or 0),
            TELEGRAM_GIVE_UP_ATTEMPTS,
        )
        note.payload = payload
        flag_modified(note, "payload")
        abandoned += 1
        if note.search_id:
            search_ids.add(str(note.search_id))
        if note.listing_id:
            listing_ids.add(str(note.listing_id))

    cleared_new = 0
    if search_ids and listing_ids:
        result = await db.execute(
            update(SearchListing)
            .where(
                SearchListing.search_id.in_(list(search_ids)),
                SearchListing.listing_id.in_(list(listing_ids)),
                SearchListing.is_new.is_(True),
            )
            .values(is_new=False, notified_at=now_kyiv())
        )
        cleared_new = int(getattr(result, "rowcount", 0) or 0)

    return {
        "scanned": len(rows),
        "abandoned": abandoned,
        "cleared_is_new": cleared_new,
    }


async def disconnect_heavy_unsent_users(
    db: AsyncSession,
    *,
    min_unsent: int = HEAVY_UNSENT_MIN,
) -> list[dict]:
    """Вимикає telegram_connected у юзерів із гігантським unsent (ймовірний block)."""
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
    result = await db.execute(sql, {"min_unsent": max(1, min_unsent)})
    heavy = [
        {
            "id": str(row.id),
            "telegram_username": row.telegram_username,
            "telegram_id": str(row.telegram_id) if row.telegram_id is not None else None,
            "unsent": int(row.unsent),
        }
        for row in result
    ]
    if not heavy:
        return []
    await db.execute(
        update(User)
        .where(User.id.in_([row["id"] for row in heavy]))
        .values(telegram_connected=False)
    )
    return heavy


async def count_deliverable_unsent(db: AsyncSession) -> int:
    """Unsent listing_match у connected-юзерів (груба оцінка отруєності черги)."""
    return int(
        await db.scalar(
            select(func.count())
            .select_from(Notification)
            .join(User, User.id == Notification.user_id)
            .where(
                Notification.type == NotificationType.listing_match,
                Notification.sent_telegram.is_(False),
                User.telegram_connected.is_(True),
                User.telegram_id.isnot(None),
            )
        )
        or 0
    )


async def run_telegram_queue_hygiene(
    db: AsyncSession,
    *,
    force: bool = False,
    older_than_hours: int = STALE_UNSENT_HOURS,
    min_unsent: int = HEAVY_UNSENT_MIN,
) -> dict | None:
    """Періодичний ремонт черги. None — пропуск через cooldown."""
    if not await _claim_hygiene_slot(force=force):
        return None

    abandon_stats = await abandon_stale_unsent_notifications(
        db,
        older_than_hours=older_than_hours,
    )
    heavy = await disconnect_heavy_unsent_users(db, min_unsent=min_unsent)
    deliverable = await count_deliverable_unsent(db)
    stats = {
        **abandon_stats,
        "heavy_disconnected": len(heavy),
        "heavy_users": heavy[:10],
        "deliverable_unsent": deliverable,
    }
    if abandon_stats["abandoned"] or heavy:
        logger.warning(
            "Telegram queue hygiene: abandoned=%s heavy=%s deliverable_unsent=%s",
            abandon_stats["abandoned"],
            len(heavy),
            deliverable,
        )
    return stats
