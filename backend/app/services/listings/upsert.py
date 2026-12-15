from __future__ import annotations

from app.core.timezone import as_kyiv, now_kyiv

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models.models import Listing, Source
from app.schemas.schemas import ListingOut
from app.services.listings.duplicates import find_duplicate_of, listing_vin_for_dedup
from app.services.vin import extract_vin, is_valid_vin


def _merge_published_at(existing, incoming):
    """Create-date: беремо старішу відому дату.

    Day-bucket / «сьогодні» з API не повинен піднімати серпневий published_at;
    бамп живе в refreshed_at (_merge_refreshed_at → max).
    """
    if incoming is None:
        return existing
    if existing is None:
        return incoming
    try:
        return min(as_kyiv(existing), as_kyiv(incoming))
    except Exception:
        return incoming or existing


def _merge_refreshed_at(existing, incoming):
    """Не затираємо refreshed_at порожнім HTML; лишаємо найсвіжіший сигнал бампу."""
    if incoming is None:
        return existing
    if existing is None:
        return incoming
    try:
        return max(as_kyiv(existing), as_kyiv(incoming))
    except Exception:
        return incoming or existing


def _parse_source(value: str) -> Source:
    try:
        return Source(value)
    except ValueError:
        return Source.auto_ria


def _external_id(listing_id: str) -> str:
    for prefix in (
        "auto_ria_",
        "olx_",
        "telegram_",
        "imperiya_",
        "udrive_",
        "copart_",
        "iaai_",
        "car_market_",
        "lubeavto_",
        "reono_",
    ):
        if listing_id.startswith(prefix):
            return listing_id.removeprefix(prefix)
    return listing_id


def _merge_source_data(
    existing: dict | None,
    incoming: dict | None,
) -> dict | None:
    base = dict(existing or {}) if isinstance(existing, dict) else {}
    patch = dict(incoming or {}) if isinstance(incoming, dict) else {}
    if not base and not patch:
        return None
    merged = {**base}
    for key, value in patch.items():
        if value in (None, "", [], {}):
            continue
        merged[key] = value
    return merged or None


def _append_price_history(listing: Listing, new_price: int, currency: str) -> list:
    history = list(listing.price_history or [])
    if listing.price and int(listing.price) != int(new_price):
        history.append(
            {
                "price": int(listing.price),
                "currency": listing.currency or currency,
                "at": now_kyiv().isoformat(),
            }
        )
    return history[-30:]


async def upsert_listing(db: AsyncSession, data: ListingOut) -> Listing:
    listing = await db.get(Listing, data.id)
    raw = (data.vin or extract_vin(data.description, data.title) or "").strip().upper()
    vin = raw if is_valid_vin(raw) else None

    duplicate = await find_duplicate_of(db, data.model_copy(update={"vin": vin}))
    if duplicate:
        is_duplicate = True
        duplicate_of = duplicate.id
    else:
        is_duplicate = False
        duplicate_of = None

    price_changed = False
    vin_appeared = False
    old_price = None
    old_currency = None

    if listing:
        old_price = int(listing.price or 0)
        old_currency = listing.currency
        if old_price and old_price != int(data.price):
            price_changed = True
        if vin and not (listing.vin or "").strip():
            vin_appeared = True
        history = _append_price_history(listing, data.price, data.currency or "USD")
        keep_found_at = listing.found_at or data.found_at or now_kyiv()
    else:
        history = list(data.price_history or [])
        keep_found_at = data.found_at or now_kyiv()

    incoming_sd = data.source_data if isinstance(data.source_data, dict) else None
    # Маскований VIN аукціону не проходить is_valid_vin — лишаємо в source_data.
    if not vin and data.vin and isinstance(incoming_sd, dict):
        incoming_sd = {**incoming_sd, "vin_masked": str(data.vin).strip().upper()}
    elif not vin and data.vin:
        incoming_sd = {"vin_masked": str(data.vin).strip().upper()}

    payload = {
        "external_id": _external_id(data.id),
        "source": _parse_source(data.source),
        "title": data.title,
        "brand": data.brand,
        "model": data.model,
        "year": data.year,
        "price": data.price,
        "currency": data.currency or "USD",
        "mileage": data.mileage,
        "fuel": data.fuel or "",
        "transmission": data.transmission or "",
        "region": data.region or "",
        "description": data.description,
        "images": data.images or [],
        "url": data.url,
        "source_data": _merge_source_data(
            listing.source_data if listing else None,
            incoming_sd,
        ),
        "seller_name": data.seller_name,
        "seller_phone": data.seller_phone,
        "seller_telegram": data.seller_telegram,
        "seller_url": data.seller_url,
        "seller_type": data.seller_type or "private",
        "price_history": history,
        "vin": vin,
        "is_duplicate": is_duplicate,
        "duplicate_of": duplicate_of,
        "published_at": (
            # Аукціони: published_at з mapper = час discover; не бампати на кожному циклі.
            (
                listing.published_at
                if listing and (data.source or "").lower() in {"copart", "iaai"}
                else _merge_published_at(
                    listing.published_at if listing else None,
                    data.published_at,
                )
            )
            # DB NOT NULL: без реальної дати тримаємо found_at (не scrape-now від mapper).
            or keep_found_at
        ),
        "refreshed_at": _merge_refreshed_at(
            listing.refreshed_at if listing else None,
            data.refreshed_at,
        ),
        "found_at": keep_found_at,
    }

    if listing:
        # Не затираємо вже завантажені lazy-фото порожнім масивом з повторного ingest
        if listing.images and not (data.images or []):
            payload["images"] = listing.images
        # Аукціон: не стискати повну галерею однією thumb з search API.
        elif (
            (data.source or "").lower() in {"copart", "iaai"}
            and listing.images
            and data.images
            and len(listing.images) > len(data.images)
        ):
            payload["images"] = listing.images
        for key, value in payload.items():
            setattr(listing, key, value)
        if "source_data" in payload:
            flag_modified(listing, "source_data")
    else:
        listing = Listing(id=data.id, **payload)
        db.add(listing)

    await db.flush()

    # Алерти «ціна впала» / «з’явився VIN» для вже прив’язаних пошуків.
    # Порівнюємо в грн: сирі числа в різних валютах (UAH↔USD) давали хибні «зниження».
    if listing and (price_changed or vin_appeared):
        from app.services.currency import listing_price_uah
        from app.services.listings.price_drop import (
            compute_drop_percent,
            is_significant_price_drop,
        )
        from app.services.notifications.listing_events import notify_listing_events

        price_dropped = False
        drop_percent: float | None = None
        if price_changed and old_price:
            old_uah = listing_price_uah(old_price, old_currency)
            new_uah = listing_price_uah(data.price, data.currency or listing.currency)
            price_dropped = old_uah > 0 and new_uah > 0 and new_uah < old_uah
            if price_dropped:
                drop_percent = compute_drop_percent(
                    old_price,
                    old_currency,
                    data.price,
                    data.currency or listing.currency,
                )

        await notify_listing_events(
            db,
            listing,
            price_dropped=bool(
                price_dropped
                and is_significant_price_drop(
                    old_price or 0,
                    old_currency,
                    data.price,
                    data.currency or listing.currency,
                )
            ),
            old_price=old_price,
            old_currency=old_currency,
            drop_percent=drop_percent,
            vin_appeared=vin_appeared,
        )

    return listing


async def upsert_listing_with_mirrors(db: AsyncSession, data: ListingOut) -> Listing:
    """Upsert канонічного оголошення + дзеркал з `alternate_sources` (лише при VIN)."""
    listing = await upsert_listing(db, data)
    canonical_vin = listing_vin_for_dedup(listing)
    for alt in data.alternate_sources or []:
        if not alt.url or not alt.source:
            continue
        mirror_id = (alt.id or "").strip()
        if not mirror_id or mirror_id == listing.id:
            continue
        mirror_updates: dict = {
            "id": mirror_id,
            "source": alt.source,
            "url": alt.url,
            "images": [],
            "source_data": None,
            "price_history": [],
            "alternate_sources": [],
        }
        if canonical_vin:
            mirror_updates["is_duplicate"] = True
            mirror_updates["duplicate_of"] = listing.id
            mirror_updates["vin"] = canonical_vin
        mirror = data.model_copy(update=mirror_updates)
        await upsert_listing(db, mirror)
    return listing
