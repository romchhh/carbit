"""Live-пошук лотів на Copart / IAAI — швидко, як multi-source UA-пошук."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
from typing import Any

from app.schemas.schemas import (
    AuctionSearchFilters,
    ListingOut,
    PaginatedListings,
    SourceStatusOut,
)
from app.services.auctions import copart as copart_mod
from app.services.auctions import iaai as iaai_mod
from app.services.auctions.mapper import copart_lot_to_listing, iaai_lot_to_listing
from app.services.auctions.match import (
    _damage_lists,
    _makes,
    _models,
    _selected_auctions,
    listing_matches_auction_filters,
    needs_expanded_fetch,
)
from app.services.auctions.timing import normalize_auction_timing

logger = logging.getLogger(__name__)

_CACHE_TTL_SEC = 45.0
_cache: dict[str, tuple[float, PaginatedListings]] = {}
_inflight: dict[str, asyncio.Task[PaginatedListings]] = {}


def _money_bounds(
    filters: AuctionSearchFilters,
) -> tuple[int | None, int | None, int | None, int | None]:
    return filters.acv_from, filters.acv_to, filters.bid_from, filters.bid_to


def _apply_strict_filters(
    mapped: list[ListingOut],
    filters: AuctionSearchFilters,
) -> list[ListingOut]:
    """Фінальний гейт: жоден критерій не покладається лише на відповідь API."""
    return [x for x in mapped if listing_matches_auction_filters(x, filters)]


def _cache_key(filters: AuctionSearchFilters, page: int, per_page: int) -> str:
    include, exclude = _damage_lists(filters)
    acv_from, acv_to, bid_from, bid_to = _money_bounds(filters)
    payload = {
        "brand": filters.brand,
        "makes": filters.makes,
        "model": filters.model,
        "models": filters.models,
        "year_from": filters.year_from,
        "year_to": filters.year_to,
        "max_odometer_miles": filters.max_odometer_miles,
        "keyword": filters.keyword,
        "damages": include,
        "exclude_damages": exclude,
        "acv_from": acv_from,
        "acv_to": acv_to,
        "bid_from": bid_from,
        "bid_to": bid_to,
        "auctions": _selected_auctions(filters),
        "auction_timing": normalize_auction_timing(filters.auction_timing),
        "page": page,
        "per_page": per_page,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _interleave(*groups: list[ListingOut]) -> list[ListingOut]:
    """Як звичайний multi-source: черга з джерел, без домінування одного."""
    queues = [list(g) for g in groups if g]
    out: list[ListingOut] = []
    seen: set[str] = set()
    while queues:
        next_queues: list[list[ListingOut]] = []
        for q in queues:
            item = q.pop(0)
            if item.id not in seen:
                seen.add(item.id)
                out.append(item)
            if q:
                next_queues.append(q)
        queues = next_queues
    return out


_IAAI_DAMAGE_KEYWORDS = {
    "WATER/FLOOD": "Flood",
    "FRONT END": "Front End",
    "REAR END": "Rear End",
    "SIDE": "Side",
    "HAIL": "Hail",
    "BURN": "Burn",
    "ROLLOVER": "Rollover",
    "VANDALISM": "Vandalism",
    "MECHANICAL": "Mechanical",
    "NORMAL WEAR": "Normal Wear",
    "MINOR DENT/SCRATCHES": "Dent",
    "FRAME DAMAGE": "Frame",
    "UNDERCARRIAGE": "Undercarriage",
    "ALL OVER": "All Over",
}


async def _fetch_copart(
    *,
    makes: list[str],
    models: list[str],
    filters: AuctionSearchFilters,
    keyword: str | None,
    include: list[str],
    exclude: list[str],
    acv_from: int | None,
    acv_to: int | None,
    bid_from: int | None,
    bid_to: int | None,
    page: int,
    per_page: int,
) -> tuple[list[ListingOut], int | None, str | None]:
    # API-фільтри + завжди повний пост-матч (марка/рік/милі/ACV/ставка/damage/timing).
    expand = needs_expanded_fetch(filters)
    page_size = 100 if expand else per_page
    lots, total, err = await copart_mod.search_lots(
        makes=makes or None,
        models=models or None,
        year_from=filters.year_from,
        year_to=filters.year_to,
        max_odometer=filters.max_odometer_miles,
        keyword=keyword,
        damages=include or None,
        exclude_damages=exclude or None,
        acv_from=acv_from,
        acv_to=acv_to,
        page=page - 1,
        page_size=page_size,
    )
    mapped = [x for x in (copart_lot_to_listing(lot) for lot in lots) if x]
    mapped = _apply_strict_filters(mapped, filters)
    if expand:
        mapped = mapped[:per_page]
        total = len(mapped)
    return mapped, total, err


async def _fetch_iaai(
    *,
    makes: list[str],
    models: list[str],
    filters: AuctionSearchFilters,
    keyword: str | None,
    include: list[str],
    exclude: list[str],
    acv_from: int | None,
    acv_to: int | None,
    bid_from: int | None,
    bid_to: int | None,
    page: int,
    per_page: int,
) -> tuple[list[ListingOut], int | None, str | None]:
    # Без detail-сторінок: search HTML уже дає фото/пробіг/ACV (~2–3с разом з Copart).
    # Damage facet у IAAI нестабільний — keyword + повний пост-фільтр.
    size = 25 if per_page <= 25 else 50
    iaai_keyword = keyword
    if not iaai_keyword and include:
        iaai_keyword = _IAAI_DAMAGE_KEYWORDS.get(include[0], include[0])
    expand = needs_expanded_fetch(filters) or bool(include or exclude)
    fetch_size = 100 if expand else size
    lots, total, err = await iaai_mod.search_lots(
        makes=makes or None,
        models=models or None,
        year_from=filters.year_from,
        year_to=filters.year_to,
        max_odometer=filters.max_odometer_miles,
        keyword=iaai_keyword,
        acv_from=acv_from,
        acv_to=acv_to,
        bid_from=bid_from,
        bid_to=bid_to,
        page=page,
        page_size=fetch_size,
        fetch_details=0,
    )
    mapped = [x for x in (iaai_lot_to_listing(lot) for lot in lots) if x]
    mapped = _apply_strict_filters(mapped, filters)
    if expand:
        mapped = mapped[:per_page]
        total = len(mapped)
    return mapped, total, err


async def _run_uncached(
    filters: AuctionSearchFilters,
    *,
    page: int,
    per_page: int,
) -> PaginatedListings:
    selected = _selected_auctions(filters)
    makes = _makes(filters)
    models = _models(filters)
    keyword = (filters.keyword or "").strip() or None
    include, exclude = _damage_lists(filters)
    acv_from, acv_to, bid_from, bid_to = _money_bounds(filters)

    sources: list[SourceStatusOut] = []
    buckets: dict[str, list[ListingOut]] = {}
    market_total = 0
    partial = False

    tasks: dict[str, asyncio.Task[Any]] = {}
    if "copart" in selected:
        tasks["copart"] = asyncio.create_task(
            _fetch_copart(
                makes=makes,
                models=models,
                filters=filters,
                keyword=keyword,
                include=include,
                exclude=exclude,
                acv_from=acv_from,
                acv_to=acv_to,
                bid_from=bid_from,
                bid_to=bid_to,
                page=page,
                per_page=per_page,
            )
        )
    if "iaai" in selected:
        tasks["iaai"] = asyncio.create_task(
            _fetch_iaai(
                makes=makes,
                models=models,
                filters=filters,
                keyword=keyword,
                include=include,
                exclude=exclude,
                acv_from=acv_from,
                acv_to=acv_to,
                bid_from=bid_from,
                bid_to=bid_to,
                page=page,
                per_page=per_page,
            )
        )

    results = await asyncio.gather(*tasks.values(), return_exceptions=True)
    for name, result in zip(tasks.keys(), results):
        if isinstance(result, Exception):
            logger.exception("Auction source %s failed", name)
            sources.append(
                SourceStatusOut(source=name, item_count=0, error=str(result)[:200])
            )
            partial = True
            buckets[name] = []
            continue
        mapped, total, err = result
        if err:
            sources.append(
                SourceStatusOut(source=name, item_count=len(mapped), error=err[:200])
            )
            partial = True
        else:
            sources.append(SourceStatusOut(source=name, item_count=len(mapped)))
        buckets[name] = mapped
        if total is not None:
            market_total += int(total)

    # Стабільний порядок джерел у статусах.
    sources.sort(key=lambda s: 0 if s.source == "copart" else 1)

    items = _interleave(*(buckets.get(name, []) for name in ("copart", "iaai")))
    # Повторний гейт після merge — на випадок розʼїзду між джерелами.
    items = _apply_strict_filters(items, filters)
    page_items = items[:per_page]
    total = market_total if market_total > 0 else len(page_items)
    pages = max(1, math.ceil(total / per_page)) if total else 1

    return PaginatedListings(
        items=page_items,
        total=total,
        page=page,
        per_page=per_page,
        pages=pages,
        sources=sources,
        partial=partial,
        market_total=market_total or None,
    )


async def run_auction_search(
    filters: AuctionSearchFilters,
    *,
    page: int = 1,
    per_page: int = 20,
) -> PaginatedListings:
    page = max(1, int(page))
    per_page = max(1, min(int(per_page), 50))
    key = _cache_key(filters, page, per_page)
    now = time.monotonic()

    cached = _cache.get(key)
    if cached and now < cached[0]:
        data = cached[1].model_copy(deep=True)
        data.from_cache = True
        return data

    pending = _inflight.get(key)
    if pending is not None and not pending.done():
        data = await pending
        return data.model_copy(deep=True)

    task = asyncio.create_task(_run_uncached(filters, page=page, per_page=per_page))
    _inflight[key] = task
    try:
        data = await task
        _cache[key] = (time.monotonic() + _CACHE_TTL_SEC, data)
        # Прибираємо протухлий кеш (обмеження памʼяті).
        if len(_cache) > 64:
            dead = [k for k, (exp, _) in _cache.items() if exp <= time.monotonic()]
            for k in dead:
                _cache.pop(k, None)
        return data
    finally:
        _inflight.pop(key, None)
