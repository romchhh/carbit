"""Результати моніторингу = той самий live-пошук, що бачить користувач на дашборді."""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import SearchListing, SearchQuery
from app.schemas.schemas import ListingOut, PaginatedListings, SearchFilters
from app.services.auctions.monitor import is_auction_monitor, search_filters_to_auction
from app.services.parser.filter_groups import parse_search_filters
from app.services.parser.results import get_search_results_from_db

logger = logging.getLogger(__name__)


def _listing_ids(item: ListingOut) -> list[str]:
    ids = [item.id]
    for alt in item.alternate_sources or []:
        if alt.id:
            ids.append(alt.id)
    return ids


async def overlay_monitor_new_flags(
    db: AsyncSession,
    search_id: str,
    items: list[ListingOut],
) -> list[ListingOut]:
    """Накладає is_new з SearchListing на live-картки (включно з дзеркалами)."""
    if not items:
        return items

    ids: list[str] = []
    seen: set[str] = set()
    for item in items:
        for listing_id in _listing_ids(item):
            if listing_id not in seen:
                seen.add(listing_id)
                ids.append(listing_id)

    rows = (
        await db.execute(
            select(SearchListing.listing_id, SearchListing.is_new).where(
                SearchListing.search_id == search_id,
                SearchListing.listing_id.in_(ids),
            )
        )
    ).all()
    flags = {listing_id: bool(is_new) for listing_id, is_new in rows}

    overlaid: list[ListingOut] = []
    for item in items:
        is_new = any(flags.get(listing_id) for listing_id in _listing_ids(item))
        overlaid.append(item.model_copy(update={"is_new": is_new}))
    return overlaid


def _filters_for_live_monitor(raw) -> SearchFilters:
    filters = parse_search_filters(raw)
    # published_within_hours — службове вікно воркера, не фільтр збереженого пошуку.
    if filters.published_within_hours:
        return filters.model_copy(update={"published_within_hours": None})
    return filters


async def get_monitor_results(
    db: AsyncSession,
    search: SearchQuery,
    *,
    user_id: str,
    page: int = 1,
    per_page: int = 20,
    sort_by: str = "newest",
    price_drops_only: bool = False,
) -> PaginatedListings:
    """Картки моніторингу в тому ж наборі і порядку, що й live-пошук за тими ж фільтрами."""
    if price_drops_only:
        return await get_search_results_from_db(
            db,
            search,
            page=page,
            per_page=per_page,
            sort_by=sort_by,
            price_drops_only=True,
        )

    filters = _filters_for_live_monitor(search.filters)

    try:
        if is_auction_monitor(filters):
            from app.services.auctions.service import run_auction_search

            live = await run_auction_search(
                search_filters_to_auction(filters),
                page=page,
                per_page=per_page,
            )
        else:
            from app.services.search.search_endpoint import run_live_search

            live = await run_live_search(
                filters,
                user_id=user_id,
                page=page,
                per_page=per_page,
                sort_by=sort_by or "newest",
                mode="preview",
                skip_rate_limit=True,
            )
        live.items = await overlay_monitor_new_flags(db, search.id, live.items)
        return live
    except HTTPException as exc:
        if exc.status_code < 500:
            raise
        logger.warning(
            "monitor live results failed search=%s status=%s — fallback DB",
            search.id,
            exc.status_code,
        )
    except Exception:
        logger.exception("monitor live results failed search=%s — fallback DB", search.id)

    return await get_search_results_from_db(
        db,
        search,
        page=page,
        per_page=per_page,
        sort_by=sort_by,
        price_drops_only=False,
    )
