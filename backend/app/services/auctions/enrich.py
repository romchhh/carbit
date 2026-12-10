"""Підвантаження повної картки аукціону (галерея + деталі) при відкритті модалки."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.schemas.schemas import ListingOut
from app.services.auctions import copart as copart_mod
from app.services.auctions import iaai as iaai_mod
from app.services.auctions.mapper import copart_lot_to_listing, iaai_lot_to_listing
from app.services.search.http_proxy import (
    auction_proxy_country,
    httpx_proxy_kwargs,
    invalidate_sticky_proxy,
    is_proxy_tunnel_failure,
    resolve_auction_proxy_url,
)

logger = logging.getLogger(__name__)


def _inventory_id_from_listing(listing_id: str, source_data: dict[str, Any] | None) -> str | None:
    sd = source_data if isinstance(source_data, dict) else {}
    raw = str(sd.get("inventory_id") or "").strip()
    if raw:
        return raw
    if listing_id.startswith("iaai_"):
        return listing_id.removeprefix("iaai_").replace("-", "~", 1)
    return None


def _copart_lot_number(listing: ListingOut) -> str | None:
    sd = listing.source_data if isinstance(listing.source_data, dict) else {}
    raw = str(sd.get("lot_number") or "").strip()
    if raw:
        return raw
    if listing.id.startswith("copart_"):
        return listing.id.removeprefix("copart_").strip() or None
    return None


def _vin_quality(vin: str | None) -> int:
    """Більше = краще (менше зірочок / довше)."""
    text = (vin or "").strip().upper()
    if not text:
        return -1
    return len(text) - text.count("*") * 3


def _as_positive(value: Any) -> float | None:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _pick_vin(*candidates: str | None) -> str | None:
    best: str | None = None
    best_q = -1
    for raw in candidates:
        text = (raw or "").strip().upper() or None
        q = _vin_quality(text)
        if q > best_q:
            best = text
            best_q = q
    return best


def _merge_listing(base: ListingOut, enriched: ListingOut) -> ListingOut:
    """Деталі доповнюють картку зі списку, не затирають уже відоме."""
    base_sd = dict(base.source_data or {})
    enrich_sd = dict(enriched.source_data or {})
    merged_sd = {**base_sd, **{k: v for k, v in enrich_sd.items() if v not in (None, "", [], {})}}

    images = list(enriched.images or [])
    for url in base.images or []:
        if url and url not in images:
            images.append(url)

    price = enriched.price if enriched.price and enriched.price > 0 else base.price
    # Якщо enrich дав ставку — це вже не ACV-орієнтир.
    if enriched.price and enriched.price > 0 and not (enriched.source_data or {}).get("price_is_acv"):
        merged_sd["price_is_acv"] = False
        if merged_sd.get("current_bid") in (None, "", 0) and price > 0:
            merged_sd["current_bid"] = price
    elif base_sd.get("price_is_acv") and not (enriched.price and enriched.price > 0):
        merged_sd["price_is_acv"] = True

    # Дата торгів зі списку часто вже є — не затираємо порожнім з detail.
    if not merged_sd.get("auction_datetime") and base_sd.get("auction_datetime"):
        merged_sd["auction_datetime"] = base_sd.get("auction_datetime")

    # Не повертаємо ACV-флаг, якщо вже є жива ставка.
    if _as_positive(merged_sd.get("current_bid")) or _as_positive(merged_sd.get("high_bid")):
        merged_sd["price_is_acv"] = False

    vin = _pick_vin(enriched.vin, base.vin)

    payload = base.model_dump()
    payload.update(
        {
            "title": enriched.title or base.title,
            "brand": enriched.brand or base.brand,
            "model": enriched.model or base.model,
            "year": enriched.year or base.year,
            "price": price,
            "mileage": enriched.mileage or base.mileage,
            "fuel": enriched.fuel or base.fuel,
            "transmission": enriched.transmission or base.transmission,
            "region": enriched.region if enriched.region and enriched.region != "США" else base.region,
            "description": enriched.description or base.description,
            "images": images or base.images,
            "vin": vin,
            "engine_volume_l": enriched.engine_volume_l or base.engine_volume_l,
            "seller_name": enriched.seller_name or base.seller_name,
            "source_data": merged_sd,
            "had_accident": enriched.had_accident
            if enriched.had_accident is not None
            else base.had_accident,
            "usa_import": True,
        }
    )
    return ListingOut.model_validate(payload)


async def _enrich_iaai(listing: ListingOut) -> ListingOut:
    sd = listing.source_data if isinstance(listing.source_data, dict) else {}
    inventory_id = _inventory_id_from_listing(listing.id, sd)
    if not inventory_id:
        return listing

    proxy = await resolve_auction_proxy_url(sticky=True)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.iaai.com/Search",
    }

    async def _fetch(p: str | None) -> dict[str, Any] | None:
        async with httpx.AsyncClient(
            headers=headers,
            follow_redirects=True,
            trust_env=False,
            **httpx_proxy_kwargs(p),
        ) as client:
            # Короткий warmup достатній для cookies; деталі — окремий GET.
            try:
                await client.get(iaai_mod.BASE, timeout=8.0)
            except Exception:
                pass
            return await iaai_mod.fetch_detail(client, inventory_id, timeout=25.0)

    detail: dict[str, Any] | None = None
    try:
        detail = await _fetch(proxy)
    except Exception as exc:
        logger.warning("IAAI enrich failed id=%s: %s", inventory_id, exc)
        if proxy and is_proxy_tunnel_failure(exc):
            invalidate_sticky_proxy(country=auction_proxy_country())
            try:
                detail = await _fetch(await resolve_auction_proxy_url(sticky=True))
            except Exception as retry_exc:
                logger.warning("IAAI enrich retry failed id=%s: %s", inventory_id, retry_exc)
                return listing
        else:
            return listing

    if not detail or detail.get("error"):
        return listing

    lot = {
        "inventory_id": inventory_id,
        "salvage_id": detail.get("salvage_id") or sd.get("salvage_id"),
        "stock_number": detail.get("stock_number") or sd.get("stock_number"),
        "year": detail.get("year"),
        "make": detail.get("make"),
        "model": detail.get("model"),
        "series": detail.get("series"),
        "name": detail.get("name"),
        "vin": detail.get("vin"),
        "branch": detail.get("branch"),
        "odometer": detail.get("odometer"),
        "odometer_brand": detail.get("odometer_brand"),
        "damage": detail.get("primary_damage"),
        "acv": detail.get("acv") or sd.get("acv"),
        "photo": detail.get("photo"),
        "url": listing.url,
        "auction_datetime": sd.get("auction_datetime"),
        "run_and_drive": sd.get("run_and_drive"),
        "keys": sd.get("keys"),
        "detail": detail,
    }
    mapped = iaai_lot_to_listing(lot)
    if not mapped:
        return listing
    merged = _merge_listing(listing, mapped)
    sd_out = dict(merged.source_data or {})
    sd_out["details_enriched"] = True
    sd_out["gallery_enriched"] = bool(merged.images) and len(merged.images or []) > 1
    return merged.model_copy(update={"source_data": sd_out})


async def _enrich_copart(listing: ListingOut) -> ListingOut:
    lot_no = _copart_lot_number(listing)
    if not lot_no:
        return listing

    proxy = await resolve_auction_proxy_url(sticky=True)
    images, details, err = await copart_mod.fetch_lot_enrichment(lot_no, proxy=proxy)
    should_retry = bool(
        proxy
        and (
            (err and is_proxy_tunnel_failure(err))
            or (err and err.startswith("copart_http_"))
            or (not images and not details and err)
        )
    )
    if should_retry:
        invalidate_sticky_proxy(country=auction_proxy_country())
        proxy2 = await resolve_auction_proxy_url(sticky=True)
        images, details, err = await copart_mod.fetch_lot_enrichment(lot_no, proxy=proxy2)

    mapped: ListingOut | None = None
    if isinstance(details, dict) and details:
        # lotdetails вже у форматі Solr-полів (ln/fv/…).
        if details.get("images") is None and images:
            details = {**details, "images": images}
        mapped = copart_lot_to_listing(details)

    if mapped:
        if images:
            mapped = mapped.model_copy(update={"images": images or mapped.images})
        merged = _merge_listing(listing, mapped)
        sd = dict(merged.source_data or {})
        sd["gallery_enriched"] = bool(images)
        sd["details_enriched"] = True
        return merged.model_copy(update={"source_data": sd})

    if not images:
        return listing

    sd = dict(listing.source_data or {})
    sd["gallery_enriched"] = True
    payload = listing.model_dump()
    payload["images"] = images
    payload["source_data"] = sd
    return ListingOut.model_validate(payload)


async def enrich_auction_listing(listing: ListingOut) -> ListingOut:
    source = (listing.source or "").strip().lower()
    if source == "iaai":
        return await _enrich_iaai(listing)
    if source == "copart":
        return await _enrich_copart(listing)
    return listing
