"""Єдиний жорсткий матч лота до AuctionSearchFilters (live + monitor)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from app.schemas.schemas import AuctionSearchFilters, ListingOut
from app.services.auctions.damage import lot_matches_damage, normalize_damage_code
from app.services.auctions.timing import listing_matches_timing, normalize_auction_timing

AUCTION_SOURCES = frozenset({"copart", "iaai"})


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(str(value).replace(",", "").replace("$", "").strip()))
    except (TypeError, ValueError):
        return None


def _listing_year(item: ListingOut) -> int | None:
    try:
        y = int(item.year) if item.year is not None else 0
    except (TypeError, ValueError):
        return None
    if y < 1950 or y > 2100:
        return None
    return y


def _listing_miles(item: ListingOut) -> int | None:
    """Лише явні милі з source_data — без конверсії км (щоб не «вгадати» ліміт)."""
    sd = item.source_data if isinstance(item.source_data, dict) else {}
    miles = _as_int(sd.get("odometer_miles"))
    if miles is None or miles < 0:
        return None
    return miles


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
    # Явні поля ставки — пріоритет.
    for key in ("current_bid", "high_bid"):
        n = _as_int(sd.get(key))
        if n is not None and n > 0:
            return n
    if sd.get("price_is_acv"):
        # listing.price = ACV, не ставка.
        return None
    try:
        n = int(listing.price or 0)
    except (TypeError, ValueError):
        n = 0
    return n if n > 0 else None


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


def _norm_token(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (raw or "").lower())


def _token_in_text(token: str, text: str) -> bool:
    """Підрядок з межами для коротких токенів (не ловити 'ram' у 'program')."""
    t = (token or "").strip().lower()
    if not t:
        return False
    hay = (text or "").lower()
    if len(t) <= 3:
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", hay))
    if t in hay:
        return True
    # "f-150" ↔ "f150"
    nt, nh = _norm_token(t), _norm_token(hay)
    return bool(nt) and nt in nh


def _brand_matches(item: ListingOut, brands: list[str]) -> bool:
    if not brands:
        return True
    brand_field = (item.brand or "").strip().lower()
    title = (item.title or "").strip().lower()
    for raw in brands:
        b = raw.strip().lower()
        if not b:
            continue
        if brand_field:
            if brand_field == b or _token_in_text(b, brand_field):
                return True
            # "Mercedes-Benz" vs "mercedes"
            if _norm_token(brand_field).startswith(_norm_token(b)) or _norm_token(b).startswith(
                _norm_token(brand_field)
            ):
                if min(len(_norm_token(brand_field)), len(_norm_token(b))) >= 3:
                    return True
        if _token_in_text(b, title):
            return True
    return False


def _model_matches(item: ListingOut, models: list[str]) -> bool:
    if not models:
        return True
    model_field = (item.model or "").strip().lower()
    title = f"{item.model or ''} {item.title or ''}".strip().lower()
    for raw in models:
        m = raw.strip().lower()
        if not m:
            continue
        if model_field and (model_field == m or _token_in_text(m, model_field)):
            return True
        if _token_in_text(m, title):
            return True
    return False


def _selected_auctions(filters: AuctionSearchFilters) -> list[str]:
    raw = [str(x).strip().lower() for x in (filters.auctions or []) if str(x).strip()]
    out = [x for x in raw if x in AUCTION_SOURCES]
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


def _keyword_blob(item: ListingOut) -> str:
    sd = item.source_data if isinstance(item.source_data, dict) else {}
    return " ".join(
        [
            item.title or "",
            item.brand or "",
            item.model or "",
            str(sd.get("lot_number") or ""),
            str(sd.get("stock_number") or ""),
            str(sd.get("inventory_id") or ""),
            item.vin or "",
            str(sd.get("vin_masked") or ""),
            str(sd.get("damage") or ""),
            str(sd.get("secondary_damage") or ""),
        ]
    ).lower()


def _keyword_matches(item: ListingOut, keyword: str | None) -> bool:
    raw = (keyword or "").strip().lower()
    if not raw:
        return True
    blob = _keyword_blob(item)
    if raw in blob:
        return True
    # Усі токени ключового слова мають зустрітись (VIN / "camry se").
    parts = [p for p in re.split(r"\s+", raw) if p]
    if len(parts) <= 1:
        return _token_in_text(raw, blob) or _norm_token(raw) in _norm_token(blob)
    return all(p in blob or _token_in_text(p, blob) for p in parts)


def listing_passes_money(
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


def listing_passes_damage(
    listing: ListingOut,
    *,
    include: list[str] | None,
    exclude: list[str] | None,
) -> bool:
    inc = [x for x in (include or []) if x]
    exc = [x for x in (exclude or []) if x]
    if not inc and not exc:
        return True

    sd = listing.source_data if isinstance(listing.source_data, dict) else {}
    primary = str(sd.get("damage") or "").strip() or None
    secondary = str(sd.get("secondary_damage") or "").strip() or None
    loss_type = str(sd.get("loss_type") or "").strip() or None

    # Exclude без даних про пошкодження — не ризикуємо пропустити (flood/burn…).
    if exc and not primary and not secondary and not loss_type:
        return False

    return lot_matches_damage(
        primary=primary,
        secondary=secondary,
        loss_type=loss_type,
        include=inc or None,
        exclude=exc or None,
    )


def listing_matches_auction_filters(
    item: ListingOut,
    filters: AuctionSearchFilters,
    *,
    now: datetime | None = None,
) -> bool:
    """Повний пост-фільтр: джерело, марка, модель, рік, милі, гроші, damage, keyword, timing."""
    src = (item.source or "").strip().lower()
    allowed = set(_selected_auctions(filters))
    if src not in allowed:
        return False

    if not _brand_matches(item, _makes(filters)):
        return False
    if not _model_matches(item, _models(filters)):
        return False

    year = _listing_year(item)
    if filters.year_from is not None:
        if year is None or year < filters.year_from:
            return False
    if filters.year_to is not None:
        if year is None or year > filters.year_to:
            return False

    if filters.max_odometer_miles is not None:
        miles = _listing_miles(item)
        if miles is None or miles > filters.max_odometer_miles:
            return False

    if not listing_passes_money(
        item,
        acv_from=filters.acv_from,
        acv_to=filters.acv_to,
        bid_from=filters.bid_from,
        bid_to=filters.bid_to,
    ):
        return False

    include, exclude = _damage_lists(filters)
    if not listing_passes_damage(item, include=include, exclude=exclude):
        return False

    if not _keyword_matches(item, filters.keyword):
        return False

    timing = normalize_auction_timing(filters.auction_timing)
    if not listing_matches_timing(item, timing, now=now):
        return False

    return True


def needs_expanded_fetch(filters: AuctionSearchFilters) -> bool:
    """Тягнути більше лотів з API, бо частина критеріїв застосовується лише пост-фактум."""
    include, exclude = _damage_lists(filters)
    if include or exclude:
        return True
    if filters.bid_from is not None or filters.bid_to is not None:
        return True
    if normalize_auction_timing(filters.auction_timing) is not None:
        return True
    if filters.acv_from is not None or filters.acv_to is not None:
        return True
    if filters.max_odometer_miles is not None:
        return True
    if (filters.keyword or "").strip():
        return True
    return False
