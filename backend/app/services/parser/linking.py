from __future__ import annotations

from datetime import datetime

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timezone import as_kyiv, now_kyiv
from app.models.models import Listing, Notification, NotificationType, SearchListing, SearchQuery, User
from app.services.notifications.freshness import (
    is_listing_fresh_for_notification,
    published_within_monitor_horizon,
)
from app.services.notifications.service import (
    MONITOR_LISTING_RENNOTIFY_COOLDOWN,
    notify_monitor_listing_after_link,
)

# AUTO.RIA часто оновлює refreshed_at кілька разів на день (бамп у топі).
# Без cooldown один і той самий лот летить у Telegram знову й знову.
RENNOTIFY_COOLDOWN = MONITOR_LISTING_RENNOTIFY_COOLDOWN


async def link_listing_to_search(
    db: AsyncSession,
    *,
    search: SearchQuery,
    listing_id: str,
    notify: bool,
    user: User | None,
    max_notification_hours: float | None = None,
    mark_as_new: bool = True,
    publish_immediately: bool = False,  # caller commits after the batch
    live_published_at=None,
    live_refreshed_at=None,
) -> tuple[bool, bool]:
    """Returns (linked_newly, notification_ensured).

    Інваріант monitor (notify=True): is_new=True лише якщо є listing_match Notification.
    """
    del publish_immediately  # unused: caller commits

    listing = await db.get(Listing, listing_id)

    # Create-date бережемо: day-bucket / «сьогодні» з live НЕ затирає старішу публікацію.
    # Бамп іде лише в refreshed_at (інакше серпневий лот стає «новим»).
    if listing and live_published_at is not None:
        try:
            live = as_kyiv(live_published_at)
            current = as_kyiv(listing.published_at) if listing.published_at else None
            if current is None:
                listing.published_at = live
            elif live < current:
                listing.published_at = live
        except Exception:
            pass
    if listing and live_refreshed_at is not None:
        try:
            live_r = as_kyiv(live_refreshed_at)
            current_r = as_kyiv(listing.refreshed_at) if listing.refreshed_at else None
            if current_r is None or live_r > current_r:
                listing.refreshed_at = live_r
        except Exception:
            pass

    if mark_as_new and max_notification_hours is not None and listing:
        # Перший notify — лише по create-date в короткому вікні (не бамп).
        if listing.published_at is not None and not published_within_monitor_horizon(
            listing.published_at
        ):
            fresh = False
        elif listing.published_at is not None:
            fresh = is_listing_fresh_for_notification(
                listing.published_at,
                max_hours=max_notification_hours,
                allow_none=False,
            )
        else:
            fresh = is_listing_fresh_for_notification(
                None,
                max_hours=max_notification_hours,
                allow_none=bool(notify),
                discovered_at=now_kyiv() if notify else (listing.found_at or now_kyiv()),
            )
        if not fresh:
            if notify:
                return False, False
            mark_as_new = False

    existing = await db.scalar(
        select(SearchListing).where(
            SearchListing.search_id == search.id,
            SearchListing.listing_id == listing_id,
        )
    )
    if existing:
        return await _maybe_renotify_bump(
            db,
            search=search,
            listing=listing,
            listing_id=listing_id,
            existing=existing,
            notify=notify,
            user=user,
            max_notification_hours=max_notification_hours,
            mark_as_new=mark_as_new,
            live_published_at=live_published_at,
            live_refreshed_at=live_refreshed_at,
        )

    # Спочатку лінкуємо без is_new; піднімаємо лише після Notification.
    want_new = bool(mark_as_new)
    sl = SearchListing(
        search_id=search.id,
        listing_id=listing_id,
        is_new=False,
        first_seen_at=now_kyiv(),
    )
    db.add(sl)
    search.total_count = (search.total_count or 0) + 1
    search.last_checked_at = now_kyiv()
    await db.flush()

    notification_ensured = False
    if want_new and notify:
        owner = user if user and user.id == search.user_id else await db.get(User, search.user_id)
        if owner and listing:
            notification_ensured = await notify_monitor_listing_after_link(
                db,
                owner,
                listing,
                search,
                sl=sl,
            )
        if notification_ensured:
            sl.is_new = True
            search.new_count = (search.new_count or 0) + 1
        # Без Notification — лишаємо is_new=False (немає «тихого» кабінету).
    elif want_new:
        # Seed / без notify: можна is_new без TG лише коли notify=False.
        sl.is_new = True
        search.new_count = (search.new_count or 0) + 1

    await db.flush()
    return True, notification_ensured


def _bump_signal_at(*values) -> object | None:
    """Найсвіжіший явний refreshed_at (не day-bucket published_at)."""
    best = None
    best_dt = None
    for value in values:
        if value is None:
            continue
        try:
            dt = as_kyiv(value)
        except Exception:
            continue
        if best_dt is None or dt > best_dt:
            best_dt = dt
            best = value
    return best


async def _maybe_renotify_bump(
    db: AsyncSession,
    *,
    search: SearchQuery,
    listing: Listing | None,
    listing_id: str,
    existing: SearchListing,
    notify: bool,
    user: User | None,
    max_notification_hours: float | None,
    mark_as_new: bool,
    live_published_at,
    live_refreshed_at=None,
) -> tuple[bool, bool]:
    """Уже в кабінеті: свіжий refreshed_at після first_seen / попереднього TG → Notification.

    Day-bucket published_at («сьогодні») сам по собі не є бампом і не тригерить TG.
    """
    del live_published_at  # create-date не є bump-сигналом

    if not (notify and listing and mark_as_new and max_notification_hours is not None):
        return False, False

    # Серпневий лот + сьогоднішній бамп ≠ «нове авто».
    if not published_within_monitor_horizon(listing.published_at):
        return False, False

    # Лише явний refreshed_at (не day-bucket published_at) — інакше seed/щоденний bucket спамить TG.
    bump_at = _bump_signal_at(
        live_refreshed_at,
        getattr(listing, "refreshed_at", None),
    )
    if bump_at is None:
        return False, False
    if not is_listing_fresh_for_notification(
        bump_at,
        max_hours=max_notification_hours,
        allow_none=False,
    ):
        return False, False

    try:
        bump_dt = as_kyiv(bump_at)
    except Exception:
        return False, False

    # Seed: лот уже в кабінеті без TG — не шлемо, доки бамп не новіший за first_seen.
    first_seen = getattr(existing, "first_seen_at", None)
    if isinstance(first_seen, datetime):
        try:
            if bump_dt <= as_kyiv(first_seen):
                return False, False
        except Exception:
            return False, False


    # Будь-який успішний TG по цьому лоту (не лише цей search) — щоб не дублювати.
    latest = await db.scalar(
        select(Notification)
        .where(
            Notification.user_id == search.user_id,
            Notification.listing_id == listing_id,
            Notification.type == NotificationType.listing_match,
            Notification.sent_telegram.is_(True),
        )
        .order_by(desc(Notification.created_at))
        .limit(1)
    )
    if latest:
        try:
            latest_at = as_kyiv(latest.created_at)
            if latest_at >= bump_dt:
                return False, False
            # Свіжий бамп, але TG уже був недавно — не спамимо.
            if now_kyiv() - latest_at < RENNOTIFY_COOLDOWN:
                return False, False
        except Exception:
            return False, False

    owner = user if user and user.id == search.user_id else await db.get(User, search.user_id)
    if not owner:
        return False, False

    ensured = await notify_monitor_listing_after_link(
        db,
        owner,
        listing,
        search,
        sl=existing,
    )
    if not ensured:
        return False, False

    if not existing.is_new:
        existing.is_new = True
        search.new_count = (search.new_count or 0) + 1
    search.last_checked_at = now_kyiv()
    await db.flush()
    return False, True


async def seed_search_baseline(
    db: AsyncSession,
    search: SearchQuery,
    items: list,
    *,
    limit: int = 40,
) -> int:
    """Прив’язує авто з першого пошуку до моніторингу без позначки «нове».

    Також upsert-ить `alternate_sources`, щоб у БД були дзеркала для іконок джерел.
    """
    from app.schemas.schemas import ListingOut
    from app.services.listings.upsert import upsert_listing_with_mirrors

    linked = 0
    for raw in items[:limit]:
        try:
            data = raw if isinstance(raw, ListingOut) else ListingOut.model_validate(raw)
        except Exception:
            continue
        listing = await upsert_listing_with_mirrors(db, data)
        created, _ = await link_listing_to_search(
            db,
            search=search,
            listing_id=listing.id,
            notify=False,
            user=None,
            mark_as_new=False,
            publish_immediately=False,
        )
        if created:
            linked += 1
    await db.flush()
    return linked
