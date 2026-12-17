"""Авто-гігієна черги Telegram: stale unsent + «важкі» blocked backlog + gap heal."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import and_, exists, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.redis import get_redis
from app.core.timezone import now_kyiv
from app.models.models import (
    Listing,
    Notification,
    NotificationType,
    SearchListing,
    SearchQuery,
    User,
)
from app.services.notifications.service import TELEGRAM_GIVE_UP_ATTEMPTS

logger = logging.getLogger(__name__)

STALE_UNSENT_HOURS = 12
HEAVY_UNSENT_MIN = 500
HYGIENE_COOLDOWN_SECONDS = 3600
GAP_HEAL_HOURS = 24
GAP_HEAL_LIMIT = 80
GAP_ALERT_THRESHOLD = 25
_HYGIENE_LOCK_KEY = "monitor:telegram_queue_hygiene"
_GAP_ALERT_CD_KEY = "monitor:alert_cd:monitor_tg_gap"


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


async def count_monitor_telegram_gaps(
    db: AsyncSession,
    *,
    hours: int = GAP_HEAL_HOURS,
) -> int:
    """Активні лінки у вікні без sent/abandoned listing_match (connected users)."""
    since = now_kyiv() - timedelta(hours=max(1, hours))
    sent_exists = (
        select(Notification.id)
        .where(
            Notification.user_id == User.id,
            Notification.search_id == SearchListing.search_id,
            Notification.listing_id == SearchListing.listing_id,
            Notification.type == NotificationType.listing_match,
            Notification.sent_telegram.is_(True),
        )
        .limit(1)
    )
    abandoned_flag = Notification.payload["telegram_abandoned"].as_boolean()
    abandoned_exists = (
        select(Notification.id)
        .where(
            Notification.user_id == User.id,
            Notification.search_id == SearchListing.search_id,
            Notification.listing_id == SearchListing.listing_id,
            Notification.type == NotificationType.listing_match,
            abandoned_flag.is_(True),
        )
        .limit(1)
    )
    return int(
        await db.scalar(
            select(func.count())
            .select_from(SearchListing)
            .join(SearchQuery, SearchQuery.id == SearchListing.search_id)
            .join(User, User.id == SearchQuery.user_id)
            .join(Listing, Listing.id == SearchListing.listing_id)
            .where(
                SearchQuery.is_active.is_(True),
                User.telegram_connected.is_(True),
                User.telegram_id.isnot(None),
                or_(
                    SearchListing.first_seen_at >= since,
                    and_(
                        Listing.published_at >= since,
                        SearchListing.first_seen_at
                        >= now_kyiv() - timedelta(days=14),
                    ),
                ),
                ~exists(sent_exists),
                ~exists(abandoned_exists),
            )
        )
        or 0
    )


async def heal_monitor_telegram_gaps(
    db: AsyncSession,
    *,
    hours: int | None = None,
    limit: int = GAP_HEAL_LIMIT,
) -> dict:
    """Створює відсутні listing_match для gap (не лише is_new) і доганяє TG."""
    from app.services.notifications.freshness import (
        is_listing_fresh_for_monitor,
        monitor_telegram_window_hours,
    )
    from app.services.notifications.service import (
        create_listing_notification,
        deliver_pending_monitor_telegram,
        monitor_telegram_delivery_done,
    )
    from app.services.parser.filter_groups import listing_matches_search_query
    from app.services.parser.settings import get_parser_settings

    settings = await get_parser_settings()
    window = monitor_telegram_window_hours(
        settings.get("notification_max_published_hours", 6)
    )
    hours = int(hours if hours is not None else max(1, round(window)))
    since = now_kyiv() - timedelta(hours=max(1, hours))
    sent_exists = (
        select(Notification.id)
        .where(
            Notification.user_id == User.id,
            Notification.search_id == SearchListing.search_id,
            Notification.listing_id == SearchListing.listing_id,
            Notification.type == NotificationType.listing_match,
            Notification.sent_telegram.is_(True),
        )
        .limit(1)
    )
    abandoned_flag = Notification.payload["telegram_abandoned"].as_boolean()
    abandoned_exists = (
        select(Notification.id)
        .where(
            Notification.user_id == User.id,
            Notification.search_id == SearchListing.search_id,
            Notification.listing_id == SearchListing.listing_id,
            Notification.type == NotificationType.listing_match,
            abandoned_flag.is_(True),
        )
        .limit(1)
    )
    stmt = (
        select(SearchListing, SearchQuery, User, Listing)
        .join(SearchQuery, SearchQuery.id == SearchListing.search_id)
        .join(User, User.id == SearchQuery.user_id)
        .join(Listing, Listing.id == SearchListing.listing_id)
        .where(
            SearchQuery.is_active.is_(True),
            User.telegram_connected.is_(True),
            User.telegram_id.isnot(None),
            or_(
                SearchListing.first_seen_at >= since,
                and_(
                    Listing.published_at >= since,
                    SearchListing.first_seen_at >= now_kyiv() - timedelta(days=14),
                ),
            ),
            ~exists(sent_exists),
            ~exists(abandoned_exists),
        )
        .order_by(SearchListing.first_seen_at.desc())
        .limit(max(1, limit))
    )
    rows = list((await db.execute(stmt)).all())
    created = 0
    skipped = 0
    for sl, search, user, listing in rows:
        latest = await db.scalar(
            select(Notification)
            .where(
                Notification.user_id == user.id,
                Notification.search_id == search.id,
                Notification.listing_id == listing.id,
                Notification.type == NotificationType.listing_match,
            )
            .order_by(Notification.created_at.desc())
            .limit(1)
        )
        if not listing_matches_search_query(listing, search):
            from app.services.notifications.service import (
                abandon_telegram_delivery,
                create_listing_notification as _create,
            )

            if latest is None:
                latest = await _create(
                    db,
                    user,
                    listing,
                    search=search,
                    send_telegram=False,
                    skip_freshness_check=True,
                )
            abandon_telegram_delivery(latest, reason="filter_mismatch")
            sl.is_new = False
            sl.notified_at = now_kyiv()
            skipped += 1
            continue
        if latest and monitor_telegram_delivery_done(latest) and not latest.sent_telegram:
            # Abandoned — не реінжектимо.
            skipped += 1
            continue
        if not is_listing_fresh_for_monitor(
            getattr(listing, "published_at", None),
            max_hours=float(hours),
        ):
            if sl.is_new:
                sl.is_new = False
            skipped += 1
            continue
        if latest and not latest.sent_telegram:
            if not sl.is_new:
                sl.is_new = True
            continue
        if latest and latest.sent_telegram:
            skipped += 1
            continue
        try:
            await create_listing_notification(
                db,
                user,
                listing,
                search=search,
                skip_freshness_check=True,
                max_published_hours=float(hours),
                send_telegram=False,
            )
            created += 1
            if not sl.is_new:
                sl.is_new = True
                search.new_count = (search.new_count or 0) + 1
        except Exception:
            logger.exception(
                "gap heal create failed listing=%s search=%s",
                listing.id,
                search.id,
            )
            skipped += 1

    await db.flush()
    delivered = await deliver_pending_monitor_telegram(
        db, limit=max(limit, 40), persist_each=True
    )
    remaining = await count_monitor_telegram_gaps(db, hours=hours)
    stats = {
        "scanned": len(rows),
        "notifications_created": created,
        "skipped": skipped,
        "delivered": delivered,
        "remaining_gap": remaining,
    }
    if created or delivered or remaining:
        logger.info("Monitor Telegram gap heal: %s", stats)
    if remaining >= GAP_ALERT_THRESHOLD:
        await _alert_monitor_gap(remaining)
    return stats


async def _alert_monitor_gap(remaining: int) -> None:
    try:
        redis = await get_redis()
        if not await redis.setnx_ex(_GAP_ALERT_CD_KEY, HYGIENE_COOLDOWN_SECONDS, "1"):
            return
    except Exception:
        pass
    try:
        from app.services.monitoring.alerts import notify_monitor_admins

        await notify_monitor_admins(
            "🟡 <b>Monitor↔Telegram gap</b>\n"
            f"Залишилось без sent TG у вікні ~{GAP_HEAL_HOURS}h: <b>{remaining}</b>.\n"
            "Healer працює; перевір worker / Bot API."
        )
    except Exception:
        logger.exception("monitor gap alert failed")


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
    gap_heal = await heal_monitor_telegram_gaps(db)
    stats = {
        **abandon_stats,
        "heavy_disconnected": len(heavy),
        "heavy_users": heavy[:10],
        "deliverable_unsent": deliverable,
        "gap_heal": gap_heal,
    }
    if abandon_stats["abandoned"] or heavy or gap_heal.get("notifications_created"):
        logger.warning(
            "Telegram queue hygiene: abandoned=%s heavy=%s deliverable_unsent=%s gap=%s",
            abandon_stats["abandoned"],
            len(heavy),
            deliverable,
            gap_heal,
        )
    return stats
