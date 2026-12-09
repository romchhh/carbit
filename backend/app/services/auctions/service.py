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
from app.services.auctions.timing import listing_matches_timing, normalize_auction_timing

logger = logging.getLogger(__name__)

_CACHE_TTL_SEC = 45.0
_cache: dict[str, tuple[float, PaginatedListings]] = {}
_inflight: dict[str, asyncio.Task[PaginatedListings]] = {}


def _selected_auctions(filters: AuctionSearchFilters) -> list[str]:
    raw = [str(x).strip().lower() for x in (filters.auctions or []) if str(x).strip()]
    allowed = {"copart", "iaai"}
    out = [x for x in raw if x in allowed]
    # Завжди лише два джерела аукціонів.
    return out or ["copart", "iaai"]


def _makes(filters: AuctionSearchFilters) -> list[str]:
    makes: list[str] = []
    for m in filters.makes or []:
        if m and str(m).strip():
            makes.append(str(m).strip())
    if filters.brand and str(filters.brand).strip():
        b = str(filters.brand).strip()
        if b.upper() not in {x.upper() for x in makes}:
            makes.append(b)
    return makes


def _models(filters: AuctionSearchFilters) -> list[str]:
    models: list[str] = []
    for m in filters.models or []:
        if m and str(m).strip():
            models.append(str(m).strip())
    if filters.model and str(filters.model).strip():
        b = str(filters.model).strip()
        if b.upper() not in {x.upper() for x in models}:
            models.append(b)
    return models


def _damage_lists(filters: AuctionSearchFilters) -> tuple[list[str], list[str]]:
    from app.services.auctions.damage import normalize_damage_code

    include = [
        c
        for c in (normalize_damage_code(str(x)) for x in (filters.damages or []))
        if c
    ]
    exclude = [
        c
        for c in (normalize_damage_code(str(x)) for x in (filters.exclude_damages or []))
        if c
    ]
    # Dedup, preserve order
    def _uniq(items: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for x in items:
            if x not in seen:
                seen.add(x)
                out.append(x)
        return out

    include = _uniq(include)
    exclude = _uniq([x for x in exclude if x not in set(include)])
    return include, exclude


def _money_bounds(
    filters: AuctionSearchFilters,
) -> tuple[int | None, int | None, int | None, int | None]:
    return filters.acv_from, filters.acv_to, filters.bid_from, filters.bid_to


def _in_range(value: int | None, lo: int | None, hi: int | None) -> bool:
    if lo is None and hi is None:
        return True
    if value is None:
        return False
    if lo is not None and value < lo:
        return False
    if hi is not None and value > hi:
        return False
    return True


def _listing_acv(listing: ListingOut) -> int | None:
    sd = listing.source_data if isinstance(listing.source_data, dict) else {}
    raw = sd.get("acv")
    try:
        n = int(float(raw)) if raw is not None else 0
    except (TypeError, ValueError):
        n = 0
    return n if n > 0 else None


def _listing_bid(listing: ListingOut) -> int | None:
    sd = listing.source_data if isinstance(listing.source_data, dict) else {}
    if sd.get("price_is_acv"):
        # Ціна = ACV-орієнтир, не ставка.
        for key in ("current_bid", "high_bid"):
            try:
                n = int(float(sd.get(key) or 0))
            except (TypeError, ValueError):
                n = 0
            if n > 0:
                return n
        return None
    try:
        n = int(listing.price or 0)
    except (TypeError, ValueError):
        n = 0
    if n > 0:
        return n
    for key in ("current_bid", "high_bid"):
        try:
            n = int(float(sd.get(key) or 0))
        except (TypeError, ValueError):
            n = 0
        if n > 0:
            return n
    return None


def _listing_passes_money(
    listing: ListingOut,
    *,
    acv_from: int | None,
    acv_to: int | None,
    bid_from: int | None,
    bid_to: int | None,
) -> bool:
    if not _in_range(_listing_acv(listing), acv_from, acv_to):
        return False
    if bid_from is not None or bid_to is not None:
        if not _in_range(_listing_bid(listing), bid_from, bid_to):
            return False
    return True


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


def _listing_passes_damage(
    listing: ListingOut,
    *,
    include: list[str],
    exclude: list[str],
) -> bool:
    if not include and not exclude:
        return True
    from app.services.auctions.damage import lot_matches_damage

    sd = listing.source_data if isinstance(listing.source_data, dict) else {}
    return lot_matches_damage(
        primary=str(sd.get("damage") or "") or None,
        secondary=str(sd.get("secondary_damage") or "") or None,
        loss_type=str(sd.get("loss_type") or "") or None,
        include=include or None,
        exclude=exclude or None,
    )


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
    # Ставка / фаза торгів без Solr-facet — тягнемо більше й пост-фільтруємо.
    timing = normalize_auction_timing(filters.auction_timing)
    need_post = bid_from is not None or bid_to is not None or timing is not None
    page_size = 100 if need_post else per_page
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
    if include or exclude:
        mapped = [
            x
            for x in mapped
            if _listing_passes_damage(x, include=include, exclude=exclude)
        ]
    if acv_from is not None or acv_to is not None or need_post:
        mapped = [
            x
            for x in mapped
            if _listing_passes_money(
                x,
                acv_from=acv_from,
                acv_to=acv_to,
                bid_from=bid_from,
                bid_to=bid_to,
            )
        ]
    if timing is not None:
        mapped = [x for x in mapped if listing_matches_timing(x, timing)]
    if need_post:
        mapped = mapped[:per_page]
        total = len(mapped) if total is None else max(len(mapped), total if not need_post else len(mapped))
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
    # Damage facet у IAAI нестабільний — keyword + пост-фільтр.
    size = 25 if per_page <= 25 else 50
    iaai_keyword = keyword
    if not iaai_keyword and include:
        iaai_keyword = _IAAI_DAMAGE_KEYWORDS.get(include[0], include[0])
    timing = normalize_auction_timing(filters.auction_timing)
    need_post = (
        bool(exclude and not include)
        or bid_from is not None
        or bid_to is not None
        or timing is not None
    )
    fetch_size = 100 if need_post else size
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
    if include or exclude:
        mapped = [
            x
            for x in mapped
            if _listing_passes_damage(x, include=include, exclude=exclude)
        ]
    if acv_from is not None or acv_to is not None or bid_from is not None or bid_to is not None:
        mapped = [
            x
            for x in mapped
            if _listing_passes_money(
                x,
                acv_from=acv_from,
                acv_to=acv_to,
                bid_from=bid_from,
                bid_to=bid_to,
            )
        ]
    if timing is not None:
        mapped = [x for x in mapped if listing_matches_timing(x, timing)]
    if include or exclude or need_post:
        mapped = mapped[:per_page]
        if total is not None:
            total = max(len(mapped), total if not (exclude or need_post) else len(mapped))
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
