from __future__ import annotations

import asyncio
import json
import logging
import random

logger = logging.getLogger(__name__)

from app.schemas.schemas import PaginatedListings, SearchFilters
from app.services.auto_ria.cache import get_or_fetch
from app.services.auto_ria.mapper import sort_listings
from app.services.olx.brand_slugs import (
    brand_model_forces_text_search,
    brand_uses_olx_text_search,
    compose_olx_text_query,
)
from app.services.olx.client import OlxClient
from app.services.olx.constants import MAX_DELAY, MIN_DELAY, OFFERS_API_LIMIT
from app.services.olx.mapper import filters_to_olx_params, olx_listing_to_listing_out
from app.services.olx.parser import (
    OlxListing,
    OlxSearchParams,
    apply_details_to_listing,
    build_search_url,
    has_next_page,
    html_looks_like_results_page,
    html_is_blocked_or_empty_shell,
    listing_needs_enrichment,
    merge_olx_listing_fields,
    parse_listing_page,
    passes_olx_filters,
)
from app.services.olx.errors import OlxError, is_olx_listing_gone
from app.services.search.concurrency import acquire_olx_slot
from app.services.telegram.admin_alerts import notify_admin_parsing_error


def _switch_params_to_text_query(params: OlxSearchParams, filters: SearchFilters) -> OlxSearchParams:
    """Fallback, коли /brand/model/ на OLX дає 404 → /q-{brand}/ або /q-mersedes-gla/."""
    brand = (filters.brand or "").strip()
    model = (filters.model or "").strip()
    if not brand and not model:
        return params
    query = compose_olx_text_query(brand, model)
    if query:
        params.text_query = query
    elif brand:
        params.text_query = brand
    elif model:
        params.text_query = model
    if brand:
        params.brand_label = brand
    if model:
        params.model_label = model
    params.brand = None
    params.model = None
    return params


def _olx_text_query(filters: SearchFilters, params: OlxSearchParams) -> str | None:
    """Один текстовий запит для /q-/ пошуку. OLX сам розуміє варіанти написань."""
    if not params.text_query:
        return None
    return params.text_query


def _listing_dedupe_key(listing: OlxListing) -> str:
    if listing.listing_id:
        return f"id:{listing.listing_id}"
    if listing.url:
        return f"url:{listing.url.split('?', 1)[0].rstrip('/')}"
    return f"title:{(listing.title or '').strip().lower()}"


def _olx_collect_target(
    *,
    page: int,
    per_page: int,
    needs_post_filter: bool,
    has_text_query: bool = False,
    has_remote_filters: bool = False,
    pool_mode: bool = False,
) -> int:
    """Скільки оголошень потрібно зібрати з OLX перед пост-фільтром."""
    from app.services.olx.constants import (
        OLX_LIVE_POOL_CAP_NO_BRAND,
        OLX_LIVE_POOL_CAP_WITH_BRAND,
    )

    # Live-pool передає per_page=500 — не роздуваємо target від цього числа.
    if pool_mode:
        base = OLX_LIVE_POOL_CAP_WITH_BRAND
        if has_remote_filters:
            return base
        if has_text_query or needs_post_filter:
            return base + 40
        return base

    end = max(page, 1) * per_page
    if has_remote_filters:
        return end + max(min(per_page, 40), 16)
    if has_text_query:
        return end + max(per_page, 40)
    if needs_post_filter:
        return end + max(per_page, 24)
    return end + max(per_page // 2, 12)


def _olx_max_scan_pages(
    *,
    collect_target: int,
    needs_post_filter: bool,
    pool_size: bool,
    has_text_query: bool = False,
    has_remote_filters: bool = False,
) -> int:
    from app.services.olx.constants import OLX_MAX_SCAN_PAGES, OLX_POOL_MAX_SCAN_PAGES, OLX_RESULTS_PER_PAGE

    cap = OLX_POOL_MAX_SCAN_PAGES if pool_size else OLX_MAX_SCAN_PAGES
    raw_est = collect_target
    if needs_post_filter and not has_remote_filters:
        raw_est = collect_target + OLX_RESULTS_PER_PAGE
    pages = (raw_est + OLX_RESULTS_PER_PAGE - 1) // OLX_RESULTS_PER_PAGE
    return min(max(int(pages), 1), cap)


def _olx_pool_scan_limits(
    filters: SearchFilters,
    *,
    need: int,
    pool_mode: bool,
) -> tuple[int, int | None]:
    """Обмежує глибину скану OLX для live-pool."""
    from app.services.olx.constants import (
        OLX_LIVE_POOL_CAP_NO_BRAND,
        OLX_LIVE_POOL_CAP_WITH_BRAND,
        OLX_POOL_MAX_SCAN_PAGES,
    )

    if not pool_mode:
        return need, None
    brand = (filters.brand or "").strip()
    model = (filters.model or "").strip()
    if brand or model:
        return min(need, OLX_LIVE_POOL_CAP_WITH_BRAND), OLX_POOL_MAX_SCAN_PAGES
    return min(need, OLX_LIVE_POOL_CAP_NO_BRAND), min(3, OLX_POOL_MAX_SCAN_PAGES)


async def _fetch_olx_search_html(
    client: OlxClient,
    params: OlxSearchParams,
    filters: SearchFilters,
    *,
    page: int,
) -> tuple[str, OlxSearchParams, str]:
    url = build_search_url(params, page=page)
    try:
        html = await client.fetch_html(url)
        return html, params, url
    except OlxError as exc:
        if (
            is_olx_listing_gone(exc.status_code)
            and exc.status_code == 404
            and not params.text_query
            and (filters.brand or filters.model)
        ):
            bad_url = url
            params = _switch_params_to_text_query(params, filters)
            url = build_search_url(params, page=page)
            try:
                html = await client.fetch_html(url)
                return html, params, url
            except OlxError as retry_exc:
                await notify_admin_parsing_error(
                    source="OLX",
                    error=f"OLX 404 і після fallback: {retry_exc}",
                    url=url,
                    details=f"Перший URL: {bad_url}",
                )
                raise
        if is_olx_listing_gone(exc.status_code):
            # 404/410 — не спамимо в Telegram (зняте оголошення або порожній шлях)
            pass
        raise


async def _collect_from_params(
    client: OlxClient,
    params: OlxSearchParams,
    filters: SearchFilters,
    *,
    start_page: int,
    target_count: int,
    enrich_sem: asyncio.Semaphore,
    seen: set[str],
    enrich_details: bool = True,
) -> list[OlxListing]:
    """Збирає оголошення з одного набору params (path або /q-/)."""
    collected: list[OlxListing] = []
    pages_scanned = 0
    active = params

    async def enrich_listing(listing: OlxListing) -> OlxListing:
        if not listing.url:
            return listing
        async with enrich_sem:
            # Спочатку внутрішній JSON /api/v1/offers/{id}/ — без HTML.
            if listing.listing_id:
                try:
                    api_full = await client.fetch_offer_by_id(listing.listing_id)
                except Exception:
                    api_full = None
                if api_full is not None:
                    merge_olx_listing_fields(listing, api_full)
                    if not listing_needs_enrichment(listing, active):
                        return listing
            await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
            details = await client.fetch_listing_details(listing.url)
        apply_details_to_listing(listing, details)
        return listing

    while pages_scanned < active.max_pages and len(collected) < target_count:
        current_page = start_page + pages_scanned
        html = ""
        url = f"olx-api://offers?page={current_page}"
        page_listings: list[OlxListing] = []
        used_api = False

        # API-first: швидший JSON з тими ж filter_* що й у HTML URL.
        try:
            api_listings = await client.fetch_offers_api(active, page=current_page)
            if api_listings:
                page_listings = api_listings
                used_api = True
        except Exception:
            page_listings = []

        if not page_listings:
            try:
                html, active, url = await _fetch_olx_search_html(
                    client, active, filters, page=current_page
                )
            except OlxError as exc:
                if is_olx_listing_gone(exc.status_code) and pages_scanned > 0:
                    break
                if pages_scanned == 0:
                    raise
                pages_scanned += 1
                continue

            try:
                page_listings = await asyncio.to_thread(parse_listing_page, html)
            except Exception as exc:
                message = f"Виняток при парсингу сторінки видачі OLX: {exc}"
                await notify_admin_parsing_error(
                    source="OLX",
                    error=message,
                    url=url,
                    details=type(exc).__name__,
                )
                raise OlxError("Помилка парсингу OLX") from exc

            if not page_listings and pages_scanned == 0 and html_looks_like_results_page(html):
                await asyncio.sleep(1.5)
                try:
                    html, active, url = await _fetch_olx_search_html(
                        client, active, filters, page=current_page
                    )
                    page_listings = await asyncio.to_thread(parse_listing_page, html)
                except OlxError:
                    page_listings = []
                except Exception:
                    page_listings = []

        if not page_listings and pages_scanned == 0 and html and html_looks_like_results_page(html):
            if html_is_blocked_or_empty_shell(html):
                logger.warning(
                    "OLX HTML shell (blocked/empty), retrying page=%s url=%s transport=%s",
                    current_page,
                    url[:120],
                    getattr(client, "_transport_label", "?"),
                )
                await asyncio.sleep(2.0)
                try:
                    html, active, url = await _fetch_olx_search_html(
                        client, active, filters, page=current_page
                    )
                    page_listings = await asyncio.to_thread(parse_listing_page, html)
                except OlxError:
                    page_listings = []
                except Exception:
                    page_listings = []
            elif not page_listings:
                await notify_admin_parsing_error(
                    source="OLX",
                    error="Сторінка видачі OLX завантажена, але оголошення не розпарсились",
                    url=url,
                    details="API-first і HTML не дали оголошень — перевірте селектори/API",
                )
        if not page_listings:
            break

        candidates: list[OlxListing] = [
            listing for listing in page_listings if passes_olx_filters(listing, active)
        ]
        to_enrich = [
            listing for listing in candidates if listing_needs_enrichment(listing, active)
        ]
        if to_enrich and enrich_details:
            await asyncio.gather(*(enrich_listing(listing) for listing in to_enrich))

        for listing in candidates:
            if not passes_olx_filters(listing, active):
                continue
            key = _listing_dedupe_key(listing)
            if key in seen:
                continue
            seen.add(key)
            collected.append(listing)
            if len(collected) >= target_count:
                break

        pages_scanned += 1
        if not has_next_page(
            html,
            current_page,
            page_listings_count=len(page_listings),
            api_page_limit=OFFERS_API_LIMIT,
        ):
            break
        # API швидший — коротша пауза між сторінками
        delay_lo = MIN_DELAY if not used_api else min(MIN_DELAY, 0.15)
        delay_hi = MAX_DELAY if not used_api else min(MAX_DELAY, 0.35)
        await asyncio.sleep(random.uniform(delay_lo, delay_hi))

    return collected


def _cache_key(
    filters: SearchFilters,
    *,
    page: int,
    per_page: int,
    sort_by: str,
    enrich_details: bool = True,
) -> str:
    payload = {
        "source": "olx",
        "filters": filters.model_dump(mode="json"),
        "page": page,
        "per_page": per_page,
        "sort_by": sort_by,
        "enrich": enrich_details,
        "olx_q": "api-first-filters-v3-noncar",
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=False)


async def _search_olx_uncached(
    filters: SearchFilters,
    *,
    page: int = 1,
    per_page: int = 20,
    sort_by: str = "newest",
    enrich_details: bool = True,
) -> PaginatedListings:
    """Виконує OLX-пошук: спершу займає слот семафора, потім сканує сторінки.

    Важливо: acquire_olx_slot() НЕ входить у wait_for зовнішнього таймауту,
    тому час очікування в черзі не «з'їдає» бюджет на реальне сканування.
    """
    async with acquire_olx_slot():
        return await _search_olx_body(
            filters,
            page=page,
            per_page=per_page,
            sort_by=sort_by,
            enrich_details=enrich_details,
        )


async def _search_olx_body(
    filters: SearchFilters,
    *,
    page: int = 1,
    per_page: int = 20,
    sort_by: str = "newest",
    enrich_details: bool = True,
    use_cache: bool = False,
    cache_ttl_seconds: int = 120,
) -> PaginatedListings:
    """Ядро OLX-пошуку (без семафора). Live/monitor можуть ділити process-cache."""
    if use_cache:
        key = _cache_key(
            filters,
            page=page,
            per_page=per_page,
            sort_by=sort_by,
            enrich_details=enrich_details,
        )
        return await get_or_fetch(
            key,
            lambda: _search_olx_body(
                filters,
                page=page,
                per_page=per_page,
                sort_by=sort_by,
                enrich_details=enrich_details,
                use_cache=False,
            ),
            ttl_seconds=cache_ttl_seconds,
        )

    page = max(page, 1)
    per_page = max(per_page, 1)

    params = filters_to_olx_params(filters, max_pages=2)
    brand = (filters.brand or "").strip()
    model = (filters.model or "").strip()
    if (
        brand
        and not params.text_query
        and (brand_uses_olx_text_search(brand) or brand_model_forces_text_search(brand, model))
    ):
        params = _switch_params_to_text_query(params, filters)

    needs_pf = params.needs_post_filter()
    has_tq = bool(params.text_query)
    has_remote = params.has_remote_filters()
    pool_mode = per_page >= 80
    collect_target = _olx_collect_target(
        page=page if not pool_mode else 1,
        per_page=per_page,
        needs_post_filter=needs_pf,
        has_text_query=has_tq,
        has_remote_filters=has_remote,
        pool_mode=pool_mode,
    )
    scan_need, page_cap = _olx_pool_scan_limits(filters, need=collect_target, pool_mode=pool_mode)
    collect_target = scan_need
    if pool_mode:
        collect_target = min(collect_target, per_page)

    params.max_pages = _olx_max_scan_pages(
        collect_target=collect_target,
        needs_post_filter=needs_pf,
        pool_size=pool_mode,
        has_text_query=has_tq,
        has_remote_filters=has_remote,
    )
    if page_cap is not None:
        params.max_pages = min(params.max_pages, page_cap)

    enrich_sem = asyncio.Semaphore(3)
    seen: set[str] = set()
    collected: list[OlxListing] = []

    text_query = _olx_text_query(filters, params)
    if text_query:
        params.text_query = text_query

    async with OlxClient() as client:
        collected = await _collect_from_params(
            client,
            params,
            filters,
            start_page=1,
            target_count=collect_target,
            enrich_sem=enrich_sem,
            seen=seen,
            enrich_details=enrich_details,
        )

    items = [
        olx_listing_to_listing_out(
            listing,
            brand_hint=filters.brand or "",
            model_hint=filters.model or "",
        )
        for listing in collected
    ]
    from app.services.search.category import listing_matches_category

    if filters.category and filters.category != "all":
        items = [item for item in items if listing_matches_category(item, filters.category)]
    items = sort_listings(items, sort_by)

    slice_start = 0 if pool_mode else (page - 1) * per_page
    slice_end = slice_start + per_page
    page_items = items[slice_start:slice_end]
    total = len(items)
    pages = max((total + per_page - 1) // per_page, 1 if page_items else 0)

    return PaginatedListings(
        items=page_items,
        total=total,
        page=page,
        per_page=per_page,
        pages=pages,
    )


async def search_olx(
    filters: SearchFilters,
    *,
    page: int = 1,
    per_page: int = 20,
    sort_by: str = "newest",
    use_cache: bool = True,
    cache_ttl_seconds: int = 120,
    enrich_details: bool = True,
) -> PaginatedListings:
    if not use_cache:
        return await _search_olx_uncached(
            filters,
            page=page,
            per_page=per_page,
            sort_by=sort_by,
            enrich_details=enrich_details,
        )

    key = _cache_key(
        filters,
        page=page,
        per_page=per_page,
        sort_by=sort_by,
        enrich_details=enrich_details,
    )
    return await get_or_fetch(
        key,
        lambda: _search_olx_uncached(
            filters,
            page=page,
            per_page=per_page,
            sort_by=sort_by,
            enrich_details=enrich_details,
        ),
        ttl_seconds=cache_ttl_seconds,
    )
