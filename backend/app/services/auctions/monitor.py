"""Моніторинг аукціонів США: пошук нових лотів + алерт «торги почались»."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.core.timezone import now_kyiv
from app.models.models import (
    Listing,
    Notification,
    NotificationType,
    SearchListing,
    SearchQuery,
    User,
)
from app.schemas.schemas import AuctionSearchFilters, ListingOut, SearchFilters
from app.services.auctions.damage import lot_matches_damage
from app.services.auctions.service import run_auction_search
from app.services.listings.upsert import upsert_listing
from app.services.parser.filter_groups import parse_search_filters
from app.services.parser.linking import link_listing_to_search

logger = logging.getLogger(__name__)

AUCTION_SOURCES = frozenset({"copart", "iaai"})
# Вікно «торги зараз»: трохи до / після auction_datetime.
BIDDING_WINDOW_BEFORE = timedelta(minutes=20)
BIDDING_WINDOW_AFTER = timedelta(minutes=90)
MONITOR_PER_PAGE = 40
BIDDING_LINK_SCAN_LIMIT = 80


def is_auction_monitor(filters: SearchFilters | dict | None) -> bool:
    parsed = parse_search_filters(filters)
    cat = (parsed.category or "").strip().lower()
    if cat == "usa":
        return True
    auctions = [str(a).strip().lower() for a in (parsed.auctions or []) if str(a).strip()]
    return bool(auctions) and all(a in AUCTION_SOURCES for a in auctions)


def wants_bidding_alerts(filters: SearchFilters) -> bool:
    """За замовчуванням увімкнено для USA; вимкнути лише явним false."""
    if not is_auction_monitor(filters):
        return False
    return filters.notify_bidding_start is not False


def search_filters_to_auction(filters: SearchFilters) -> AuctionSearchFilters:
    makes = list(filters.brands or [])
    if filters.brand and filters.brand not in makes:
        makes = [filters.brand, *makes]
    models = list(filters.models or [])
    if filters.model and filters.model not in models:
        models = [filters.model, *models]
    auctions = [
        str(a).strip().lower()
        for a in (filters.auctions or ["copart", "iaai"])
        if str(a).strip().lower() in AUCTION_SOURCES
    ]
    return AuctionSearchFilters(
        brand=filters.brand,
        makes=makes or None,
        model=filters.model,
        models=models or None,
        year_from=filters.year_from,
        year_to=filters.year_to,
        max_odometer_miles=filters.max_odometer_miles,
        keyword=filters.keyword,
        damages=filters.damages,
        exclude_damages=filters.exclude_damages,
        acv_from=filters.acv_from or filters.price_from,
        acv_to=filters.acv_to or filters.price_to,
        bid_from=filters.bid_from,
        bid_to=filters.bid_to,
        auctions=auctions or ["copart", "iaai"],
    )


def _parse_auction_datetime(raw: Any) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def listing_auction_datetime(listing: Listing | ListingOut) -> datetime | None:
    sd = getattr(listing, "source_data", None)
    if not isinstance(sd, dict):
        return None
    return _parse_auction_datetime(sd.get("auction_datetime"))


def is_bidding_window(dt: datetime | None, *, now: datetime | None = None) -> bool:
    if dt is None:
        return False
    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    return (dt - BIDDING_WINDOW_BEFORE) <= now_dt <= (dt + BIDDING_WINDOW_AFTER)


def auction_monitor_sources(filters: SearchFilters) -> list[str]:
    raw = [
        str(a).strip().lower()
        for a in (filters.auctions or ["copart", "iaai"])
        if str(a).strip().lower() in AUCTION_SOURCES
    ]
    return raw or ["copart", "iaai"]


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(str(value).replace(",", "").replace("$", "").strip()))
    except (TypeError, ValueError):
        return None


def listing_matches_auction_monitor(item: ListingOut, filters: SearchFilters) -> bool:
    """Матч після live auction search (і для лінкування з БД)."""
    src = (item.source or "").strip().lower()
    allowed = set(auction_monitor_sources(filters))
    if src not in allowed:
        return False

    brands = [b.lower() for b in (filters.brands or []) if b]
    if filters.brand:
        brands.append(filters.brand.lower())
    brands = list(dict.fromkeys(brands))
    if brands:
        hay = f"{item.brand} {item.title}".lower()
        if not any(b in hay for b in brands):
            return False

    models = [m.lower() for m in (filters.models or []) if m]
    if filters.model:
        models.append(filters.model.lower())
    models = list(dict.fromkeys(models))
    if models:
        hay = f"{item.model} {item.title}".lower()
        if not any(m in hay for m in models):
            return False

    if filters.year_from and item.year and item.year < filters.year_from:
        return False
    if filters.year_to and item.year and item.year > filters.year_to:
        return False

    sd = item.source_data if isinstance(item.source_data, dict) else {}
    miles_n = _as_int(sd.get("odometer_miles"))
    if filters.max_odometer_miles and miles_n is not None and miles_n > filters.max_odometer_miles:
        return False

    bid_n = _as_int(sd.get("current_bid") if sd.get("current_bid") not in (None, "", 0) else sd.get("high_bid"))
    if filters.bid_from and bid_n is not None and bid_n < filters.bid_from:
        return False
    if filters.bid_to and bid_n is not None and bid_n > filters.bid_to:
        return False

    acv_n = _as_int(sd.get("acv"))
    acv_from = filters.acv_from or filters.price_from
    acv_to = filters.acv_to or filters.price_to
    if acv_from and acv_n is not None and acv_n < acv_from:
        return False
    if acv_to and acv_n is not None and acv_n > acv_to:
        return False

    primary = sd.get("damage")
    secondary = sd.get("secondary_damage")
    if not lot_matches_damage(
        primary=str(primary) if primary else None,
        secondary=str(secondary) if secondary else None,
        include=filters.damages,
        exclude=filters.exclude_damages,
    ):
        return False

    keyword = (filters.keyword or "").strip().lower()
    if keyword:
        blob = " ".join(
            [
                item.title or "",
                item.brand or "",
                item.model or "",
                str(sd.get("lot_number") or ""),
                str(sd.get("stock_number") or ""),
                item.vin or "",
                str(sd.get("vin_masked") or ""),
            ]
        ).lower()
        if keyword not in blob:
            return False

    return True


async def process_auction_monitor_group(
    db: AsyncSession,
    searches: list[SearchQuery],
    *,
    notify: bool,
    log: list[str],
) -> tuple[int, int, int]:
    """Fetch Copart/IAAI for a group of identical USA monitors."""
    if not searches:
        return 0, 0, 0

    # Exact-групи мають однакові фільтри; беремо перший + union auctions на всяк випадок.
    base = parse_search_filters(searches[0].filters)
    auction_union: set[str] = set()
    for search in searches:
        auction_union.update(auction_monitor_sources(parse_search_filters(search.filters)))
    fetch_filters = base.model_copy(
        update={"auctions": sorted(auction_union) or ["copart", "iaai"]}
    )
    auction_filters = search_filters_to_auction(fetch_filters)
    label = ", ".join(auction_filters.auctions or [])
    log.append(f"  · Аукціони США: {label}")

    try:
        page = await run_auction_search(auction_filters, page=1, per_page=MONITOR_PER_PAGE)
    except Exception as exc:
        log.append(f"  ✗ Auction search: {exc}")
        logger.exception("Auction monitor search failed")
        return 0, 0, 0

    items = list(page.items or [])
    log.append(f"  ✓ Auction API: {len(items)} лотів (total≈{page.total})")

    upserted: list[tuple[ListingOut, Listing]] = []
    for item in items:
        try:
            listing = await upsert_listing(db, item)
            upserted.append((item, listing))
        except Exception as exc:
            logger.warning("Auction upsert failed id=%s: %s", item.id, exc)

    new_total = 0
    notifications = 0
    users_cache: dict[str, User | None] = {}
    # Кеш фільтрів на search — без повторного validate.
    filters_cache = {s.id: parse_search_filters(s.filters) for s in searches}

    for item, listing in upserted:
        for search in searches:
            search_filters = filters_cache[search.id]
            if not listing_matches_auction_monitor(item, search_filters):
                continue
            if search.user_id not in users_cache:
                users_cache[search.user_id] = await db.get(User, search.user_id)
            user = users_cache[search.user_id]

            before_new = search.new_count or 0
            linked_new, sent = await link_listing_to_search(
                db,
                search=search,
                listing_id=listing.id,
                notify=notify,
                user=user,
                max_notification_hours=None,
                mark_as_new=True,
                live_published_at=None,  # не бампати published_at з discover-now
            )
            if (search.new_count or 0) > before_new:
                new_total += 1
            elif linked_new and not notify:
                new_total += 1
            if sent and user:
                notifications += 1
            search.last_checked_at = now_kyiv()

    bidding_sent = await deliver_auction_bidding_alerts(
        db,
        searches=searches,
        notify=notify,
        log=log,
    )
    notifications += bidding_sent
    return len(upserted), new_total, notifications


async def _get_bidding_notification(
    db: AsyncSession,
    *,
    user_id: str,
    search_id: str,
    listing_id: str,
) -> Notification | None:
    return await db.scalar(
        select(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.search_id == search_id,
            Notification.listing_id == listing_id,
            Notification.type == NotificationType.auction_bidding_start,
        )
        .order_by(Notification.created_at.desc())
        .limit(1)
    )


async def deliver_auction_bidding_alerts(
    db: AsyncSession,
    *,
    searches: list[SearchQuery] | None = None,
    notify: bool = True,
    log: list[str] | None = None,
    limit: int = 40,
) -> int:
    """Шле в Telegram посилання на лот, коли торги в активному вікні."""
    if not notify:
        return 0

    from app.services.notifications.service import telegram_delivery_abandoned
    from app.services.parser.settings import get_parser_settings

    settings = await get_parser_settings()
    if not settings.get("notify_telegram", True):
        return 0

    if searches is not None:
        rows = [s for s in searches if s.is_active]
    else:
        # Швидкий відбір: JSON category=usa або auctions у фільтрах.
        rows = list((await db.scalars(select(SearchQuery).where(SearchQuery.is_active.is_(True)))).all())
        rows = [
            s
            for s in rows
            if isinstance(s.filters, dict)
            and (
                str(s.filters.get("category") or "").lower() == "usa"
                or bool(s.filters.get("auctions"))
                or bool(s.filters.get("notify_bidding_start"))
            )
        ]

    targets = [s for s in rows if wants_bidding_alerts(parse_search_filters(s.filters))]
    if not targets:
        return 0

    sent = 0
    now = datetime.now(timezone.utc)
    users_cache: dict[str, User | None] = {}

    for search in targets:
        if search.user_id not in users_cache:
            users_cache[search.user_id] = await db.get(User, search.user_id)
        user = users_cache[search.user_id]
        if not user or not (user.telegram_connected and user.telegram_id):
            continue

        links = list(
            (
                await db.scalars(
                    select(SearchListing)
                    .options(selectinload(SearchListing.listing))
                    .where(SearchListing.search_id == search.id)
                    .order_by(SearchListing.first_seen_at.desc())
                    .limit(BIDDING_LINK_SCAN_LIMIT)
                )
            ).all()
        )
        for sl in links:
            if sent >= limit:
                return sent
            listing = sl.listing
            if listing is None:
                listing = await db.get(Listing, sl.listing_id)
            if not listing:
                continue
            src = listing.source.value if hasattr(listing.source, "value") else str(listing.source)
            if src not in AUCTION_SOURCES:
                continue
            dt = listing_auction_datetime(listing)
            if not is_bidding_window(dt, now=now):
                continue

            existing = await _get_bidding_notification(
                db,
                user_id=user.id,
                search_id=search.id,
                listing_id=listing.id,
            )
            if existing and existing.sent_telegram:
                continue
            if existing and telegram_delivery_abandoned(existing):
                continue

            ok = await _send_bidding_start_notification(
                db,
                user=user,
                search=search,
                listing=listing,
                auction_dt=dt,
                existing=existing,
            )
            if ok:
                sent += 1
                if log is not None:
                    log.append(f"  · Торги: {listing.id}")

    return sent


async def _send_bidding_start_notification(
    db: AsyncSession,
    *,
    user: User,
    search: SearchQuery,
    listing: Listing,
    auction_dt: datetime | None,
    existing: Notification | None = None,
) -> bool:
    from app.services.currency import format_display_price
    from app.services.notifications.service import (
        abandon_telegram_delivery,
        note_telegram_delivery_failure,
    )
    from app.services.parser.filter_groups import search_monitor_display_name
    from app.services.telegram.client import (
        SOURCE_LABELS,
        TelegramPermanentError,
        TelegramRateLimit,
        TelegramTransientError,
        telegram_client,
    )
    from app.services.telegram.media_urls import filter_existing_image_urls

    source = listing.source.value if hasattr(listing.source, "value") else str(listing.source)
    price_label = format_display_price(listing.price, listing.currency, "USD")
    auction_url = (listing.url or "").strip()
    images = filter_existing_image_urls(listing.images)[:1]

    when_label = ""
    if auction_dt is not None:
        try:
            when_label = auction_dt.astimezone(timezone.utc).strftime("%d.%m %H:%M UTC")
        except Exception:
            when_label = ""

    if existing is None:
        notification = Notification(
            user_id=user.id,
            type=NotificationType.auction_bidding_start,
            title=f"Торги: {listing.title}",
            body=f"Торги почались · {price_label}" + (f" · {when_label}" if when_label else ""),
            listing_id=listing.id,
            search_id=search.id,
            payload={
                "kind": "auction_bidding_start",
                "price": listing.price,
                "display_price": price_label,
                "source": source,
                "source_label": SOURCE_LABELS.get(source, source.upper()),
                "url": auction_url,
                "auction_datetime": auction_dt.isoformat() if auction_dt else None,
            },
        )
        db.add(notification)
        await db.flush()
    else:
        notification = existing

    listing_data = {
        "title": listing.title,
        "year": listing.year,
        "mileage": listing.mileage,
        "price": listing.price,
        "currency": listing.currency,
        "display_price": price_label,
        "preferred_currency": "USD",
        "region": listing.region,
        "fuel": listing.fuel,
        "transmission": listing.transmission,
        "description": listing.description,
        "images": images,
        "published_at": listing.published_at.isoformat() if listing.published_at else None,
        "source": source,
        "source_label": SOURCE_LABELS.get(source, source.upper()),
        "url": auction_url,
    }
    search_name = search_monitor_display_name(search)

    try:
        result = await telegram_client.send_listing_card(
            user.telegram_id,
            listing_data,
            search_name,
            search_id=search.id,
            listing_id=listing.id,
            alert_line="Торги почались — відкрийте лот і ставте ставку",
            alert_emoji="🔥",
            primary_button_text="🔗 Відкрити торги",
            primary_url=auction_url or None,
            secondary_source_label="У Carbit",
        )
    except TelegramPermanentError as exc:
        abandon_telegram_delivery(notification, reason=f"permanent:{exc}")
        if user.telegram_connected:
            user.telegram_connected = False
        await db.flush()
        return False
    except (TelegramRateLimit, TelegramTransientError) as exc:
        note_telegram_delivery_failure(notification)
        logger.warning("Bidding alert transient user=%s: %s", user.id, exc)
        await db.flush()
        return False
    except Exception as exc:
        note_telegram_delivery_failure(notification)
        logger.warning("Bidding alert failed user=%s: %s", user.id, exc)
        await db.flush()
        return False

    if result:
        notification.sent_telegram = True
        flag_modified(notification, "payload")
        await db.flush()
        await asyncio.sleep(1.05)
        return True

    note_telegram_delivery_failure(notification)
    await db.flush()
    return False


async def run_auction_bidding_pass(db: AsyncSession, *, log: list[str] | None = None) -> int:
    """Окремий швидкий прохід лише для алертів торгів (без повторного auction search)."""
    return await deliver_auction_bidding_alerts(db, searches=None, notify=True, log=log)
