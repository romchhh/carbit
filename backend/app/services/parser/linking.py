from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timezone import now_kyiv
from app.models.models import Listing, SearchListing, SearchQuery, User
from app.services.notifications.freshness import is_listing_fresh_for_notification
from app.services.notifications.service import notify_monitor_listing_after_link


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
) -> tuple[bool, bool]:
    """Returns (linked_newly, notification_sent).

    linked_newly — перший раз прив’язали oголошення до пошуку.
    «Нове» / Telegram — лише якщо mark_as_new і дата у вікні max_notification_hours.

    live_published_at: дата з поточного пошуку (бамп), якщо БД має старіший create-date.
    Під час моніторингу (notify=True) не лінкуємо «тихі» старі авто в кабінет без Telegram.
    """
    del publish_immediately  # unused: caller commits

    listing = await db.get(Listing, listing_id)

    # Бамп з live-картки важливіший за застарілий create-date після hydrate.
    if listing and live_published_at is not None:
        try:
            from app.core.timezone import as_kyiv

            live = as_kyiv(live_published_at)
            current = as_kyiv(listing.published_at) if listing.published_at else None
            if current is None or live > current:
                listing.published_at = live
        except Exception:
            pass

    if mark_as_new and max_notification_hours is not None and listing:
        fresh = is_listing_fresh_for_notification(
            listing.published_at,
            max_hours=max_notification_hours,
            allow_none=False,
            # Під час моніторингу «щойно знайшли» = зараз, навіть якщо found_at старий.
            discovered_at=now_kyiv() if notify else (listing.found_at or now_kyiv()),
        )
        if not fresh:
            # Моніторинг уже відфільтрував видачу — не додаємо в кабінет без TG.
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
        # Уже в кабінеті: якщо live-бамп свіжий і TG ще не йшов після нього — доганяємо.
        if not (notify and listing and mark_as_new and max_notification_hours is not None):
            return False, False
        bump_at = live_published_at or listing.published_at
        if not is_listing_fresh_for_notification(
            bump_at,
            max_hours=max_notification_hours,
            allow_none=False,
            discovered_at=now_kyiv(),
        ):
            return False, False
        from app.models.models import Notification, NotificationType
        from sqlalchemy import desc

        latest = await db.scalar(
            select(Notification)
            .where(
                Notification.user_id == search.user_id,
                Notification.search_id == search.id,
                Notification.listing_id == listing_id,
                Notification.type == NotificationType.listing_match,
                Notification.sent_telegram.is_(True),
            )
            .order_by(desc(Notification.created_at))
            .limit(1)
        )
        if latest and bump_at is not None:
            try:
                from app.core.timezone import as_kyiv

                if as_kyiv(latest.created_at) >= as_kyiv(bump_at):
                    return False, False
            except Exception:
                return False, False
        elif latest:
            return False, False

        if not existing.is_new:
            existing.is_new = True
            search.new_count = (search.new_count or 0) + 1
        search.last_checked_at = now_kyiv()
        await db.flush()
        owner = user if user and user.id == search.user_id else await db.get(User, search.user_id)
        sent = False
        if owner:
            sent = await notify_monitor_listing_after_link(
                db,
                owner,
                listing,
                search,
                sl=existing,
            )
        return False, sent

    sl = SearchListing(
        search_id=search.id,
        listing_id=listing_id,
        is_new=mark_as_new,
        first_seen_at=now_kyiv(),
    )
    db.add(sl)
    if mark_as_new:
        search.new_count = (search.new_count or 0) + 1
    search.total_count = (search.total_count or 0) + 1
    search.last_checked_at = now_kyiv()
    await db.flush()

    notification_sent = False
    if mark_as_new and notify:
        owner = user if user and user.id == search.user_id else await db.get(User, search.user_id)
        if owner and listing:
            notification_sent = await notify_monitor_listing_after_link(
                db,
                owner,
                listing,
                search,
                sl=sl,
            )

    return True, notification_sent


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
