from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime

from app.core.config import settings as app_settings
from app.core.database import AsyncSessionLocal
from app.schemas.schemas import ListingOut, PaginatedListings, SearchFilters
from app.services.auto_ria.client import AutoRiaError
from app.services.auto_ria.mapper import sort_listings
from app.services.car_market.service import fetch_car_market_pool, search_car_market
from app.services.auto_ria_beta.service import fetch_auto_ria_beta_pool, search_auto_ria_beta
from app.services.auto_ria_beta.constants import PAGE_SIZE as AUTO_RIA_BETA_PAGE_SIZE
from app.services.lubeavto.service import fetch_lubeavto_pool, search_lubeavto
from app.services.reono.service import fetch_reono_pool, search_reono
from app.services.imperiya.errors import ImperiyaError
from app.services.imperiya.service import search_imperiya
from app.services.udrive.errors import UdriveError
from app.services.udrive.service import search_udrive
from app.services.olx.errors import OlxError
from app.services.olx.service import _search_olx_body
from app.services.search.concurrency import acquire_olx_slot
from app.services.monitoring.parser_status import (
    is_benign_parser_error,
    is_transient_partial_source_error,
)
from app.services.telegram.admin_alerts import notify_admin_parsing_error
from app.services.telegram_channels.ingest import search_telegram_listings

IMPLEMENTED_SOURCES = {"auto_ria", "olx", "telegram", "imperiya", "udrive", "car_market", "lubeavto", "reono"}
# Бюджет лише на HTTP-сканування після acquire_olx_slot (черга не входить у wait_for).
OLX_SEARCH_TIMEOUT_SECONDS = 12.0
# Моніторинг (published_within_hours) — проксі/HTML часто не вкладаються в live 12s.
MONITOR_OLX_TIMEOUT_SECONDS = 28.0
MONITOR_MARKETPLACE_TIMEOUT_SECONDS = 28.0


def olx_timeout_seconds(filters: SearchFilters | None) -> float:
    if filters and filters.published_within_hours:
        return MONITOR_OLX_TIMEOUT_SECONDS
    return OLX_SEARCH_TIMEOUT_SECONDS


def pool_timeout_seconds(live_timeout: float, filters: SearchFilters | None) -> float:
    """Live лишає короткі таймаути; моніторинг піднімає до бюджету ≥ HTTP-клієнта (~20s)."""
    base = float(live_timeout)
    if filters and filters.published_within_hours:
        return max(base, MONITOR_MARKETPLACE_TIMEOUT_SECONDS)
    return base


# Скільки оголошень тягнути з кожного джерела в спільний пул (режим «Шукати всі»).
SOURCE_POOL_CAP = 2500
TELEGRAM_POOL_CAP = 500
TELEGRAM_MAX_SCAN = 4000
AUTO_RIA_PAGE_SIZE = 50
# Скільки AUTO.RIA ID тягнути в live-пул (/auto/search — лише IDs, без /auto/info).
# Гідратація — лише поточна сторінка в slice_pool.
AUTO_RIA_ID_COLLECT_CAP = 2500
# Live pool збирає лише IDs — для 2500 ID потрібно більше часу на пагінацію search API.
AUTO_RIA_POOL_TIMEOUT_SECONDS = 25.0
IMPERIYA_POOL_TIMEOUT_SECONDS = 12.0
IMPERIYA_PAGE_SIZE = 50
# Не тягнемо 10+ сторінок API в один wait_for(25s) — це головна причина таймаутів.
IMPERIYA_POOL_MAX_PAGES = 3
UDRIVE_POOL_TIMEOUT_SECONDS = 12.0
UDRIVE_PAGE_SIZE = 50
UDRIVE_POOL_MAX_PAGES = 3
CAR_MARKET_POOL_TIMEOUT_SECONDS = 12.0
CAR_MARKET_PAGE_SIZE = 20
LUBEAVTO_POOL_TIMEOUT_SECONDS = 12.0
LUBEAVTO_PAGE_SIZE = 24
REONO_POOL_TIMEOUT_SECONDS = 12.0
AUTO_RIA_BETA_POOL_TIMEOUT_SECONDS = 25.0
REONO_PAGE_SIZE = 40
# TG — лише БД (без keyword refresh на live-пошуку).
TELEGRAM_POOL_TIMEOUT_SECONDS = 12.0
# Перший live-пошук: одна-дві сторінки з кожного майданчика, не весь каталог.
LIVE_SOURCE_FIRST_CAP = 48
# У змішаній видачі спочатку OLX/Telegram, щоб перші картки не були лише з AUTO.RIA.
_SOURCE_BLEND_ORDER = {
    "olx": 0,
    "car_market": 1,
    "lubeavto": 2,
    "reono": 3,
    "imperiya": 4,
    "udrive": 5,
    "telegram": 6,
    "auto_ria": 7,
}
_DATE_SORT_KEYS = frozenset({"newest", "published_desc", "published_asc"})
# /auto/search дає лише ID; кожен /auto/info — окремий платний запит.
# Гідратуємо вікно перших сторінок, не весь пул (було 150–200 на запит).
AUTO_RIA_INFO_HYDRATE_CAP = 40
AUTO_RIA_PRICE_SORT_HYDRATE_CAP = 60
# Максимум AR IDs для model_post_filter гідрації (захист від сотень API-запитів).
AR_MODEL_POST_FILTER_CAP = 40

logger = logging.getLogger(__name__)


def _auto_ria_hydrate_cap(sort_by: str) -> int:
    if sort_by in _DATE_SORT_KEYS:
        return AUTO_RIA_INFO_HYDRATE_CAP
    return AUTO_RIA_PRICE_SORT_HYDRATE_CAP


@dataclass(frozen=True)
class SourceSearchStatus:
    source: str
    item_count: int
    error: str | None = None
    request: str | None = None


def _failed_source_status(
    source: str,
    err: BaseException | str,
    *,
    item_count: int = 0,
) -> SourceSearchStatus:
    from app.services.search.source_error import error_parts

    if isinstance(err, BaseException):
        msg, req = error_parts(err)
        return SourceSearchStatus(source=source, item_count=item_count, error=msg, request=req)
    return SourceSearchStatus(source=source, item_count=item_count, error=str(err))


@dataclass(frozen=True)
class SearchListingsOutcome:
    result: PaginatedListings
    sources: list[SourceSearchStatus]


def _source_token(raw: str) -> str:
    return raw.strip().lower().replace(".", "_").replace(" ", "_").replace("-", "_")


_LUBEAVTO_SOURCE_KEYS = frozenset(
    {
        "lubeavto",
        "lube_avto",
        "любе_авто",
        "любеавто",
        "lubeavto_com_ua",
    }
)


def normalize_sources(sources: list[str] | None) -> list[str]:
    default = ["auto_ria", "olx", "car_market", "lubeavto", "reono", "imperiya", "udrive"]
    if app_settings.TELEGRAM_ENABLED:
        default.append("telegram")

    if not sources:
        return default

    normalized: list[str] = []
    for raw in sources:
        key = _source_token(raw)
        if key in ("auto_ria", "autoria"):
            normalized.append("auto_ria")
        elif key in ("auto_ria_beta", "autoria_beta", "auto_ria_test_beta", "autoria_test_beta"):
            normalized.append("auto_ria")
        elif key == "olx":
            normalized.append("olx")
        elif key in ("imperiya", "imperiya_auto", "iautos"):
            normalized.append("imperiya")
        elif key in ("udrive", "u_drive"):
            normalized.append("udrive")
        elif key in ("car_market", "carmarket", "car_market_net"):
            normalized.append("car_market")
        elif key in _LUBEAVTO_SOURCE_KEYS:
            normalized.append("lubeavto")
        elif key in ("reono", "reono_ua"):
            normalized.append("reono")
        elif key == "telegram":
            normalized.append("telegram")

    deduped: list[str] = []
    for item in normalized:
        if item in IMPLEMENTED_SOURCES and item not in deduped:
            deduped.append(item)
    return deduped or default


def sources_for_filters(filters: SearchFilters) -> list[str]:
    """uDrive — лише нові; OLX для «Нові» не смикаємо (рідкі оголошення, часті таймаути)."""
    category = (filters.category or "all").strip().lower()
    if category == "usa":
        from app.services.auctions.monitor import auction_monitor_sources

        return auction_monitor_sources(filters)
    sources = normalize_sources(filters.sources)
    if category in {"used", "import"}:
        return [source for source in sources if source != "udrive"]
    if category == "new":
        without_slow = [source for source in sources if source not in ("olx", "car_market", "lubeavto", "reono")]
        if without_slow:
            return without_slow
    return sources


def _empty_page(page: int, per_page: int) -> PaginatedListings:
    return PaginatedListings(items=[], total=0, page=page, per_page=per_page, pages=0)


def _interleave_by_source(
    batches: list[tuple[str, list[ListingOut]]],
    *,
    limit: int,
) -> list[ListingOut]:
    """Round-robin по джерелах: рівна видимість OLX / Telegram / AUTO.RIA."""
    if not batches:
        return []

    if len(batches) == 1:
        return batches[0][1][:limit]

    batches = sorted(batches, key=lambda row: _SOURCE_BLEND_ORDER.get(row[0], 99))
    queues = {source: list(items) for source, items in batches}
    order = [source for source, _ in batches]
    merged: list[ListingOut] = []
    seen_ids: set[str] = set()

    while len(merged) < limit:
        added = False
        for source in order:
            if len(merged) >= limit:
                break
            queue = queues[source]
            while queue:
                candidate = queue.pop(0)
                if candidate.id in seen_ids:
                    continue
                merged.append(candidate)
                seen_ids.add(candidate.id)
                added = True
                break
        if not added:
            break

    return merged


def _sorted_merge_slice(
    batches: list[tuple[str, PaginatedListings]],
    *,
    page: int,
    per_page: int,
    sort_by: str,
) -> tuple[list[ListingOut], int, int]:
    """Зливає джерела в один список і сортує глобально (newest / ціна / тощо).

    Повертає (page_items, nav_total, market_total).
    """
    source_totals = 0
    merged: list[ListingOut] = []
    seen_ids: set[str] = set()

    for _source, result in batches:
        source_totals += result.total
        for item in result.items:
            if item.id in seen_ids:
                continue
            seen_ids.add(item.id)
            merged.append(item)

    from app.services.listings.duplicates import dedupe_telegram_posts_in_pool

    merged = dedupe_telegram_posts_in_pool(merged)
    seen_ids.clear()
    unique: list[ListingOut] = []
    for item in merged:
        if item.id in seen_ids:
            continue
        seen_ids.add(item.id)
        unique.append(item)
    merged_items = sort_listings(unique, sort_by)

    start = (page - 1) * per_page
    end = start + per_page
    page_items = merged_items[start:end]

    pool_size = len(merged_items)
    if page_items and len(page_items) < per_page:
        nav_total = start + len(page_items)
    else:
        nav_total = max(source_totals, pool_size)
        if start + per_page >= pool_size:
            nav_total = pool_size
    return page_items, nav_total, source_totals


def _fair_merge_slice(
    batches: list[tuple[str, PaginatedListings]],
    *,
    page: int,
    per_page: int,
    sort_by: str,
) -> tuple[list[ListingOut], int, int]:
    """Зливає джерела round-robin (OLX → TG → AR), усередині кожного — sort_by.

    Для моніторингу / «новіші» не дає AUTO.RIA витіснити OLX/Telegram лише через свіжіші дати.
    """
    source_totals = sum(result.total for _, result in batches)
    per_source: list[tuple[str, list[ListingOut]]] = []
    for source, result in batches:
        if not result.items:
            continue
        per_source.append((source, sort_listings(list(result.items), sort_by)))

    if not per_source:
        return [], 0, 0

    pool_cap = max(SOURCE_POOL_CAP, page * per_page * 2)
    merged = _interleave_by_source(per_source, limit=pool_cap)

    from app.services.listings.duplicates import dedupe_telegram_posts_in_pool

    merged = dedupe_telegram_posts_in_pool(merged)
    seen_ids: set[str] = set()
    unique: list[ListingOut] = []
    for item in merged:
        if item.id in seen_ids:
            continue
        seen_ids.add(item.id)
        unique.append(item)

    start = (page - 1) * per_page
    page_items = unique[start : start + per_page]
    pool_size = len(unique)

    if page_items and len(page_items) < per_page:
        nav_total = start + len(page_items)
    else:
        nav_total = max(source_totals, pool_size)
        if start + per_page >= pool_size:
            nav_total = pool_size
    return page_items, nav_total, source_totals


def _merge_multi_source_page(
    batches: list[tuple[str, PaginatedListings]],
    *,
    page: int,
    per_page: int,
    sort_by: str,
    fair: bool = False,
) -> tuple[list[ListingOut], int, int]:
    # Моніторинг (fair): round-robin джерел, щоб AUTO.RIA не забивав OLX/майданчики.
    if fair and sort_by in _DATE_SORT_KEYS:
        return _fair_merge_slice(batches, page=page, per_page=per_page, sort_by=sort_by)
    return _sorted_merge_slice(batches, page=page, per_page=per_page, sort_by=sort_by)


def _published_max_age(filters: SearchFilters):
    from datetime import timedelta

    if filters.published_from or filters.published_to:
        return None
    if filters.published_within_hours:
        return timedelta(hours=filters.published_within_hours)
    if filters.published_within_days:
        return timedelta(days=filters.published_within_days)
    return None


def _has_published_filter(filters: SearchFilters) -> bool:
    return bool(
        filters.published_within_hours
        or filters.published_within_days
        or filters.published_older_than_days
        or filters.published_from
        or filters.published_to
    )


def _filter_listings_by_published_range(
    items: list[ListingOut],
    published_from,
    published_to,
) -> list[ListingOut]:
    if not published_from and not published_to:
        return items

    from app.core.timezone import as_kyiv

    start = as_kyiv(published_from) if published_from else None
    end = as_kyiv(published_to) if published_to else None
    filtered: list[ListingOut] = []
    for item in items:
        try:
            published = as_kyiv(item.published_at)
        except Exception:
            continue
        if start and published < start:
            continue
        if end and published > end:
            continue
        filtered.append(item)
    return filtered


def _filter_listings_by_published_older_than_days(
    items: list[ListingOut],
    days: int | None,
) -> list[ListingOut]:
    if not days:
        return items

    from datetime import timedelta

    from app.core.timezone import as_kyiv, now_kyiv

    cutoff = now_kyiv() - timedelta(days=days)
    filtered: list[ListingOut] = []
    for item in items:
        try:
            published = as_kyiv(item.published_at)
        except Exception:
            continue
        if published <= cutoff:
            filtered.append(item)
    return filtered


def _filter_listings_by_published_filters(
    items: list[ListingOut],
    filters: SearchFilters,
) -> list[ListingOut]:
    if filters.published_from or filters.published_to:
        return _filter_listings_by_published_range(
            items,
            filters.published_from,
            filters.published_to,
        )
    if filters.published_older_than_days:
        return _filter_listings_by_published_older_than_days(
            items,
            filters.published_older_than_days,
        )
    max_age = _published_max_age(filters)
    if max_age:
        return _filter_listings_by_published_age(items, max_age)
    return items


async def _filter_auto_ria_ids_by_published(
    auto_ria_ids: list[str],
    filters: SearchFilters,
) -> list[str]:
    """Гідратує AUTO.RIA IDs і лишає лише ті, що проходять фільтр дати публікації."""
    if not auto_ria_ids or not _has_published_filter(filters):
        return auto_ria_ids

    from app.services.search.pool_cache import _batch_hydrate_auto_ria, _batch_hydrate_new_auto_ria

    tagged = auto_ria_ids[:AUTO_RIA_INFO_HYDRATE_CAP]
    used_ids = [aid for aid in tagged if not aid.startswith("n:")]
    new_ids = [aid[2:] for aid in tagged if aid.startswith("n:")]

    hydrated_used, hydrated_new = await asyncio.gather(
        _batch_hydrate_auto_ria(used_ids),
        _batch_hydrate_new_auto_ria(new_ids),
    )

    filtered: list[str] = []
    for aid in tagged:
        if aid.startswith("n:"):
            listing = hydrated_new.get(aid[2:])
        else:
            listing = hydrated_used.get(aid)
        if listing and _filter_listings_by_published_filters([listing], filters):
            filtered.append(aid)
    return filtered


def _filter_listings_by_published_age(
    items: list[ListingOut],
    max_age,
) -> list[ListingOut]:
    """Вікно discover: create-date; bump (OLX/AUTO.RIA) — у межах 7-денного горизонту."""
    if not max_age:
        return items

    from datetime import timedelta

    from app.core.timezone import now_kyiv
    from app.services.listings.sort_dates import usable_sort_datetime

    now = now_kyiv()
    cutoff = now - max_age
    # Бамп лише в межах notify-горизонту (7 днів), інакше discover тягне зайве.
    from app.services.notifications.freshness import MONITOR_MAX_PUBLISHED_AGE_DAYS

    bump_horizon = now - timedelta(days=MONITOR_MAX_PUBLISHED_AGE_DAYS)
    # Джерела з явним refreshed_at (lastRefresh / updatedDate) — щоб renotify бачив бамп.
    bump_sources = frozenset({"olx", "auto_ria"})
    filtered: list[ListingOut] = []
    for item in items:
        published = usable_sort_datetime(getattr(item, "published_at", None))
        refreshed = usable_sort_datetime(getattr(item, "refreshed_at", None))
        source = (getattr(item, "source", None) or "")
        if hasattr(source, "value"):
            source = source.value
        source = str(source).lower()

        if published is not None and published >= cutoff:
            filtered.append(item)
            continue
        # Свіжий refreshed_at при create-date в горизонті → шляк у linking (renotify).
        if (
            source in bump_sources
            and refreshed is not None
            and refreshed >= cutoff
            and published is not None
            and published >= bump_horizon
        ):
            filtered.append(item)
            continue
        # Майданчики без create-date — лише свіжий refreshed/found.
        if published is None:
            activity = refreshed or usable_sort_datetime(getattr(item, "found_at", None))
            if activity is not None and activity >= cutoff:
                filtered.append(item)
    return filtered


def _filter_listings_by_published_days(
    items: list[ListingOut],
    days: int | None,
) -> list[ListingOut]:
    if not days:
        return items
    from datetime import timedelta

    return _filter_listings_by_published_age(items, timedelta(days=days))


def _filter_page_by_published_within_days(
    result: PaginatedListings,
    *,
    days: int | None,
) -> PaginatedListings:
    if not days:
        return result

    filtered = _filter_listings_by_published_days(result.items, days)
    total = len(filtered)
    pages = (total + result.per_page - 1) // result.per_page if total else 0
    return PaginatedListings(
        items=filtered,
        total=total,
        page=result.page,
        per_page=result.per_page,
        pages=pages,
    )


async def _search_single_source(
    source: str,
    filters: SearchFilters,
    *,
    page: int,
    per_page: int,
    sort_by: str,
    use_cache: bool = True,
    cache_ttl_seconds: int = 120,
    db=None,
    keyword_refresh: bool = False,
    olx_enrich_details: bool = False,
    telegram_found_after: datetime | None = None,
) -> PaginatedListings:
    if source == "telegram":
        if db is not None:
            return await search_telegram_listings(
                db,
                filters,
                page=page,
                per_page=per_page,
                sort_by=sort_by,
                max_scan=TELEGRAM_MAX_SCAN,
                keyword_refresh=keyword_refresh,
                found_after=telegram_found_after,
            )
        async with AsyncSessionLocal() as session:
            return await search_telegram_listings(
                session,
                filters,
                page=page,
                per_page=per_page,
                sort_by=sort_by,
                max_scan=TELEGRAM_MAX_SCAN,
                keyword_refresh=keyword_refresh,
                found_after=telegram_found_after,
            )
    if source == "olx":
        async with acquire_olx_slot():
            return await _search_olx_body(
                filters,
                page=page,
                per_page=per_page,
                sort_by=sort_by,
                enrich_details=olx_enrich_details,
                use_cache=use_cache,
                cache_ttl_seconds=cache_ttl_seconds,
            )
    if source == "imperiya":
        return await search_imperiya(
            filters,
            page=page,
            per_page=per_page,
            sort_by=sort_by,
            use_cache=use_cache,
            cache_ttl_seconds=cache_ttl_seconds,
        )
    if source == "udrive":
        return await search_udrive(
            filters,
            page=page,
            per_page=per_page,
            sort_by=sort_by,
            use_cache=use_cache,
            cache_ttl_seconds=cache_ttl_seconds,
        )
    if source == "car_market":
        return await search_car_market(
            filters,
            page=page,
            per_page=per_page,
            sort_by=sort_by,
            use_cache=use_cache,
            cache_ttl_seconds=cache_ttl_seconds,
        )
    if source == "lubeavto":
        return await search_lubeavto(
            filters,
            page=page,
            per_page=per_page,
            sort_by=sort_by,
            use_cache=use_cache,
            cache_ttl_seconds=cache_ttl_seconds,
        )
    if source == "reono":
        return await search_reono(
            filters,
            page=page,
            per_page=per_page,
            sort_by=sort_by,
            use_cache=use_cache,
            cache_ttl_seconds=cache_ttl_seconds,
        )
    if source in {"auto_ria", "auto_ria_beta"}:
        # Live/preview: HTML auto.ria.com (як pool), без developers.ria.com quota.
        return await search_auto_ria_beta(
            filters,
            page=page,
            per_page=per_page,
            sort_by=sort_by,
            use_cache=use_cache,
            cache_ttl_seconds=cache_ttl_seconds,
        )
    # Невідоме джерело — порожня видача (не палимо paid AUTO.RIA).
    return _empty_page(page, per_page)


async def _fetch_source_pool(
    source: str,
    filters: SearchFilters,
    *,
    need: int,
    sort_by: str,
    use_cache: bool = True,
    cache_ttl_seconds: int = 120,
    db=None,
    keyword_refresh: bool = False,
    olx_enrich_details: bool = False,
    telegram_found_after: datetime | None = None,
) -> PaginatedListings:
    """Тягне пул оголошень з джерела (кілька сторінок AUTO.RIA за потреби)."""
    from app.services.search.filter_multi import expand_filters_for_api_fetch, needs_api_fanout

    need = max(need, 1)
    if source in ("auto_ria", "olx", "imperiya", "udrive", "car_market", "lubeavto", "reono") and needs_api_fanout(filters):
        variants = expand_filters_for_api_fetch(filters)
        per_variant = max(need // len(variants), 20)
        chunks = await asyncio.gather(
            *[
                _fetch_source_pool(
                    source,
                    variant,
                    need=per_variant,
                    sort_by=sort_by,
                    use_cache=use_cache,
                    cache_ttl_seconds=cache_ttl_seconds,
                    db=db,
                    keyword_refresh=keyword_refresh,
                    olx_enrich_details=olx_enrich_details,
                    telegram_found_after=telegram_found_after,
                )
                for variant in variants
            ]
        )
        seen: set[str] = set()
        merged: list[ListingOut] = []
        total = 0
        for chunk in chunks:
            total = max(total, chunk.total)
            for item in chunk.items:
                if item.id in seen:
                    continue
                seen.add(item.id)
                merged.append(item)
                if len(merged) >= need:
                    break
            if len(merged) >= need:
                break
        merged = sort_listings(merged[:need], sort_by)
        pages = (total + need - 1) // need if total else 0
        return PaginatedListings(
            items=merged,
            total=max(total, len(merged)),
            page=1,
            per_page=need,
            pages=pages,
        )

    if source == "telegram":
        return await _search_single_source(
            source,
            filters,
            page=1,
            per_page=need,
            sort_by=sort_by,
            use_cache=use_cache,
            cache_ttl_seconds=cache_ttl_seconds,
            db=db,
            keyword_refresh=keyword_refresh,
            olx_enrich_details=olx_enrich_details,
            telegram_found_after=telegram_found_after,
        )

    if source == "olx":
        return await _search_single_source(
            source,
            filters,
            page=1,
            per_page=need,
            sort_by=sort_by,
            use_cache=use_cache,
            cache_ttl_seconds=cache_ttl_seconds,
            db=db,
            keyword_refresh=keyword_refresh,
            olx_enrich_details=olx_enrich_details,
        )

    if source == "imperiya":
        collected: list[ListingOut] = []
        seen: set[str] = set()
        total = 0
        page = 1
        max_pages = min(
            IMPERIYA_POOL_MAX_PAGES,
            max((need + IMPERIYA_PAGE_SIZE - 1) // IMPERIYA_PAGE_SIZE, 1),
        )
        while len(collected) < need and page <= max_pages:
            chunk = await _search_single_source(
                source,
                filters,
                page=page,
                per_page=min(IMPERIYA_PAGE_SIZE, need - len(collected)),
                sort_by=sort_by,
                use_cache=use_cache,
                cache_ttl_seconds=cache_ttl_seconds,
            )
            total = max(total, chunk.total)
            for item in chunk.items:
                if item.id in seen:
                    continue
                seen.add(item.id)
                collected.append(item)
                if len(collected) >= need:
                    break
            if len(chunk.items) < IMPERIYA_PAGE_SIZE:
                break
            page += 1
        collected = sort_listings(collected[:need], sort_by)
        pages = (total + need - 1) // need if total else 0
        return PaginatedListings(
            items=collected,
            total=max(total, len(collected)),
            page=1,
            per_page=need,
            pages=pages,
            market_total=total,
        )

    if source == "udrive":
        collected: list[ListingOut] = []
        seen: set[str] = set()
        total = 0
        page = 1
        max_pages = min(
            UDRIVE_POOL_MAX_PAGES,
            max((need + UDRIVE_PAGE_SIZE - 1) // UDRIVE_PAGE_SIZE, 1),
        )
        while len(collected) < need and page <= max_pages:
            chunk = await _search_single_source(
                source,
                filters,
                page=page,
                per_page=min(UDRIVE_PAGE_SIZE, need - len(collected)),
                sort_by=sort_by,
                use_cache=use_cache,
                cache_ttl_seconds=cache_ttl_seconds,
            )
            total = max(total, chunk.total)
            for item in chunk.items:
                if item.id in seen:
                    continue
                seen.add(item.id)
                collected.append(item)
                if len(collected) >= need:
                    break
            if len(chunk.items) < UDRIVE_PAGE_SIZE:
                break
            page += 1
        collected = sort_listings(collected[:need], sort_by)
        pages = (total + need - 1) // need if total else 0
        return PaginatedListings(
            items=collected,
            total=max(total, len(collected)),
            page=1,
            per_page=need,
            pages=pages,
            market_total=total,
        )

    if source == "car_market":
        return await fetch_car_market_pool(
            filters,
            need=need,
            sort_by=sort_by,
            use_cache=use_cache,
            cache_ttl_seconds=cache_ttl_seconds,
        )

    if source == "auto_ria_beta":
        return await fetch_auto_ria_beta_pool(
            filters,
            need=min(need, AUTO_RIA_BETA_PAGE_SIZE),
            sort_by=sort_by,
            use_cache=use_cache,
            cache_ttl_seconds=cache_ttl_seconds,
            html_pages=1,
        )

    if source == "lubeavto":
        return await fetch_lubeavto_pool(
            filters,
            need=need,
            sort_by=sort_by,
            use_cache=use_cache,
            cache_ttl_seconds=cache_ttl_seconds,
        )

    if source == "reono":
        return await fetch_reono_pool(
            filters,
            need=need,
            sort_by=sort_by,
            use_cache=use_cache,
            cache_ttl_seconds=cache_ttl_seconds,
        )

    # AUTO.RIA для моніторингу і пошуку — HTML через проксі, без публічного ключа developers.ria.com.
    from app.services.auto_ria.discover import discover_auto_ria
    from app.services.auto_ria_beta.constants import PAGE_SIZE as HTML_PAGE_SIZE, POOL_MAX_ITEMS
    from app.services.listings.sort_dates import usable_sort_datetime
    from app.services.search.pool_cache import hydrate_tagged_auto_ria_ids

    id_budget = min(need, _auto_ria_hydrate_cap(sort_by))
    html_pages = min(max((min(need, 300) + HTML_PAGE_SIZE - 1) // HTML_PAGE_SIZE, 1), 3)
    discovered = await discover_auto_ria(
        filters,
        sort_by=sort_by,
        start_page=0,
        html_pages=html_pages,
        need=min(need, POOL_MAX_ITEMS),
        api_max_ids=min(need, AUTO_RIA_ID_COLLECT_CAP),
        api_timeout=AUTO_RIA_POOL_TIMEOUT_SECONDS,
    )
    # Картка видачі вже має «posted» (бамп). Detail-hydrate часто підміняє published_at
    # на дату створення місяці тому → 24h-фільтр моніторингу ріже все в 0.
    ready: list = []
    need_hydrate: list[str] = []
    for aid in discovered.ids[:id_budget]:
        card = discovered.cards.get(aid)
        if card is not None and usable_sort_datetime(card.published_at) is not None:
            ready.append(card)
        else:
            need_hydrate.append(aid)
    hydrated = (
        await hydrate_tagged_auto_ria_ids(
            need_hydrate,
            limit=len(need_hydrate),
            html_cards=discovered.cards,
        )
        if need_hydrate
        else []
    )
    collected = sort_listings([*ready, *hydrated], sort_by)
    total = discovered.market_total or len(collected)
    pages = (total + max(need, 1) - 1) // max(need, 1) if total else 0
    return PaginatedListings(
        items=collected,
        total=total,
        page=1,
        per_page=need,
        pages=pages,
        market_total=total,
    )


async def _search_olx_safe(
    filters: SearchFilters,
    *,
    page: int,
    per_page: int,
    sort_by: str,
    use_cache: bool = True,
    cache_ttl_seconds: int = 120,
) -> tuple[PaginatedListings, str | None]:
    """OLX не повинен ламати весь пошук — таймаут/помилки дають порожню видачу.

    Семафор займається заздалегідь; таймаут стосується лише фактичного HTTP-сканування.
    """
    olx_timeout = olx_timeout_seconds(filters)
    try:
        async with acquire_olx_slot():
            result = await asyncio.wait_for(
                _search_olx_body(
                    filters,
                    page=page,
                    per_page=per_page,
                    sort_by=sort_by,
                    use_cache=use_cache,
                    cache_ttl_seconds=cache_ttl_seconds,
                ),
                timeout=olx_timeout,
            )
        return result, None
    except asyncio.TimeoutError:
        return _empty_page(page, per_page), f"таймаут {olx_timeout:.0f}s"
    except OlxError as exc:
        return _empty_page(page, per_page), str(exc)
    except Exception as exc:
        return _empty_page(page, per_page), str(exc)


def _pick_primary_error(errors: list[Exception]) -> Exception:
    for preferred in (AutoRiaError, ValueError, OlxError):
        for error in errors:
            if isinstance(error, preferred):
                return error
    return errors[0]


def _source_label(source: str) -> str:
    if source == "auto_ria":
        return "AUTO.RIA"
    if source == "auto_ria_beta":
        return "AUTO.RIA"
    if source == "imperiya":
        return "Імперія Авто"
    if source == "udrive":
        return "uDrive"
    if source == "car_market":
        return "Car Market"
    if source == "lubeavto":
        return "Любе Авто"
    if source == "reono":
        return "REONO"
    if source == "telegram":
        return "Telegram"
    return source.upper()


def _search_filters_summary(filters: SearchFilters) -> str:
    parts: list[str] = []
    if filters.brand:
        parts.append(filters.brand)
    if filters.model:
        parts.append(filters.model)
    if filters.region:
        parts.append(filters.region)
    if filters.price_from is not None or filters.price_to is not None:
        parts.append(
            f"ціна {filters.price_from if filters.price_from is not None else '—'}-"
            f"{filters.price_to if filters.price_to is not None else '—'}"
        )
    return ", ".join(parts) or "без фільтрів"


async def _notify_partial_source_failures(
    source_statuses: list[SourceSearchStatus],
    filters: SearchFilters,
) -> None:
    """Сповіщає адміна, коли одне джерело впало, але пошук повернув інші результати."""
    failed = [status for status in source_statuses if status.error]
    if not failed:
        return
    if not any(status.item_count > 0 for status in source_statuses):
        return

    details = f"Частковий пошук: {_search_filters_summary(filters)}"
    notified: set[tuple[str, str]] = set()
    for status in failed:
        err = status.error or "невідома помилка"
        if is_transient_partial_source_error(err) or is_benign_parser_error(err):
            logger.warning(
                "%s partial failure (skipped admin alert): %s | %s",
                status.source,
                err,
                details,
            )
            continue
        alert_key = (status.source, err)
        if alert_key in notified:
            continue
        notified.add(alert_key)
        await notify_admin_parsing_error(
            source=status.source,
            error=err,
            details=details,
            url=status.request,
        )


async def search_listings_outcome(
    filters: SearchFilters,
    *,
    page: int = 1,
    per_page: int = 20,
    sort_by: str = "newest",
    use_cache: bool = True,
    cache_ttl_seconds: int = 120,
    db=None,
    keyword_refresh: bool = False,
    olx_enrich_details: bool = False,
    telegram_found_after: datetime | None = None,
) -> SearchListingsOutcome:
    from app.services.search.brand_model_keywords import normalize_search_filters

    filters = normalize_search_filters(filters)
    sources = sources_for_filters(filters)
    source_statuses: list[SourceSearchStatus] = []
    max_age = _published_max_age(filters)
    has_published_filter = _has_published_filter(filters)

    if len(sources) == 1:
        source = sources[0]
        from app.services.search.filter_multi import needs_api_fanout

        try:
            if has_published_filter:
                pool_need = (
                    _auto_ria_hydrate_cap(sort_by)
                    if source == "auto_ria"
                    else per_page * max(page, 1) * 3
                )
                raw = await _fetch_source_pool(
                    source,
                    filters,
                    need=pool_need,
                    sort_by=sort_by,
                    use_cache=use_cache,
                    cache_ttl_seconds=cache_ttl_seconds,
                    db=db,
                    keyword_refresh=keyword_refresh,
                    olx_enrich_details=olx_enrich_details,
                    telegram_found_after=telegram_found_after,
                )
                filtered = sort_listings(
                    _filter_listings_by_published_filters(raw.items, filters),
                    sort_by,
                )
                start = (page - 1) * per_page
                page_items = filtered[start : start + per_page]
                total = len(filtered)
                pages = (total + per_page - 1) // per_page if total else 0
                result = PaginatedListings(
                    items=page_items,
                    total=total,
                    page=page,
                    per_page=per_page,
                    pages=pages,
                )
            elif source in ("auto_ria", "olx", "imperiya", "udrive", "car_market", "lubeavto") and needs_api_fanout(filters):
                pool_need = per_page * max(page, 1)
                pool = await _fetch_source_pool(
                    source,
                    filters,
                    need=pool_need,
                    sort_by=sort_by,
                    use_cache=use_cache,
                    cache_ttl_seconds=cache_ttl_seconds,
                    db=db,
                    keyword_refresh=keyword_refresh,
                    olx_enrich_details=olx_enrich_details,
                    telegram_found_after=telegram_found_after,
                )
                start = (page - 1) * per_page
                page_items = pool.items[start : start + per_page]
                total = max(pool.total, len(pool.items))
                pages = (total + per_page - 1) // per_page if total else 0
                result = PaginatedListings(
                    items=page_items,
                    total=total,
                    page=page,
                    per_page=per_page,
                    pages=pages,
                )
            else:
                result = await _search_single_source(
                    source,
                    filters,
                    page=page,
                    per_page=per_page,
                    sort_by=sort_by,
                    use_cache=use_cache,
                    cache_ttl_seconds=cache_ttl_seconds,
                    db=db,
                    keyword_refresh=keyword_refresh,
                    olx_enrich_details=olx_enrich_details,
                    telegram_found_after=telegram_found_after,
                )
        except Exception as exc:
            source_statuses.append(_failed_source_status(_source_label(source), exc))
            raise _pick_primary_error([exc]) from exc

        source_statuses.append(
            SourceSearchStatus(source=_source_label(source), item_count=len(result.items))
        )
        return SearchListingsOutcome(result=result, sources=source_statuses)

    # Для «Шукати всі» тягнемо пул з кожного джерела і змішуємо fair interleave
    fetch_multiplier = 3 if has_published_filter else 2
    pool_need = min(SOURCE_POOL_CAP, per_page * max(page, 1) * fetch_multiplier)
    telegram_need = min(TELEGRAM_POOL_CAP, max(pool_need, per_page * max(page, 1) * 5))
    errors: list[Exception] = []
    successful: list[tuple[str, PaginatedListings]] = []

    async def run_auto_ria() -> PaginatedListings | Exception:
        try:
            return await asyncio.wait_for(
                _fetch_source_pool(
                    "auto_ria",
                    filters,
                    need=pool_need,
                    sort_by=sort_by,
                    use_cache=use_cache,
                    cache_ttl_seconds=cache_ttl_seconds,
                    keyword_refresh=keyword_refresh,
                    olx_enrich_details=olx_enrich_details,
                ),
                timeout=AUTO_RIA_POOL_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            return TimeoutError(f"AUTO.RIA: таймаут {AUTO_RIA_POOL_TIMEOUT_SECONDS:.0f}s")
        except Exception as exc:
            return exc

    async def run_olx() -> tuple[PaginatedListings, str | None]:
        olx_timeout = olx_timeout_seconds(filters)
        try:
            async with acquire_olx_slot():
                result = await asyncio.wait_for(
                    _search_olx_body(
                        filters,
                        page=1,
                        per_page=pool_need,
                        sort_by=sort_by,
                        enrich_details=olx_enrich_details,
                        use_cache=use_cache,
                        cache_ttl_seconds=cache_ttl_seconds,
                    ),
                    timeout=olx_timeout,
                )
            return result, None
        except asyncio.TimeoutError:
            return _empty_page(1, pool_need), f"таймаут {olx_timeout:.0f}s"
        except OlxError as exc:
            return _empty_page(1, pool_need), str(exc)
        except Exception as exc:
            return _empty_page(1, pool_need), str(exc)

    async def run_imperiya() -> PaginatedListings | Exception:
        timeout_s = pool_timeout_seconds(IMPERIYA_POOL_TIMEOUT_SECONDS, filters)
        try:
            return await asyncio.wait_for(
                _fetch_source_pool(
                    "imperiya",
                    filters,
                    need=pool_need,
                    sort_by=sort_by,
                    use_cache=use_cache,
                    cache_ttl_seconds=cache_ttl_seconds,
                    keyword_refresh=keyword_refresh,
                    olx_enrich_details=olx_enrich_details,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            return TimeoutError(f"Імперія Авто: таймаут {timeout_s:.0f}s")
        except Exception as exc:
            return exc

    async def run_udrive() -> PaginatedListings | Exception:
        timeout_s = pool_timeout_seconds(UDRIVE_POOL_TIMEOUT_SECONDS, filters)
        try:
            return await asyncio.wait_for(
                _fetch_source_pool(
                    "udrive",
                    filters,
                    need=pool_need,
                    sort_by=sort_by,
                    use_cache=use_cache,
                    cache_ttl_seconds=cache_ttl_seconds,
                    keyword_refresh=keyword_refresh,
                    olx_enrich_details=olx_enrich_details,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            return TimeoutError(f"uDrive: таймаут {timeout_s:.0f}s")
        except Exception as exc:
            return exc

    async def run_car_market() -> PaginatedListings | Exception:
        timeout_s = pool_timeout_seconds(CAR_MARKET_POOL_TIMEOUT_SECONDS, filters)
        try:
            return await asyncio.wait_for(
                _fetch_source_pool(
                    "car_market",
                    filters,
                    need=pool_need,
                    sort_by=sort_by,
                    use_cache=use_cache,
                    cache_ttl_seconds=cache_ttl_seconds,
                    keyword_refresh=keyword_refresh,
                    olx_enrich_details=olx_enrich_details,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            return TimeoutError(f"Car Market: таймаут {timeout_s:.0f}s")
        except Exception as exc:
            return exc

    async def run_lubeavto() -> PaginatedListings | Exception:
        timeout_s = pool_timeout_seconds(LUBEAVTO_POOL_TIMEOUT_SECONDS, filters)
        try:
            return await asyncio.wait_for(
                _fetch_source_pool(
                    "lubeavto",
                    filters,
                    need=pool_need,
                    sort_by=sort_by,
                    use_cache=use_cache,
                    cache_ttl_seconds=cache_ttl_seconds,
                    keyword_refresh=keyword_refresh,
                    olx_enrich_details=olx_enrich_details,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            return TimeoutError(f"Любе Авто: таймаут {timeout_s:.0f}s")
        except Exception as exc:
            return exc

    async def run_reono() -> PaginatedListings | Exception:
        timeout_s = pool_timeout_seconds(REONO_POOL_TIMEOUT_SECONDS, filters)
        try:
            return await asyncio.wait_for(
                _fetch_source_pool(
                    "reono",
                    filters,
                    need=pool_need,
                    sort_by=sort_by,
                    use_cache=use_cache,
                    cache_ttl_seconds=cache_ttl_seconds,
                    keyword_refresh=keyword_refresh,
                    olx_enrich_details=olx_enrich_details,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            return TimeoutError(f"REONO: таймаут {timeout_s:.0f}s")
        except Exception as exc:
            return exc

    async def run_telegram() -> PaginatedListings | Exception:
        timeout_s = pool_timeout_seconds(TELEGRAM_POOL_TIMEOUT_SECONDS, filters)
        try:
            # Окрема сесія: AsyncSession не можна ділити між asyncio.gather
            return await asyncio.wait_for(
                _fetch_source_pool(
                    "telegram",
                    filters,
                    need=telegram_need,
                    sort_by=sort_by,
                    use_cache=use_cache,
                    cache_ttl_seconds=cache_ttl_seconds,
                    db=db,
                    keyword_refresh=keyword_refresh,
                    olx_enrich_details=olx_enrich_details,
                    telegram_found_after=telegram_found_after,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            return TimeoutError(f"Telegram: таймаут {timeout_s:.0f}s")
        except Exception as exc:
            return exc

    tasks: list[asyncio.Task] = []
    if "auto_ria" in sources:
        tasks.append(asyncio.create_task(run_auto_ria()))
    if "olx" in sources:
        tasks.append(asyncio.create_task(run_olx()))
    if "imperiya" in sources:
        tasks.append(asyncio.create_task(run_imperiya()))
    if "udrive" in sources:
        tasks.append(asyncio.create_task(run_udrive()))
    if "car_market" in sources:
        tasks.append(asyncio.create_task(run_car_market()))
    if "lubeavto" in sources:
        tasks.append(asyncio.create_task(run_lubeavto()))
    if "reono" in sources:
        tasks.append(asyncio.create_task(run_reono()))
    if "telegram" in sources:
        tasks.append(asyncio.create_task(run_telegram()))

    raw_results = await asyncio.gather(*tasks)

    result_index = 0
    if "auto_ria" in sources:
        auto_ria_out = raw_results[result_index]
        result_index += 1
        if isinstance(auto_ria_out, BaseException):
            errors.append(auto_ria_out)
            source_statuses.append(_failed_source_status("AUTO.RIA", auto_ria_out))
        else:
            successful.append(("auto_ria", auto_ria_out))
            source_statuses.append(
                SourceSearchStatus(source="AUTO.RIA", item_count=len(auto_ria_out.items))
            )

    if "olx" in sources:
        olx_out, olx_error = raw_results[result_index]
        result_index += 1
        successful.append(("olx", olx_out))
        source_statuses.append(
            SourceSearchStatus(
                source="OLX",
                item_count=len(olx_out.items),
                error=olx_error,
            )
        )

    if "imperiya" in sources:
        imperiya_out = raw_results[result_index]
        result_index += 1
        if isinstance(imperiya_out, BaseException):
            errors.append(imperiya_out)
            source_statuses.append(_failed_source_status("Імперія Авто", imperiya_out))
        else:
            successful.append(("imperiya", imperiya_out))
            source_statuses.append(
                SourceSearchStatus(source="Імперія Авто", item_count=len(imperiya_out.items))
            )

    if "udrive" in sources:
        udrive_out = raw_results[result_index]
        result_index += 1
        if isinstance(udrive_out, BaseException):
            errors.append(udrive_out)
            source_statuses.append(_failed_source_status("uDrive", udrive_out))
        else:
            successful.append(("udrive", udrive_out))
            source_statuses.append(
                SourceSearchStatus(source="uDrive", item_count=len(udrive_out.items))
            )

    if "car_market" in sources:
        car_market_out = raw_results[result_index]
        result_index += 1
        if isinstance(car_market_out, BaseException):
            errors.append(car_market_out)
            source_statuses.append(_failed_source_status("Car Market", car_market_out))
        else:
            successful.append(("car_market", car_market_out))
            source_statuses.append(
                SourceSearchStatus(source="Car Market", item_count=len(car_market_out.items))
            )

    if "lubeavto" in sources:
        lubeavto_out = raw_results[result_index]
        result_index += 1
        if isinstance(lubeavto_out, BaseException):
            errors.append(lubeavto_out)
            source_statuses.append(_failed_source_status("Любе Авто", lubeavto_out))
        else:
            successful.append(("lubeavto", lubeavto_out))
            source_statuses.append(
                SourceSearchStatus(source="Любе Авто", item_count=len(lubeavto_out.items))
            )

    if "reono" in sources:
        reono_out = raw_results[result_index]
        result_index += 1
        if isinstance(reono_out, BaseException):
            errors.append(reono_out)
            source_statuses.append(_failed_source_status("REONO", reono_out))
        else:
            successful.append(("reono", reono_out))
            source_statuses.append(
                SourceSearchStatus(source="REONO", item_count=len(reono_out.items))
            )

    if "telegram" in sources:
        telegram_out = raw_results[result_index]
        if isinstance(telegram_out, BaseException):
            errors.append(telegram_out)
            source_statuses.append(_failed_source_status("Telegram", telegram_out))
        else:
            successful.append(("telegram", telegram_out))
            source_statuses.append(
                SourceSearchStatus(source="Telegram", item_count=len(telegram_out.items))
            )

    if has_published_filter:
        filtered_batches: list[tuple[str, PaginatedListings]] = []
        for source, result in successful:
            items = _filter_listings_by_published_filters(result.items, filters)
            filtered_batches.append(
                (
                    source,
                    PaginatedListings(
                        items=items,
                        total=len(items),
                        page=result.page,
                        per_page=result.per_page,
                        pages=max((len(items) + result.per_page - 1) // result.per_page, 0),
                    ),
                )
            )
        successful = filtered_batches

    category = (filters.category or "all").strip().lower()
    if category in {"used", "new", "import"}:
        from app.services.search.category import listing_matches_category

        filtered_batches = []
        for source, result in successful:
            # AUTO.RIA «під пригон» уже відфільтрований параметром custom=1.
            if source in ("auto_ria",) and category == "import":
                filtered_batches.append((source, result))
                continue
            items = [item for item in result.items if listing_matches_category(item, category)]
            filtered_batches.append(
                (
                    source,
                    PaginatedListings(
                        items=items,
                        total=len(items),
                        page=result.page,
                        per_page=result.per_page,
                        pages=max((len(items) + result.per_page - 1) // result.per_page, 0),
                    ),
                )
            )
        successful = filtered_batches

    from app.services.search.advanced_filters import (
        advanced_filters_active,
        filter_listings_by_advanced,
    )

    if advanced_filters_active(filters):
        filtered_batches = []
        for source, result in successful:
            items = filter_listings_by_advanced(list(result.items), filters)
            filtered_batches.append(
                (
                    source,
                    PaginatedListings(
                        items=items,
                        total=len(items),
                        page=result.page,
                        per_page=result.per_page,
                        pages=max((len(items) + result.per_page - 1) // result.per_page, 0),
                    ),
                )
            )
        successful = filtered_batches

    from app.services.listings.duplicates import (
        collapse_listings_with_db_mirrors,
        mark_duplicates_in_pool,
    )

    page_items, nav_total, market_total = _merge_multi_source_page(
        successful,
        page=page,
        per_page=per_page,
        sort_by=sort_by,
        fair=bool(filters.published_within_hours),
    )
    page_items = mark_duplicates_in_pool(page_items)

    if db is not None and page_items:
        page_items = await collapse_listings_with_db_mirrors(db, page_items)
        from app.services.listings.price_drop import attach_price_drops_from_db

        page_items = await attach_price_drops_from_db(db, page_items)

    if not page_items:
        if errors and not successful:
            raise _pick_primary_error(errors)
        await _notify_partial_source_failures(source_statuses, filters)
        return SearchListingsOutcome(
            result=_empty_page(page, per_page),
            sources=source_statuses,
        )

    pages = (nav_total + per_page - 1) // per_page if nav_total else 1

    await _notify_partial_source_failures(source_statuses, filters)

    return SearchListingsOutcome(
        result=PaginatedListings(
            items=page_items,
            total=nav_total,
            market_total=market_total if market_total > nav_total else None,
            page=page,
            per_page=per_page,
            pages=pages,
        ),
        sources=source_statuses,
    )


async def search_listings(
    filters: SearchFilters,
    *,
    page: int = 1,
    per_page: int = 20,
    sort_by: str = "newest",
    use_cache: bool = True,
    cache_ttl_seconds: int = 120,
    db=None,
) -> PaginatedListings:
    outcome = await search_listings_outcome(
        filters,
        page=page,
        per_page=per_page,
        sort_by=sort_by,
        use_cache=use_cache,
        cache_ttl_seconds=cache_ttl_seconds,
        db=db,
    )
    return outcome.result


# ---------------------------------------------------------------------------
# Slot-based pool builder — lazy AUTO.RIA hydration
# ---------------------------------------------------------------------------


def _sort_telegram_photos_first(items: list[ListingOut]) -> list[ListingOut]:
    """Переміщує TG-оголошення з фото вище (в межах тих самих результатів сортування)."""
    with_photo = [item for item in items if item.images]
    without_photo = [item for item in items if not item.images]
    return with_photo + without_photo


def _filter_listings_by_brand_model(
    items: list[ListingOut],
    filters: SearchFilters,
) -> list[ListingOut]:
    from app.services.search.filter_multi import search_needs_client_listing_filter
    from app.services.telegram_channels.mapper import listing_out_matches_filters

    if not search_needs_client_listing_filter(filters):
        return items
    return [item for item in items if listing_out_matches_filters(item, filters)]


def _listing_to_slot(item: ListingOut) -> dict:
    """ListingOut → slot для live-pool (AR — stub + HTML-картка, OLX/Telegram — повний об'єкт)."""
    lid = item.id or ""
    src = (item.source or "").strip().lower()
    # Старі HTML-ідентифікатори auto_ria_beta_* не можна віддавати в /auto/info як stub.
    if src == "auto_ria_beta" or lid.startswith("auto_ria_beta_"):
        return {"s": "b", "d": item.model_dump(mode="json")}
    source_data = item.source_data if isinstance(item.source_data, dict) else {}
    keep_body = bool(item.alternate_sources or []) or bool(
        source_data.get("html_search") or source_data.get("auto_ria_beta")
    )
    payload = item.model_dump(mode="json") if keep_body else None
    if src in ("auto_ria", "autoria", "auto.ria") or lid.startswith(("auto_ria_", "new_auto_ria_")):
        if lid.startswith("new_auto_ria_"):
            slot: dict = {"s": "n", "i": lid.removeprefix("new_auto_ria_")}
        else:
            slot = {"s": "r", "i": lid.removeprefix("auto_ria_")}
        if payload:
            slot["d"] = payload
        return slot
    if src == "telegram" or lid.startswith("telegram_"):
        return {"s": "t", "d": item.model_dump(mode="json")}
    if src == "imperiya" or lid.startswith("imperiya_"):
        return {"s": "i", "d": item.model_dump(mode="json")}
    if src == "udrive" or lid.startswith("udrive_"):
        return {"s": "u", "d": item.model_dump(mode="json")}
    if src == "car_market" or lid.startswith("car_market_"):
        return {"s": "c", "d": item.model_dump(mode="json")}
    if src == "lubeavto" or lid.startswith("lubeavto_"):
        return {"s": "l", "d": item.model_dump(mode="json")}
    if src == "reono" or lid.startswith("reono_"):
        return {"s": "e", "d": item.model_dump(mode="json")}
    return {"s": "o", "d": item.model_dump(mode="json")}


async def _build_globally_sorted_slots(
    *,
    auto_ria_ids: list[str],
    olx_items: list[ListingOut],
    telegram_items: list[ListingOut],
    limit: int,
    sort_by: str,
    filters: SearchFilters | None = None,
) -> list[dict]:
    """Глобальне сортування по даті/ціні тощо між усіма джерелами.

    AUTO.RIA IDs гідруємо (з Redis-кешем), щоб знати published_at, потім
    сортуємо разом з OLX/Telegram. У пул кладемо stubs у вже правильному порядку.
    """
    from app.services.listings.duplicates import dedupe_telegram_posts_in_pool, mark_duplicates_in_pool
    from app.services.search.pool_cache import (
        _batch_hydrate_auto_ria,
        _batch_hydrate_new_auto_ria,
    )

    # Достатньо для перших сторінок; решту AR допишемо в кінці в API-порядку.
    hydrate_cap = min(max(limit, 0), _auto_ria_hydrate_cap(sort_by))
    used_ids, new_ids = _split_ar_ids_for_hydrate(auto_ria_ids, hydrate_cap)

    try:
        hydrated_used, hydrated_new = await asyncio.wait_for(
            asyncio.gather(
                _batch_hydrate_auto_ria(used_ids),
                _batch_hydrate_new_auto_ria(new_ids),
            ),
            timeout=45.0,
        )
    except asyncio.TimeoutError:
        logger.warning("AR hydrate-for-sort timed out; falling back to interleave")
        return _build_interleaved_slots(
            auto_ria_ids=auto_ria_ids,
            olx_items=olx_items,
            telegram_items=telegram_items,
            limit=limit,
            sort_by=sort_by,
        )
    except Exception:
        logger.exception("AR hydrate-for-sort failed; falling back to interleave")
        return _build_interleaved_slots(
            auto_ria_ids=auto_ria_ids,
            olx_items=olx_items,
            telegram_items=telegram_items,
            limit=limit,
            sort_by=sort_by,
        )

    combined: list[ListingOut] = list(olx_items) + list(telegram_items)
    combined.extend(hydrated_used.values())
    combined.extend(hydrated_new.values())
    combined = dedupe_telegram_posts_in_pool(mark_duplicates_in_pool(combined))
    if filters is not None:
        combined = _filter_listings_by_brand_model(combined, filters)

    seen: set[str] = set()
    unique: list[ListingOut] = []
    for item in combined:
        if not item.id or item.id in seen:
            continue
        seen.add(item.id)
        unique.append(item)

    sorted_items = sort_listings(unique, sort_by)
    hydrated_raw = set(hydrated_used) | set(hydrated_new)

    slots: list[dict] = []
    for item in sorted_items:
        if len(slots) >= limit:
            break
        slots.append(_listing_to_slot(item))

    # AR без дати (гідрація не вдалась) — в кінець, у порядку API.
    for aid in auto_ria_ids:
        if len(slots) >= limit:
            break
        raw = aid[2:] if aid.startswith("n:") else aid
        if raw in hydrated_raw:
            continue
        if aid.startswith("n:"):
            slots.append({"s": "n", "i": raw})
        else:
            slots.append({"s": "r", "i": raw})

    return slots[:limit]


def _ar_listings_from_html_cards(
    auto_ria_ids: list[str],
    html_cards: dict[str, ListingOut] | None,
) -> list[ListingOut]:
    cards = html_cards or {}
    items: list[ListingOut] = []
    for aid in auto_ria_ids:
        raw = aid[2:] if aid.startswith("n:") else aid
        card = cards.get(raw) or cards.get(aid)
        if card is not None:
            items.append(card)
    return items


async def _build_vin_aware_slots(
    *,
    auto_ria_ids: list[str],
    ot_items: list[ListingOut],
    limit: int,
    sort_by: str,
) -> list[dict]:
    """Пул з VIN-dedup між AUTO.RIA та OLX/Telegram (канонічна картка — AUTO.RIA)."""
    from app.services.listings.duplicates import mark_duplicates_in_pool
    from app.services.search.pool_cache import (
        _batch_hydrate_auto_ria,
        _batch_hydrate_new_auto_ria,
    )

    hydrate_cap = min(max(limit, 0), _auto_ria_hydrate_cap(sort_by))
    used_ids, new_ids = _split_ar_ids_for_hydrate(auto_ria_ids, hydrate_cap)

    try:
        hydrated_used, hydrated_new = await asyncio.wait_for(
            asyncio.gather(
                _batch_hydrate_auto_ria(used_ids),
                _batch_hydrate_new_auto_ria(new_ids),
            ),
            timeout=45.0,
        )
    except (asyncio.TimeoutError, Exception):
        logger.warning("VIN-aware pool: AR hydrate failed, sorting OT sources only")
        hydrated_used, hydrated_new = {}, {}

    ar_items = list(hydrated_used.values()) + list(hydrated_new.values())
    merged = mark_duplicates_in_pool([*ot_items, *ar_items])
    merged = sort_listings(merged, sort_by)

    slots: list[dict] = []
    represented_ar: set[str] = set()
    for item in merged:
        if len(slots) >= limit:
            break
        slots.append(_listing_to_slot(item))
        lid = item.id or ""
        if lid.startswith("new_auto_ria_"):
            represented_ar.add("n:" + lid.removeprefix("new_auto_ria_"))
        elif lid.startswith("auto_ria_"):
            represented_ar.add(lid.removeprefix("auto_ria_"))

    for aid in auto_ria_ids:
        if len(slots) >= limit:
            break
        if aid in represented_ar:
            continue
        if aid.startswith("n:"):
            slots.append({"s": "n", "i": aid[2:]})
        else:
            slots.append({"s": "r", "i": aid})

    return slots[:limit]


def _split_ar_ids_for_hydrate(auto_ria_ids: list[str], limit: int) -> tuple[list[str], list[str]]:
    """Перші `limit` ID в API-порядку (вживані + нові interleaved), не «спочатку всі used»."""
    tagged = auto_ria_ids[: max(limit, 0)]
    used_ids = [aid for aid in tagged if not aid.startswith("n:")]
    new_ids = [aid[2:] for aid in tagged if aid.startswith("n:")]
    return used_ids, new_ids


def _make_ar_slots(auto_ria_ids: list[str], cards: dict[str, ListingOut] | None = None) -> list[dict]:
    cards = cards or {}
    slots = []
    for aid in auto_ria_ids:
        if aid.startswith("n:"):
            slot = {"s": "n", "i": aid[2:]}
            card = cards.get(aid) or cards.get(aid[2:])
            if card is not None:
                slot["d"] = card.model_dump(mode="json")
            slots.append(slot)
            continue
        slot = {"s": "r", "i": aid}
        card = cards.get(aid)
        if card is not None:
            slot["d"] = card.model_dump(mode="json")
        slots.append(slot)
    return slots


def _attach_html_cards(slots: list[dict], cards: dict[str, ListingOut] | None) -> list[dict]:
    if not cards:
        return slots
    for slot in slots:
        src = slot.get("s")
        if src not in ("r", "n") or "d" in slot:
            continue
        raw = str(slot.get("i") or "")
        key = f"n:{raw}" if src == "n" else raw
        card = cards.get(key)
        if card is not None:
            slot["d"] = card.model_dump(mode="json")
    return slots


def _slot_id(slot: dict) -> str:
    sid = slot.get("i") or (slot.get("d") or {}).get("id", "")
    return str(sid)


def _build_fair_blend_slots(
    *,
    auto_ria_ids: list[str],
    olx_items: list[ListingOut],
    telegram_items: list[ListingOut],
    imperiya_items: list[ListingOut] | None = None,
    udrive_items: list[ListingOut] | None = None,
    car_market_items: list[ListingOut] | None = None,
    auto_ria_beta_items: list[ListingOut] | None = None,
    lubeavto_items: list[ListingOut] | None = None,
    reono_items: list[ListingOut] | None = None,
    limit: int,
    sort_by: str = "newest",
) -> list[dict]:
    """Round-robin OLX → Car Market → Любе Авто → REONO → Імперія → uDrive → Telegram → AUTO.RIA; усередині кожного — sort_by."""
    imperiya_items = imperiya_items or []
    udrive_items = udrive_items or []
    car_market_items = car_market_items or []
    auto_ria_beta_items = auto_ria_beta_items or []
    lubeavto_items = lubeavto_items or []
    reono_items = reono_items or []
    batches: list[tuple[str, list[dict]]] = []
    if olx_items:
        batches.append(
            (
                "olx",
                [_listing_to_slot(item) for item in sort_listings(olx_items, sort_by)],
            )
        )
    if car_market_items:
        batches.append(
            (
                "car_market",
                [_listing_to_slot(item) for item in sort_listings(car_market_items, sort_by)],
            )
        )
    if auto_ria_beta_items:
        batches.append(
            (
                "auto_ria_beta",
                [_listing_to_slot(item) for item in sort_listings(auto_ria_beta_items, sort_by)],
            )
        )
    if lubeavto_items:
        batches.append(
            (
                "lubeavto",
                [_listing_to_slot(item) for item in sort_listings(lubeavto_items, sort_by)],
            )
        )
    if reono_items:
        batches.append(
            (
                "reono",
                [_listing_to_slot(item) for item in sort_listings(reono_items, sort_by)],
            )
        )
    if imperiya_items:
        batches.append(
            (
                "imperiya",
                [_listing_to_slot(item) for item in sort_listings(imperiya_items, sort_by)],
            )
        )
    if udrive_items:
        batches.append(
            (
                "udrive",
                [_listing_to_slot(item) for item in sort_listings(udrive_items, sort_by)],
            )
        )
    if telegram_items:
        sorted_tg = _sort_telegram_photos_first(sort_listings(telegram_items, sort_by))
        batches.append(("telegram", [_listing_to_slot(item) for item in sorted_tg]))
    if auto_ria_ids:
        batches.append(("auto_ria", _make_ar_slots(auto_ria_ids)))

    if not batches:
        return []
    if len(batches) == 1:
        return batches[0][1][:limit]

    batches = sorted(batches, key=lambda row: _SOURCE_BLEND_ORDER.get(row[0], 99))
    queues = {source: list(slots) for source, slots in batches}
    order = [source for source, _ in batches]
    merged: list[dict] = []
    seen_ids: set[str] = set()

    while len(merged) < limit:
        added = False
        for source in order:
            if len(merged) >= limit:
                break
            queue = queues[source]
            while queue:
                candidate = queue.pop(0)
                sid = _slot_id(candidate)
                if sid and sid in seen_ids:
                    continue
                if sid:
                    seen_ids.add(sid)
                merged.append(candidate)
                added = True
                break
        if not added:
            break

    return merged


def _build_interleaved_slots(
    *,
    auto_ria_ids: list[str],
    olx_items: list[ListingOut],
    telegram_items: list[ListingOut],
    limit: int,
    sort_by: str = "newest",
    imperiya_items: list[ListingOut] | None = None,
    udrive_items: list[ListingOut] | None = None,
    car_market_items: list[ListingOut] | None = None,
    auto_ria_beta_items: list[ListingOut] | None = None,
    lubeavto_items: list[ListingOut] | None = None,
    reono_items: list[ListingOut] | None = None,
) -> list[dict]:
    """Fallback: fair round-robin між джерелами (коли гідрація AR недоступна)."""
    return _build_fair_blend_slots(
        auto_ria_ids=auto_ria_ids,
        olx_items=olx_items,
        telegram_items=telegram_items,
        imperiya_items=imperiya_items,
        udrive_items=udrive_items,
        car_market_items=car_market_items,
        auto_ria_beta_items=auto_ria_beta_items,
        lubeavto_items=lubeavto_items,
        reono_items=reono_items,
        limit=limit,
        sort_by=sort_by,
    )


async def build_live_search_pool(
    filters: SearchFilters,
    *,
    sort_by: str,
    max_ids: int = SOURCE_POOL_CAP,
    keyword_refresh: bool = False,
    olx_enrich_details: bool = False,
    db=None,
) -> tuple[list[dict], int, int, list[SourceSearchStatus]]:
    """Build a slot-based live search pool.

    AUTO.RIA: collect IDs only (fast, no get_info calls).
    OLX/Telegram: fetch full listings as usual.
    Returns (slots, nav_total, market_total, source_statuses).
    """
    from app.services.search.brand_model_keywords import normalize_search_filters

    filters = normalize_search_filters(filters)
    from app.services.auto_ria.discover import discover_auto_ria
    from app.services.search.pool_cache import LIVE_POOL_SIZE as POOL_LIMIT, filter_auto_ria_ids_by_filters

    sources = sources_for_filters(filters)
    source_statuses: list[SourceSearchStatus] = []
    errors: list[Exception] = []

    auto_ria_ids: list[str] = []
    auto_ria_market_total = 0
    html_cards: dict[str, ListingOut] = {}
    olx_result = _empty_page(1, max_ids)
    imperiya_result = _empty_page(1, max_ids)
    udrive_result = _empty_page(1, max_ids)
    car_market_result = _empty_page(1, max_ids)
    beta_cursor: dict | None = None
    lubeavto_result = _empty_page(1, max_ids)
    reono_result = _empty_page(1, max_ids)
    telegram_result = _empty_page(1, max_ids)
    olx_error: str | None = None
    source_need = min(max(max_ids, 1), LIVE_SOURCE_FIRST_CAP)

    async def run_auto_ria():
        try:
            return await discover_auto_ria(
                filters,
                sort_by=sort_by,
                start_page=0,
                html_pages=1,
                need=AUTO_RIA_BETA_PAGE_SIZE,
                api_max_ids=min(max_ids, AUTO_RIA_ID_COLLECT_CAP),
                api_timeout=AUTO_RIA_POOL_TIMEOUT_SECONDS,
            )
        except AutoRiaError:
            raise
        except Exception as exc:
            logger.warning("AUTO.RIA discover failed: %s", exc)
            from app.services.auto_ria.discover import AutoRiaDiscoverResult

            return AutoRiaDiscoverResult(
                ids=[],
                market_total=0,
                fallback=True,
                error=str(exc),
            )

    async def run_olx():
        olx_timeout = olx_timeout_seconds(filters)
        try:
            async with acquire_olx_slot():
                result = await asyncio.wait_for(
                    _search_olx_body(
                        filters,
                        page=1,
                        per_page=source_need,
                        sort_by=sort_by,
                        enrich_details=olx_enrich_details,
                        use_cache=True,
                        cache_ttl_seconds=120,
                    ),
                    timeout=olx_timeout,
                )
            return result, None
        except asyncio.TimeoutError:
            return _empty_page(1, max_ids), f"таймаут {olx_timeout:.0f}s"
        except OlxError as exc:
            return _empty_page(1, max_ids), str(exc)
        except Exception as exc:
            return _empty_page(1, max_ids), str(exc)

    async def run_imperiya():
        timeout_s = pool_timeout_seconds(IMPERIYA_POOL_TIMEOUT_SECONDS, filters)
        try:
            return await asyncio.wait_for(
                _fetch_source_pool(
                    "imperiya",
                    filters,
                    need=source_need,
                    sort_by=sort_by,
                    keyword_refresh=keyword_refresh,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            return _empty_page(1, max_ids)
        except Exception as exc:
            logger.warning("Імперія Авто pool fetch failed: %s", exc)
            return _empty_page(1, max_ids)

    async def run_udrive():
        timeout_s = pool_timeout_seconds(UDRIVE_POOL_TIMEOUT_SECONDS, filters)
        try:
            return await asyncio.wait_for(
                _fetch_source_pool(
                    "udrive",
                    filters,
                    need=source_need,
                    sort_by=sort_by,
                    keyword_refresh=keyword_refresh,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            return _empty_page(1, max_ids)
        except Exception as exc:
            logger.warning("uDrive pool fetch failed: %s", exc)
            return _empty_page(1, max_ids)

    async def run_car_market():
        timeout_s = pool_timeout_seconds(CAR_MARKET_POOL_TIMEOUT_SECONDS, filters)
        try:
            return await asyncio.wait_for(
                fetch_car_market_pool(
                    filters,
                    need=source_need,
                    sort_by=sort_by,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            return _empty_page(1, max_ids)
        except Exception as exc:
            logger.warning("Car Market pool fetch failed: %s", exc)
            return _empty_page(1, max_ids)

    async def run_lubeavto():
        timeout_s = pool_timeout_seconds(LUBEAVTO_POOL_TIMEOUT_SECONDS, filters)
        try:
            return await asyncio.wait_for(
                fetch_lubeavto_pool(
                    filters,
                    need=source_need,
                    sort_by=sort_by,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            return _empty_page(1, max_ids)
        except Exception as exc:
            logger.warning("Любе Авто pool fetch failed: %s", exc)
            return _empty_page(1, max_ids)

    async def run_reono():
        timeout_s = pool_timeout_seconds(REONO_POOL_TIMEOUT_SECONDS, filters)
        try:
            return await asyncio.wait_for(
                fetch_reono_pool(
                    filters,
                    need=source_need,
                    sort_by=sort_by,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            return _empty_page(1, max_ids)
        except Exception as exc:
            logger.warning("REONO pool fetch failed: %s", exc)
            return _empty_page(1, max_ids)

    async def run_telegram():
        timeout_s = pool_timeout_seconds(TELEGRAM_POOL_TIMEOUT_SECONDS, filters)
        try:
            return await asyncio.wait_for(
                _fetch_source_pool(
                    "telegram",
                    filters,
                    need=TELEGRAM_POOL_CAP,
                    sort_by=sort_by,
                    keyword_refresh=keyword_refresh,
                    db=db,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            return _empty_page(1, TELEGRAM_POOL_CAP)
        except Exception as exc:
            logger.warning("Telegram pool fetch failed: %s", exc)
            return _empty_page(1, TELEGRAM_POOL_CAP)

    tasks: list = []
    task_order: list[str] = []
    if "auto_ria" in sources:
        tasks.append(asyncio.create_task(run_auto_ria()))
        task_order.append("auto_ria")
    if "olx" in sources:
        tasks.append(asyncio.create_task(run_olx()))
        task_order.append("olx")
    if "imperiya" in sources:
        tasks.append(asyncio.create_task(run_imperiya()))
        task_order.append("imperiya")
    if "udrive" in sources:
        tasks.append(asyncio.create_task(run_udrive()))
        task_order.append("udrive")
    if "car_market" in sources:
        tasks.append(asyncio.create_task(run_car_market()))
        task_order.append("car_market")
    if "lubeavto" in sources:
        tasks.append(asyncio.create_task(run_lubeavto()))
        task_order.append("lubeavto")
    if "reono" in sources:
        tasks.append(asyncio.create_task(run_reono()))
        task_order.append("reono")
    if "telegram" in sources:
        tasks.append(asyncio.create_task(run_telegram()))
        task_order.append("telegram")

    raw_results = await asyncio.gather(*tasks, return_exceptions=True)

    result_index = 0
    if "auto_ria" in task_order:
        res = raw_results[result_index]
        result_index += 1
        if isinstance(res, BaseException):
            errors.append(res)
            source_statuses.append(_failed_source_status("AUTO.RIA", res))
        else:
            auto_ria_ids = list(res.ids)
            auto_ria_market_total = int(res.market_total or 0)
            html_cards = dict(res.cards)
            beta_cursor = res.html_cursor
            source_statuses.append(
                SourceSearchStatus(
                    source="AUTO.RIA",
                    item_count=len(auto_ria_ids),
                    error=res.error,
                )
            )
            if res.fallback and not auto_ria_ids:
                errors.append(AutoRiaError(res.error or "AUTO.RIA недоступний"))

    if "olx" in task_order:
        res = raw_results[result_index]
        result_index += 1
        if isinstance(res, BaseException):
            olx_result = _empty_page(1, max_ids)
            failed = _failed_source_status("OLX", res)
            olx_error = failed.error
            olx_request = failed.request
        else:
            olx_result, olx_error = res
            olx_request = None
        source_statuses.append(
            SourceSearchStatus(
                source="OLX",
                item_count=len(olx_result.items),
                error=olx_error,
                request=olx_request,
            )
        )

    if "imperiya" in task_order:
        res = raw_results[result_index]
        result_index += 1
        if isinstance(res, BaseException):
            imperiya_result = _empty_page(1, max_ids)
            source_statuses.append(_failed_source_status("Імперія Авто", res))
        else:
            imperiya_result = res
            source_statuses.append(
                SourceSearchStatus(source="Імперія Авто", item_count=len(imperiya_result.items))
            )

    if "udrive" in task_order:
        res = raw_results[result_index]
        result_index += 1
        if isinstance(res, BaseException):
            udrive_result = _empty_page(1, max_ids)
            source_statuses.append(_failed_source_status("uDrive", res))
        else:
            udrive_result = res
            source_statuses.append(
                SourceSearchStatus(source="uDrive", item_count=len(udrive_result.items))
            )

    if "car_market" in task_order:
        res = raw_results[result_index]
        result_index += 1
        if isinstance(res, BaseException):
            car_market_result = _empty_page(1, max_ids)
            source_statuses.append(_failed_source_status("Car Market", res))
        else:
            car_market_result = res
            source_statuses.append(
                SourceSearchStatus(source="Car Market", item_count=len(car_market_result.items))
            )

    if "lubeavto" in task_order:
        res = raw_results[result_index]
        result_index += 1
        if isinstance(res, BaseException):
            lubeavto_result = _empty_page(1, max_ids)
            source_statuses.append(_failed_source_status("Любе Авто", res))
        else:
            lubeavto_result = res
            source_statuses.append(
                SourceSearchStatus(source="Любе Авто", item_count=len(lubeavto_result.items))
            )

    if "reono" in task_order:
        res = raw_results[result_index]
        result_index += 1
        if isinstance(res, BaseException):
            reono_result = _empty_page(1, max_ids)
            source_statuses.append(_failed_source_status("REONO", res))
        else:
            reono_result = res
            source_statuses.append(
                SourceSearchStatus(source="REONO", item_count=len(reono_result.items))
            )

    if "telegram" in task_order:
        res = raw_results[result_index]
        if isinstance(res, BaseException):
            telegram_result = _empty_page(1, TELEGRAM_POOL_CAP)
            source_statuses.append(_failed_source_status("Telegram", res))
        else:
            telegram_result = res
            source_statuses.append(
                SourceSearchStatus(source="Telegram", item_count=len(telegram_result.items))
            )

    # Raise if AUTO.RIA failed and it was the only source
    if errors and "auto_ria" in sources and len(sources) == 1:
        raise _pick_primary_error(errors)

    from app.services.auto_ria.catalog import model_filter_needs_post_filter
    from app.services.auto_ria.client import AutoRiaClient
    from app.services.listings.duplicates import dedupe_telegram_posts_in_pool, mark_duplicates_in_pool

    from app.services.search.advanced_filters import filter_listings_by_advanced

    brand_model_filter = bool((filters.brand or "").strip() or (filters.model or "").strip())
    model_post_filter = False
    if brand_model_filter and (filters.model or "").strip() and not html_cards:
        try:
            model_post_filter = await model_filter_needs_post_filter(AutoRiaClient(), filters)
        except Exception:
            # Не змогли підтвердити, що AUTO.RIA відфільтрувала модель —
            # перевіряємо самі, інакше в пул потрапить уся марка.
            model_post_filter = True
            logger.exception("model_post_filter check failed in pool build")

    if model_post_filter and auto_ria_ids:
        if html_cards:
            from app.services.telegram_channels.mapper import listing_out_matches_filters

            kept: list[str] = []
            missing: list[str] = []
            for aid in auto_ria_ids:
                raw = aid[2:] if aid.startswith("n:") else aid
                card = html_cards.get(raw)
                if card is None:
                    missing.append(aid)
                elif listing_out_matches_filters(card, filters):
                    kept.append(aid)
            if missing:
                missing = await filter_auto_ria_ids_by_filters(
                    missing[:AR_MODEL_POST_FILTER_CAP], filters
                )
                kept.extend(missing)
            auto_ria_ids = kept
        else:
            capped = auto_ria_ids[:AR_MODEL_POST_FILTER_CAP]
            auto_ria_ids = await filter_auto_ria_ids_by_filters(capped, filters)

    olx_filtered = _filter_listings_by_brand_model(list(olx_result.items), filters)
    imperiya_filtered = _filter_listings_by_brand_model(list(imperiya_result.items), filters)
    udrive_filtered = _filter_listings_by_brand_model(list(udrive_result.items), filters)
    car_market_filtered = _filter_listings_by_brand_model(list(car_market_result.items), filters)
    lubeavto_filtered = _filter_listings_by_brand_model(list(lubeavto_result.items), filters)
    reono_filtered = _filter_listings_by_brand_model(list(reono_result.items), filters)
    telegram_filtered = _sort_telegram_photos_first(
        _filter_listings_by_brand_model(list(telegram_result.items), filters)
    )

    if _has_published_filter(filters):
        olx_filtered = _filter_listings_by_published_filters(olx_filtered, filters)
        imperiya_filtered = _filter_listings_by_published_filters(imperiya_filtered, filters)
        udrive_filtered = _filter_listings_by_published_filters(udrive_filtered, filters)
        car_market_filtered = _filter_listings_by_published_filters(car_market_filtered, filters)
        lubeavto_filtered = _filter_listings_by_published_filters(lubeavto_filtered, filters)
        reono_filtered = _filter_listings_by_published_filters(reono_filtered, filters)
        telegram_filtered = _filter_listings_by_published_filters(telegram_filtered, filters)
        if auto_ria_ids:
            auto_ria_ids = await _filter_auto_ria_ids_by_published(auto_ria_ids, filters)

    # VIN-дублі між OLX / Car Market / Імперія / uDrive / Telegram — в одному пулі.
    ot_merged = mark_duplicates_in_pool(
        dedupe_telegram_posts_in_pool(
            sort_listings(
                list(olx_filtered)
                + list(car_market_filtered)
                + list(lubeavto_filtered)
                + list(reono_filtered)
                + list(imperiya_filtered)
                + list(udrive_filtered)
                + list(telegram_filtered),
                sort_by,
            ),
        ),
    )
    ot_merged = filter_listings_by_advanced(ot_merged, filters)
    olx_sorted = [item for item in ot_merged if (item.source or "").lower() == "olx"]
    car_market_sorted = [item for item in ot_merged if (item.source or "").lower() == "car_market"]
    lubeavto_sorted = [item for item in ot_merged if (item.source or "").lower() == "lubeavto"]
    reono_sorted = [item for item in ot_merged if (item.source or "").lower() == "reono"]
    imperiya_sorted = [item for item in ot_merged if (item.source or "").lower() == "imperiya"]
    udrive_sorted = [item for item in ot_merged if (item.source or "").lower() == "udrive"]
    telegram_sorted = [item for item in ot_merged if (item.source or "").lower() == "telegram"]

    if auto_ria_ids and (
        olx_sorted
        or car_market_sorted
        or lubeavto_sorted
        or reono_sorted
        or imperiya_sorted
        or udrive_sorted
        or telegram_sorted
    ):
        ar_html_items = _ar_listings_from_html_cards(auto_ria_ids, html_cards)
        if ar_html_items:
            merged = mark_duplicates_in_pool([*ot_merged, *ar_html_items])
            slots = [
                _listing_to_slot(item)
                for item in sort_listings(merged, sort_by)[:POOL_LIMIT]
            ]
            represented: set[str] = set()
            for slot in slots:
                if slot.get("s") == "n" and slot.get("i"):
                    represented.add(f"n:{slot['i']}")
                elif slot.get("s") == "r" and slot.get("i"):
                    represented.add(str(slot["i"]))
            for aid in auto_ria_ids:
                if len(slots) >= POOL_LIMIT:
                    break
                if aid in represented:
                    continue
                slots.extend(_make_ar_slots([aid], html_cards)[:1])
        else:
            slots = await _build_vin_aware_slots(
                auto_ria_ids=auto_ria_ids,
                ot_items=ot_merged,
                limit=POOL_LIMIT,
                sort_by=sort_by,
            )
    elif auto_ria_ids and sort_by in ("newest", "published_desc", "published_asc"):
        slots = _make_ar_slots(auto_ria_ids, html_cards)[:POOL_LIMIT]
    elif auto_ria_ids:
        slots = await _build_globally_sorted_slots(
            auto_ria_ids=auto_ria_ids,
            olx_items=[],
            telegram_items=[],
            limit=POOL_LIMIT,
            sort_by=sort_by,
            filters=filters,
        )
    else:
        if sort_by in _DATE_SORT_KEYS:
            from app.services.listings.duplicates import dedupe_telegram_posts_in_pool

            merged = dedupe_telegram_posts_in_pool(ot_merged)
            slots = [
                _listing_to_slot(item)
                for item in sort_listings(merged, sort_by)[:POOL_LIMIT]
            ]
        else:
            slots = _build_interleaved_slots(
                auto_ria_ids=[],
                olx_items=olx_sorted,
                telegram_items=telegram_sorted,
                imperiya_items=imperiya_sorted,
                udrive_items=udrive_sorted,
                car_market_items=car_market_sorted,
                lubeavto_items=lubeavto_sorted,
                reono_items=reono_sorted,
                limit=POOL_LIMIT,
                sort_by=sort_by,
            )

    slots = _attach_html_cards(slots, html_cards)

    nav_total = len(slots)
    extra = 0
    ar_catalog = int(auto_ria_market_total or 0)
    cursor_exhausted = bool(beta_cursor and beta_cursor.get("exhausted"))
    if ar_catalog > len(auto_ria_ids) and not cursor_exhausted:
        extra = ar_catalog - len(auto_ria_ids)
        nav_total += extra

    # total = що можна гортати. market_total — каталог AUTO.RIA для HTML-extend.
    market_total = ar_catalog if extra else nav_total

    if brand_model_filter:
        source_statuses = [
            SourceSearchStatus(
                source=row.source,
                item_count=(
                    auto_ria_market_total
                    if row.source == "AUTO.RIA"
                    else len(olx_sorted)
                    if row.source == "OLX"
                    else len(car_market_sorted)
                    if row.source == "Car Market"
                    else len(lubeavto_sorted)
                    if row.source == "Любе Авто"
                    else len(reono_sorted)
                    if row.source == "REONO"
                    else len(imperiya_sorted)
                    if row.source == "Імперія Авто"
                    else len(udrive_sorted)
                    if row.source == "uDrive"
                    else len(telegram_sorted)
                    if row.source == "Telegram"
                    else row.item_count
                ),
                error=row.error,
                request=row.request,
            )
            for row in source_statuses
        ]

    await _notify_partial_source_failures(source_statuses, filters)

    return slots, nav_total, market_total, source_statuses, beta_cursor
