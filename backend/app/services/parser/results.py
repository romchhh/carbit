from __future__ import annotations

from datetime import datetime

from app.core.timezone import as_kyiv, now_kyiv

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Listing, Notification, NotificationType, SearchListing, SearchQuery, User
from app.schemas.schemas import ListingOut, PaginatedListings, SearchFilters, SearchQueryOut
from app.services.listings.serialize import listing_to_out
from app.services.parser.filter_groups import filters_group_key, parse_search_filters


def _first_image_url(images: object) -> str | None:
    if not isinstance(images, list):
        return None
    for item in images:
        if isinstance(item, str) and item.strip():
            return item.strip()
    return None


async def preview_images_for_searches(
    db: AsyncSession,
    search_ids: list[str],
) -> dict[str, str]:
    """URL першого фото найновішого оголошення на кожний моніторинг."""
    if not search_ids:
        return {}
    rows = (
        await db.execute(
            select(SearchListing.search_id, Listing.images, Listing.published_at)
            .join(Listing, Listing.id == SearchListing.listing_id)
            .where(SearchListing.search_id.in_(search_ids))
            .order_by(Listing.published_at.desc())
        )
    ).all()
    previews: dict[str, str] = {}
    for search_id, images, _published in rows:
        if search_id in previews:
            continue
        url = _first_image_url(images)
        if url:
            previews[search_id] = url
    return previews


async def price_drop_counts_for_searches(
    db: AsyncSession,
    search_ids: list[str],
) -> dict[str, int]:
    """Скільки авто в моніторингу зі значним зниженням ціни за останні 14 днів."""
    if not search_ids:
        return {}
    from app.services.listings.price_drop import extract_recent_price_drop

    rows = (
        await db.execute(
            select(SearchListing.search_id, Listing)
            .join(Listing, Listing.id == SearchListing.listing_id)
            .where(SearchListing.search_id.in_(search_ids))
        )
    ).all()
    counts = dict.fromkeys(search_ids, 0)
    for search_id, listing in rows:
        if extract_recent_price_drop(listing):
            counts[search_id] = counts.get(search_id, 0) + 1
    return counts


async def search_query_to_out(db: AsyncSession, search: SearchQuery) -> SearchQueryOut:
    previews = await preview_images_for_searches(db, [search.id])
    drops = await price_drop_counts_for_searches(db, [search.id])
    return SearchQueryOut.model_validate(search).model_copy(
        update={
            "preview_image": previews.get(search.id),
            "price_drop_count": drops.get(search.id, 0),
        }
    )


async def search_queries_to_out(
    db: AsyncSession,
    searches: list[SearchQuery],
) -> list[SearchQueryOut]:
    ids = [s.id for s in searches]
    previews = await preview_images_for_searches(db, ids)
    drops = await price_drop_counts_for_searches(db, ids)
    return [
        SearchQueryOut.model_validate(s).model_copy(
            update={
                "preview_image": previews.get(s.id),
                "price_drop_count": drops.get(s.id, 0),
            }
        )
        for s in searches
    ]


def _sort_items(
    items: list[tuple[ListingOut, datetime]],
    sort_by: str,
    *,
    prefer_new: bool = False,
) -> list[ListingOut]:
    from app.services.currency import listing_price_uah

    def new_rank(row: ListingOut) -> int:
        return 0 if prefer_new and row.is_new else 1

    if sort_by == "price_asc":
        ordered = sorted(
            items,
            key=lambda row: (new_rank(row[0]), listing_price_uah(row[0].price, row[0].currency)),
        )
        return [item for item, _ in ordered]
    if sort_by == "price_desc":
        ordered = sorted(
            items,
            key=lambda row: (
                new_rank(row[0]),
                -listing_price_uah(row[0].price, row[0].currency),
            ),
        )
        return [item for item, _ in ordered]
    if sort_by == "year_desc":
        ordered = sorted(items, key=lambda row: (new_rank(row[0]), -row[0].year))
        return [item for item, _ in ordered]
    if sort_by == "mileage_asc":
        ordered = sorted(items, key=lambda row: (new_rank(row[0]), row[0].mileage))
        return [item for item, _ in ordered]
    if sort_by in ("newest", "published_desc"):
        from app.services.listings.sort_dates import listing_sort_date

        ordered = sorted(
            items,
            key=lambda row: (new_rank(row[0]), -listing_sort_date(row[0]).timestamp()),
        )
        return [item for item, _ in ordered]
    if sort_by == "published_asc":
        from app.services.listings.sort_dates import listing_sort_date

        ordered = sorted(
            items,
            key=lambda row: (new_rank(row[0]), listing_sort_date(row[0]).timestamp()),
        )
        return [item for item, _ in ordered]
    if sort_by == "price_drop_desc":
        ordered = sorted(
            items,
            key=lambda row: (
                new_rank(row[0]),
                -(float(row[0].price_drop_percent or 0)),
            ),
        )
        return [item for item, _ in ordered]
    ordered = sorted(items, key=lambda row: (new_rank(row[0]), -row[1].timestamp()))
    return [item for item, _ in ordered]


def _result_matches_saved_model(item: ListingOut, filters: SearchFilters) -> bool:
    """Прив'язані до пошуку оголошення матчились кодом, актуальним на той момент.

    Після виправлень у матчері старі помилкові збіги інакше висіли б у видачі
    вічно, бо збережені результати ніде не перевіряються повторно.
    """
    from app.services.search.brand_model_keywords import text_matches_model_filter
    from app.services.search.filter_multi import effective_brands, effective_models

    models = effective_models(filters)
    if not models:
        return True

    # item.model для OLX проставляється з фільтра, тож підтвердити збіг може
    # лише те, що написав продавець.
    haystack = f"{item.title} {item.description or ''}"
    if not haystack.strip():
        return True
    brands = effective_brands(filters) or [""]
    return any(
        text_matches_model_filter(haystack, model, brand=brand)
        for model in models
        for brand in brands
    )


async def get_search_results_from_db(
    db: AsyncSession,
    search: SearchQuery,
    *,
    page: int = 1,
    per_page: int = 20,
    sort_by: str = "newest",
    new_only: bool = False,
    price_drops_only: bool = False,
) -> PaginatedListings:
    stmt = (
        select(Listing, SearchListing)
        .join(SearchListing, SearchListing.listing_id == Listing.id)
        .where(SearchListing.search_id == search.id)
    )
    if new_only:
        stmt = stmt.where(SearchListing.is_new.is_(True))

    rows = (await db.execute(stmt)).all()
    saved_filters = parse_search_filters(search.filters)
    paired = [
        (
            listing_to_out(listing).model_copy(update={"is_new": bool(sl.is_new)}),
            as_kyiv(listing.published_at),
        )
        for listing, sl in rows
    ]
    paired = [pair for pair in paired if _result_matches_saved_model(pair[0], saved_filters)]
    if price_drops_only:
        from app.services.listings.price_drop import MIN_SIGNIFICANT_PRICE_DROP_PERCENT

        paired = [
            pair
            for pair in paired
            if (pair[0].price_drop_percent or 0) >= MIN_SIGNIFICANT_PRICE_DROP_PERCENT
        ]
    from app.services.listings.duplicates import collapse_listings_with_db_mirrors

    collapsed = await collapse_listings_with_db_mirrors(db, [item for item, _ in paired])
    pub_by_id = {item.id: pub for item, pub in paired}
    sorted_pairs: list[tuple[ListingOut, datetime]] = []
    for item in collapsed:
        pub = pub_by_id.get(item.id)
        if pub is None:
            for alt in item.alternate_sources or []:
                if alt.id and alt.id in pub_by_id:
                    pub = pub_by_id[alt.id]
                    break
        if pub is None:
            pub = as_kyiv(item.published_at)
        sorted_pairs.append((item, pub))
    # Порядок як у live-пошуку: дата/ціна, без підняття «нових» карток угору.
    items = _sort_items(sorted_pairs, sort_by, prefer_new=False)

    total = len(items)
    start = (page - 1) * per_page
    page_items = items[start : start + per_page]
    pages = (total + per_page - 1) // per_page if total else 0

    return PaginatedListings(
        items=page_items,
        total=total,
        page=page,
        per_page=per_page,
        pages=pages,
    )


async def get_cached_preview_results(
    db: AsyncSession,
    filters: SearchFilters,
    *,
    page: int = 1,
    per_page: int = 20,
    sort_by: str = "newest",
) -> PaginatedListings | None:
    from app.services.parser.settings import get_filter_cache, get_parser_settings

    settings = await get_parser_settings()
    cache = await get_filter_cache(filters_group_key(filters))
    if not cache:
        return None

    fetched_at = cache.get("fetched_at")
    if not fetched_at:
        return None

    try:
        fetched = as_kyiv(datetime.fromisoformat(fetched_at))
    except ValueError:
        return None

    age = (now_kyiv() - fetched).total_seconds()
    if age > settings["cache_ttl_seconds"]:
        return None

    listing_ids = cache.get("listing_ids") or []
    if not listing_ids:
        return PaginatedListings(items=[], total=0, page=page, per_page=per_page, pages=0)

    result = await db.scalars(select(Listing).where(Listing.id.in_(listing_ids)))
    listings = {item.id: item for item in result.all()}
    paired = [
        (listing_to_out(listings[lid]), as_kyiv(listings[lid].published_at))
        for lid in listing_ids
        if lid in listings
    ]
    try:
        items = _sort_items(paired, sort_by)
    except Exception:
        items = [item for item, _ in paired]

    # Старий кеш без total ламав «Показати ще» (total == len(ids) ≈ 20).
    # Без збереженого total не використовуємо кеш — йдемо в живий пошук.
    cached_total = cache.get("total")
    if cached_total is None:
        return None

    try:
        total = int(cached_total)
    except (TypeError, ValueError):
        return None
    start = (page - 1) * per_page
    page_items = items[start : start + per_page]
    pages = int(cache["pages"]) if cache.get("pages") is not None else (
        (total + per_page - 1) // per_page if total else 0
    )

    return PaginatedListings(
        items=page_items,
        total=total,
        page=page,
        per_page=per_page,
        pages=pages,
    )


async def mark_search_listings_seen(db: AsyncSession, search: SearchQuery) -> int:
    """Знімає бейдж «нове». Не знімає авто, які ще мають піти / чекають у Telegram."""
    from app.services.notifications.service import (
        monitor_telegram_delivery_done,
        telegram_delivery_abandoned,
    )

    rows = await db.scalars(
        select(SearchListing).where(
            SearchListing.search_id == search.id,
            SearchListing.is_new.is_(True),
        )
    )
    owner = await db.get(User, search.user_id)
    needs_telegram = bool(owner and owner.telegram_connected and owner.telegram_id)
    cleared = 0
    pending = 0
    for row in rows.all():
        if needs_telegram:
            # Не гасимо is_new, поки немає terminal TG (sent або abandoned).
            if row.notified_at is None:
                pending += 1
                continue
            latest = await db.scalar(
                select(Notification)
                .where(
                    Notification.user_id == search.user_id,
                    Notification.search_id == search.id,
                    Notification.listing_id == row.listing_id,
                    Notification.type == NotificationType.listing_match,
                )
                .order_by(desc(Notification.created_at))
                .limit(1)
            )
            if latest and not monitor_telegram_delivery_done(latest):
                pending += 1
                continue
            if latest and telegram_delivery_abandoned(latest):
                row.is_new = False
                cleared += 1
                continue
            if not latest:
                # is_new без Notification — лишаємо для healer
                pending += 1
                continue
        row.is_new = False
        cleared += 1
    search.new_count = pending
    await db.flush()
    return cleared
