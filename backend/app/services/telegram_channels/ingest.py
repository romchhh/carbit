from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timezone import as_kyiv, now_kyiv
from app.models.models import Listing, SearchQuery, Source, User
from app.schemas.schemas import ListingOut, PaginatedListings, SearchFilters
from app.services.auto_ria.mapper import sort_listings
from app.services.listings.serialize import listing_to_out
from app.services.listings.upsert import upsert_listing
from app.services.parser.filter_groups import parse_search_filters
from app.services.parser.linking import link_listing_to_search
from app.services.parser.settings import get_parser_settings
from app.services.notifications.freshness import monitor_telegram_window_hours
from app.services.search.brand_model_keywords import (
    collect_brand_keyword_variants,
    collect_model_keyword_variants,
    filter_sql_search_tokens,
)
from app.services.telegram_channels.mapper import (
    car_listing_to_listing_out,
    listing_out_matches_filters,
    telegram_listing_id,
    telegram_text_is_non_listing,
)

logger = logging.getLogger(__name__)

# Ширший за generic SQL — Telegram ILIKE по title/description/raw.
TELEGRAM_SQL_BRAND_TOKEN_LIMIT = 18
TELEGRAM_SQL_MODEL_TOKEN_LIMIT = 16


def telegram_found_after_cutoff(
    searches: list[SearchQuery],
    *,
    max_hours: int,
) -> datetime:
    """Для cron: лише оголошення з found_at новіші за last_checked_at групи."""
    if not searches:
        return now_kyiv() - timedelta(hours=max(1, max_hours))

    if any(search.last_checked_at is None for search in searches):
        return now_kyiv() - timedelta(hours=max(1, max_hours))

    return min(as_kyiv(search.last_checked_at) for search in searches if search.last_checked_at)


def mark_searches_checked(searches: list[SearchQuery]) -> None:
    """Оновлює last_checked_at після успішного проходу групи (watermark для TG)."""
    checked_at = now_kyiv()
    for search in searches:
        search.last_checked_at = checked_at


def _save_photo_refs_from_car(car_listing) -> str:
    """Зберігає refs для lazy download; повертає listing_id."""
    from app.services.telegram_channels.bootstrap import ensure_parser_path

    ensure_parser_path()
    from parser.channel_media_store import ChannelMediaStore

    listing_id = telegram_listing_id(car_listing.channel, car_listing.message_id)
    ids = list(car_listing.group_message_ids or []) or [car_listing.message_id]
    ChannelMediaStore().save_photo_refs(listing_id, car_listing.channel, ids)
    return listing_id


async def ingest_telegram_listing(
    db: AsyncSession,
    car_listing,
    *,
    notify: bool = True,
    link_searches: bool = True,
    parser_service=None,
) -> tuple[ListingOut, int, int, bool]:
    """Upsert telegram listing and optionally link to matching active searches.

    Returns (item, new_links, notifications, matched_any_search).
    Якщо передано parser_service — одне фото завантажується до сповіщень у Telegram.
    """
    if telegram_text_is_non_listing(getattr(car_listing, "raw_text", "") or ""):
        logger.debug(
            "Skip telegram ingest: non-listing post (search/sold/promo), channel=%s msg=%s",
            getattr(car_listing, "channel", ""),
            getattr(car_listing, "message_id", ""),
        )
        placeholder = car_listing_to_listing_out(car_listing)
        return placeholder, 0, 0, False

    from app.services.telegram_channels.freshness import (
        TELEGRAM_LISTING_MAX_AGE_DAYS,
        telegram_listing_is_fresh,
    )

    posted = getattr(car_listing, "posted_at", None)
    if posted is not None and not telegram_listing_is_fresh(posted):
        logger.debug(
            "Skip telegram ingest: older than %s days, channel=%s msg=%s",
            TELEGRAM_LISTING_MAX_AGE_DAYS,
            getattr(car_listing, "channel", ""),
            getattr(car_listing, "message_id", ""),
        )
        placeholder = car_listing_to_listing_out(car_listing)
        return placeholder, 0, 0, False

    item = car_listing_to_listing_out(car_listing)
    _save_photo_refs_from_car(car_listing)
    listing = await upsert_listing(db, item)

    if parser_service is not None:
        from app.services.telegram_channels.lazy_photos import attach_photos_to_listing

        urls = await attach_photos_to_listing(
            db,
            parser_service,
            listing.id,
            max_photos=1,
        )
        if urls:
            item = listing_to_out(listing)
    elif not (listing.images or []):
        from app.services.telegram_channels.lazy_photos import enqueue_listing_photos

        enqueue_listing_photos(listing.id, priority=0)

    if not link_searches:
        return item, 0, 0, False

    parser_settings = await get_parser_settings()
    if not parser_settings.get("notify_telegram", True):
        notify = False
    max_hours = monitor_telegram_window_hours(
        parser_settings.get("notification_max_published_hours", 6)
    )

    searches = await db.scalars(select(SearchQuery).where(SearchQuery.is_active.is_(True)))
    new_total = 0
    notifications = 0
    matched_any = False
    users_cache: dict[str, User | None] = {}

    for search in searches.all():
        filters = parse_search_filters(search.filters)
        sources = filters.sources
        if sources and "telegram" not in [s.lower() for s in sources]:
            continue
        if not listing_out_matches_filters(item, filters):
            continue

        matched_any = True
        if search.user_id not in users_cache:
            users_cache[search.user_id] = await db.get(User, search.user_id)
        user = users_cache[search.user_id]
        before_new = search.new_count or 0
        is_new, sent = await link_listing_to_search(
            db,
            search=search,
            listing_id=listing.id,
            notify=notify,
            user=user,
            max_notification_hours=max_hours,
            live_published_at=getattr(item, "published_at", None),
            live_refreshed_at=getattr(item, "refreshed_at", None),
        )
        if (search.new_count or 0) > before_new:
            new_total += 1
        if sent:
            notifications += 1

    return item, new_total, notifications, matched_any


def _telegram_sql_prefilters(filters: SearchFilters, *, found_after: datetime | None = None):
    """Грубі SQL-предикати — менше рядків тягнемо в Python."""
    clauses = [Listing.source == Source.telegram]

    if found_after is not None:
        clauses.append(Listing.found_at > as_kyiv(found_after))

    # Жорстке вікно: не показуємо TG-пости поза строком зберігання.
    from app.services.telegram_channels.freshness import telegram_published_cutoff

    clauses.append(Listing.published_at >= telegram_published_cutoff())

    brand = (filters.brand or "").strip()
    model_str = (filters.model or "").strip()
    if brand:
        brand_variants = filter_sql_search_tokens(
            collect_brand_keyword_variants(brand),
            limit=TELEGRAM_SQL_BRAND_TOKEN_LIMIT,
        )
        brand_clauses = []
        for variant in brand_variants:
            like = f"%{variant}%"
            brand_clauses.extend(
                [
                    Listing.brand.ilike(like),
                    Listing.title.ilike(like),
                    Listing.description.ilike(like),
                ]
            )
        # Якщо модель унікально ідентифікує бренд (Discovery → Land Rover),
        # старі listings можуть мати brand="Discovery" — додаємо перевірку в brand clause.
        if model_str:
            from app.services.search.brand_model_keywords import (
                _allows_distinctive_model_without_brand,
                collect_model_keyword_variants,
            )
            if _allows_distinctive_model_without_brand(brand, model_str):
                model_v = filter_sql_search_tokens(
                    collect_model_keyword_variants(brand, model_str),
                    limit=TELEGRAM_SQL_MODEL_TOKEN_LIMIT,
                )
                for mv in model_v:
                    like = f"%{mv}%"
                    # description обовʼязково: при mis-parse brand=BMW title може не
                    # містити Countryman, а body — так.
                    brand_clauses.extend(
                        [
                            Listing.brand.ilike(like),
                            Listing.title.ilike(like),
                            Listing.description.ilike(like),
                            Listing.model.ilike(like),
                        ]
                    )
        if brand_clauses:
            clauses.append(or_(*brand_clauses))

    model = model_str  # використовуємо вже оголошений model_str
    if model:
        from app.core.text import norm_text as _norm_text
        from app.services.search.brand_model_keywords import _SQL_SKIP_TOKENS

        model_variants = filter_sql_search_tokens(
            collect_model_keyword_variants(filters.brand or "", model),
            limit=TELEGRAM_SQL_MODEL_TOKEN_LIMIT,
        )
        core = model_str.strip()
        core_n = _norm_text(core)
        if core_n and core_n not in {_norm_text(v) for v in model_variants}:
            if len(core_n) >= 2 and core_n not in _SQL_SKIP_TOKENS:
                model_variants = (core,) + model_variants
        if not model_variants:
            model_variants = (model,)
        model_clauses = []
        for variant in model_variants:
            like = f"%{variant}%"
            model_clauses.extend(
                [
                    Listing.model.ilike(like),
                    Listing.title.ilike(like),
                    Listing.description.ilike(like),
                ]
            )
        if model_clauses:
            clauses.append(or_(*model_clauses))

    if filters.year_from or filters.year_to:
        clauses.append(Listing.year > 0)
        from app.services.search.category import effective_year_bounds

        year_from, year_to = effective_year_bounds(filters.year_from, filters.year_to)
        if year_from is not None:
            clauses.append(Listing.year >= year_from)
        if year_to is not None:
            clauses.append(Listing.year <= year_to)

    if filters.mileage_from:
        clauses.append(
            or_(Listing.mileage == 0, Listing.mileage >= filters.mileage_from)
        )
    if filters.mileage_to:
        clauses.append(
            or_(Listing.mileage == 0, Listing.mileage <= filters.mileage_to)
        )

    return and_(*clauses)


async def _telegram_listings_matching_filters(
    db: AsyncSession,
    filters: SearchFilters,
    *,
    found_after: datetime | None,
    scan_limit: int,
) -> list[ListingOut]:
    order_col = Listing.found_at.desc() if found_after is not None else Listing.published_at.desc()
    rows = await db.scalars(
        select(Listing)
        .where(_telegram_sql_prefilters(filters, found_after=found_after))
        .order_by(order_col)
        .limit(scan_limit)
    )
    matched: list[ListingOut] = []

    to_enqueue: list[str] = []
    for listing in rows.all():
        item = listing_to_out(listing)
        if listing_out_matches_filters(item, filters):
            matched.append(item)
            if not item.images:
                to_enqueue.append(listing.id)

    from app.services.listings.duplicates import dedupe_telegram_posts_in_pool

    deduped = dedupe_telegram_posts_in_pool(matched)

    # Proactively enqueue photo downloads so they are ready by the time user sees results
    if to_enqueue:
        try:
            from app.services.telegram_channels.lazy_photos import enqueue_listing_photos

            for lid in to_enqueue[:60]:
                enqueue_listing_photos(lid, priority=1, force=True)
        except Exception:
            logger.exception("Failed to enqueue TG photos during search")

    return deduped


async def search_telegram_listings(
    db: AsyncSession,
    filters: SearchFilters,
    *,
    page: int = 1,
    per_page: int = 20,
    sort_by: str = "newest",
    max_scan: int = 3000,
    keyword_refresh: bool = False,
    found_after: datetime | None = None,
) -> PaginatedListings:
    """Telegram з БД. keyword_refresh=False для live-пошуку (без Telethon)."""
    from app.services.search.brand_model_keywords import normalize_search_filters

    filters = normalize_search_filters(filters)
    if keyword_refresh:
        try:
            from app.services.telegram_channels.keyword_refresh import (
                KEYWORD_WAIT_SECONDS,
                refresh_telegram_by_keywords,
            )

            await refresh_telegram_by_keywords(
                filters,
                wait_seconds=KEYWORD_WAIT_SECONDS,
                include_history_scan=bool(
                    (filters.brand or "").strip() or (filters.model or "").strip()
                ),
                wait_for_history_scan=False,
            )
        except Exception:
            logger.exception("Telegram keyword refresh failed")

    scan_limit = max_scan if found_after is None else min(max_scan, 3000)

    matched = await _telegram_listings_matching_filters(
        db,
        filters,
        found_after=found_after,
        scan_limit=scan_limit,
    )

    if keyword_refresh:
        from app.services.telegram_channels.keyword_refresh import (
            THIN_RESULT_RETRY_THRESHOLD,
            enqueue_telegram_deep_refresh,
        )

        thin = len(matched) < THIN_RESULT_RETRY_THRESHOLD
        if thin and ((filters.brand or "").strip() or (filters.model or "").strip()):
            try:
                asyncio.create_task(enqueue_telegram_deep_refresh(filters))
            except Exception:
                logger.exception("Failed to schedule Telegram deep refresh")

    matched = sort_listings(matched, sort_by)
    # Лістинги з фото — вище (не порушуючи основне сортування)
    matched = [m for m in matched if m.images] + [m for m in matched if not m.images]
    total = len(matched)
    start = (page - 1) * per_page
    page_items = matched[start : start + per_page]
    pages = (total + per_page - 1) // per_page if total else 0

    return PaginatedListings(
        items=page_items,
        total=total,
        page=page,
        per_page=per_page,
        pages=pages,
    )
