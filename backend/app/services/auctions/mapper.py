"""Мапінг лотів Copart/IAAI → ListingOut."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from app.core.timezone import now_kyiv
from app.schemas.schemas import ListingOut
from app.services.auctions.damage import damage_ua

_MILES_TO_KM = 1.60934
_VIN_RE = re.compile(r"\bVIN:\s*([A-HJ-NPR-Z0-9*]{11,17})\b", re.I)
_FUEL_RE = re.compile(
    r"\b(Gasoline|Diesel|Hybrid|Electric|Other|Flex|Gas|Petrol)\b", re.I
)
_TRANS_RE = re.compile(r"\b(Automatic|Manual|CVT)\b", re.I)
_MONEY_RE = re.compile(r"\$\s*([\d,]+)")


def _as_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(float(str(value).replace(",", "").replace("$", "").strip()))
    except (TypeError, ValueError):
        return default


def _ms_to_iso(value: Any) -> str | None:
    """Copart `ad`/`lad` — epoch ms → ISO UTC."""
    try:
        ms = int(float(value))
    except (TypeError, ValueError):
        return None
    if ms < 1_000_000_000_000:  # seconds mistakenly
        ms *= 1000
    if ms < 1_000_000_000_000:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()
    except (OSError, OverflowError, ValueError):
        return None


def _normalize_iso(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except ValueError:
        return text


def _engine_volume_l(raw: Any) -> float | None:
    text = str(raw or "").strip()
    if not text:
        return None
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*L\b", text, re.I)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "."))
    except ValueError:
        return None


def _auction_description(
    *,
    damage: str | None,
    secondary: str | None = None,
    sale_status: str | None = None,
) -> str | None:
    """Короткий опис без дубля ACV (його вже показує ціна)."""
    parts: list[str] = []
    primary = damage_ua(damage) or None
    if primary:
        parts.append(primary)
    sec = damage_ua(secondary) or None
    if sec and sec != primary:
        parts.append(sec)
    status = (sale_status or "").strip().upper()
    status_ua = {
        "PURE_SALE": "Чистий продаж",
        "MINIMUM_BID": "Мін. ставка",
        "ON_APPROVAL": "На затвердженні",
    }.get(status)
    if status_ua:
        parts.append(status_ua)
    return " · ".join(parts) or None


def _miles_to_km(miles: Any) -> int:
    m = _as_int(miles, 0)
    if m <= 0:
        return 0
    return int(round(m * _MILES_TO_KM))


def _upgrade_copart_thumb(url: str) -> str:
    """Search API дає лише `_thb` (дрібний). `_hrs`/`_ful` — робочі HD; голе `.jpg` — часто 404."""
    text = url.strip()
    if "_thb." in text:
        # High-res preview (перевірено live): …_thb.jpg → …_hrs.jpg
        return text.replace("_thb.", "_hrs.")
    return text


def _copart_images(lot: dict[str, Any]) -> list[str]:
    images: list[str] = []
    # Явний список з detail/enrich
    for key in ("images", "lot_images", "photos"):
        raw_list = lot.get(key)
        if isinstance(raw_list, list):
            for item in raw_list:
                if isinstance(item, str) and item.startswith("http") and item not in images:
                    images.append(_upgrade_copart_thumb(item))
    if images:
        return images

    raw = lot.get("tims") or lot.get("img") or lot.get("thumbnailImagePath")
    if isinstance(raw, str) and raw.startswith("http"):
        # Одна якісна картинка в списку — без фейкового другого URL.
        images.append(_upgrade_copart_thumb(raw))
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.startswith("http"):
                upgraded = _upgrade_copart_thumb(item)
                if upgraded not in images:
                    images.append(upgraded)
    return images


def _fuel_ua(value: str | None) -> str:
    text = (value or "").strip().lower()
    if not text or text in {"other", "unknown", "n/a"}:
        return ""
    if "hybrid" in text:
        return "Гібрид"
    if "gas" in text or "petrol" in text:
        return "Бензин"
    if "diesel" in text:
        return "Дизель"
    if "electric" in text or text == "ev":
        return "Електро"
    if "flex" in text:
        return "Газ/Бензин"
    return value.strip().title()


def _iaai_gallery(salvage_id: str | None, existing: list[str] | None = None) -> list[str]:
    """Галерея з imageKeys без detail-запиту (I1…I8)."""
    images: list[str] = []
    for url in existing or []:
        if isinstance(url, str) and url.startswith("http") and url not in images:
            images.append(url)
    sid = (salvage_id or "").strip()
    if not sid:
        return images
    for idx in range(1, 9):
        url = f"{'https://vis.iaai.com/resizer'}?imageKeys={sid}~SID~I{idx}&width=800&height=600"
        if url not in images:
            images.append(url)
    return images


def _trans_ua(value: str | None) -> str:
    text = (value or "").strip().lower()
    if not text:
        return ""
    if "auto" in text:
        return "Автомат"
    if "manual" in text:
        return "Механіка"
    if "cvt" in text:
        return "Варіатор"
    return value.strip().title()


def _parse_iaai_snippet(snippet: str | None) -> dict[str, Any]:
    text = snippet or ""
    out: dict[str, Any] = {}
    vin_m = _VIN_RE.search(text)
    if vin_m:
        out["vin"] = vin_m.group(1).upper()
    fuel_m = _FUEL_RE.search(text)
    if fuel_m:
        out["fuel"] = _fuel_ua(fuel_m.group(1))
    trans_m = _TRANS_RE.search(text)
    if trans_m:
        out["transmission"] = _trans_ua(trans_m.group(1))
    if "run & drive" in text.lower() or "run and drive" in text.lower():
        out["run_and_drive"] = True
    money = [ _as_int(m) for m in _MONEY_RE.findall(text) ]
    money = [m for m in money if m > 0]
    if money:
        out["money_hints"] = money
    return out


def copart_lot_to_listing(lot: dict[str, Any]) -> ListingOut | None:
    lot_no = str(lot.get("lotNumberStr") or lot.get("ln") or "").strip()
    if not lot_no:
        return None
    year = _as_int(lot.get("lcy") or lot.get("year"), 0)
    brand = str(lot.get("mkn") or lot.get("make") or "").strip().title()
    model = str(lot.get("lm") or lot.get("model") or "").strip()
    trim = str(lot.get("ltd") or lot.get("lmtd") or "").strip()
    title = str(lot.get("ld") or "").strip() or " ".join(
        p for p in (str(year or ""), brand, model, trim) if p
    )
    details = lot.get("dynamicLotDetails") if isinstance(lot.get("dynamicLotDetails"), dict) else {}
    bid = details.get("currentBid")
    if bid is None:
        bid = lot.get("currentBid")
    if bid is None:
        bid = lot.get("hb")
    bid_price = _as_int(bid, 0)
    miles = lot.get("orr") or lot.get("odometer")
    damage = str(lot.get("dd") or "").strip() or None
    loc = str(lot.get("syn") or lot.get("yn") or "").strip()
    if not loc:
        city = str(lot.get("locCity") or "").strip()
        state = str(lot.get("locState") or "").strip()
        loc = ", ".join(p for p in (city, state) if p) or "США"

    fuel = _fuel_ua(str(lot.get("ft") or ""))
    transmission = _trans_ua(str(lot.get("tsmn") or lot.get("tmtp") or ""))
    engine = str(lot.get("egn") or "").strip() or None
    acv = _as_int(lot.get("lotPlugAcv") or lot.get("la") or lot.get("acv"), 0) or None
    buy_today = (
        _as_int(details.get("buyTodayBid"), 0)
        or _as_int(lot.get("buyTodayBid"), 0)
        or None
    )
    sale_status = (
        str(details.get("saleStatus") or lot.get("saleStatus") or "").strip() or None
    )
    # `ad` — дата/час торгів; `lad` — попередня/альтернативна дата.
    auction_datetime = _ms_to_iso(lot.get("ad")) or _ms_to_iso(lot.get("lad"))
    price_is_acv = bid_price <= 0 and bool(acv)
    price = bid_price if bid_price > 0 else (acv or 0)

    secondary = str(lot.get("sdd") or "").strip() or None
    loss_type = str(lot.get("lcd") or lot.get("lossCode") or "").strip() or None
    starts = str(lot.get("sts") or lot.get("starts") or "").strip() or None
    run_drive = lot.get("runAndDrive")
    if run_drive is None:
        run_drive = lot.get("run_and_drive")
    url = f"https://www.copart.com/lot/{lot_no}"
    found = now_kyiv()
    return ListingOut(
        id=f"copart_{lot_no}",
        source="copart",
        title=title.strip() or f"Copart {lot_no}",
        brand=brand,
        model=model,
        year=year,
        price=price,
        currency="USD",
        mileage=_miles_to_km(miles),
        fuel=fuel,
        transmission=transmission,
        region=loc,
        description=_auction_description(
            damage=damage,
            secondary=secondary,
            sale_status=sale_status,
        ),
        images=_copart_images(lot),
        url=url,
        seller_type="auction",
        seller_name="Copart",
        vin=str(lot.get("fv") or lot.get("vin") or "").strip() or None,
        engine_volume_l=_engine_volume_l(engine),
        source_data={
            "auction": "copart",
            "lot_number": lot_no,
            "damage": damage,
            "secondary_damage": secondary,
            "loss_type": loss_type,
            "odometer_miles": _as_int(miles, 0) or None,
            "odometer_brand": str(lot.get("ord") or "").strip() or None,
            "location": loc or None,
            "current_bid": bid_price or None,
            "buy_today_bid": buy_today,
            "sale_status": sale_status,
            "acv": acv,
            "price_is_acv": price_is_acv,
            "auction_datetime": auction_datetime,
            "title_code": str(lot.get("td") or "").strip() or None,
            "title_group": str(lot.get("tgd") or "").strip() or None,
            "keys": str(lot.get("hk") or "") or None,
            "starts": starts,
            "run_and_drive": run_drive,
            "drive": str(lot.get("drv") or "") or None,
            "engine": engine,
            "body": str(lot.get("bstl") or "") or None,
            "color": str(lot.get("clr") or "") or None,
            "usa_import": True,
        },
        price_history=[],
        is_duplicate=False,
        published_at=found,
        found_at=found,
        usa_import=True,
        had_accident=True if damage else None,
    )


def iaai_lot_to_listing(lot: dict[str, Any]) -> ListingOut | None:
    detail = lot.get("detail") if isinstance(lot.get("detail"), dict) else {}
    inventory_id = str(lot.get("inventory_id") or "").strip()
    if not inventory_id:
        return None
    year = _as_int(detail.get("year") or lot.get("year"), 0)
    brand = str(detail.get("make") or lot.get("make") or "").strip().title()
    model = str(detail.get("model") or lot.get("model") or "").strip()
    series = str(detail.get("series") or lot.get("series") or "").strip()
    title = str(detail.get("name") or lot.get("name") or "").strip()
    if not title:
        title = " ".join(p for p in (str(year or ""), brand, model, series) if p)

    snippet_meta = _parse_iaai_snippet(str(lot.get("raw_snippet") or ""))
    # Ставка з деталей; якщо немає — ACV як орієнтир (price_is_acv у source_data).
    bid_price = _as_int(
        detail.get("high_bid") or detail.get("buy_now_price"),
        0,
    )
    acv = _as_int(detail.get("acv") or lot.get("acv"), 0) or None
    price_is_acv = bid_price <= 0 and bool(acv)
    price = bid_price if bid_price > 0 else (acv or 0)
    miles = detail.get("odometer") or lot.get("odometer")
    damage = (
        str(detail.get("primary_damage") or lot.get("damage") or "").strip() or None
    )
    loc = str(detail.get("branch") or lot.get("branch") or "").strip()
    if not loc or loc.upper() == "США":
        # «Dallas (TX)» / branch з snippet
        branch_m = re.search(
            r"([A-Za-z .]+(?:\([A-Za-z]{2}\)))\s+[A-Z]\s+-\s+#\d+",
            str(lot.get("raw_snippet") or ""),
        )
        if branch_m:
            loc = branch_m.group(1).strip()
    if not loc:
        loc = "США"

    salvage_id = str(
        detail.get("salvage_id") or lot.get("salvage_id") or inventory_id.split("~")[0]
    ).strip()
    seed_photos: list[str] = []
    photo = detail.get("photo") or lot.get("photo")
    if isinstance(photo, str) and photo:
        seed_photos.append(photo)
    for p in detail.get("photos") or []:
        if isinstance(p, str) and p:
            seed_photos.append(p)
    images = _iaai_gallery(salvage_id, seed_photos)

    fuel = _fuel_ua(str(detail.get("fuel") or snippet_meta.get("fuel") or ""))
    transmission = _trans_ua(
        str(detail.get("transmission") or snippet_meta.get("transmission") or "")
    )
    vin = (
        str(detail.get("vin") or lot.get("vin") or snippet_meta.get("vin") or "").strip()
        or None
    )
    auction_datetime = _normalize_iso(
        detail.get("auction_datetime") or lot.get("auction_datetime")
    )
    loss_type = detail.get("loss_type") or lot.get("loss_type")
    run_and_drive = (
        detail.get("run_and_drive")
        if detail.get("run_and_drive") is not None
        else lot.get("run_and_drive") or snippet_meta.get("run_and_drive")
    )
    keys = detail.get("keys") or lot.get("keys")
    secondary = detail.get("secondary_damage")
    engine = detail.get("engine")
    title_code = (
        str(detail.get("title") or lot.get("title") or "").strip() or None
    )
    url = str(lot.get("url") or f"https://www.iaai.com/VehicleDetail/{inventory_id}")
    safe_id = inventory_id.replace("/", "_").replace("~", "-")
    found = now_kyiv()
    return ListingOut(
        id=f"iaai_{safe_id}",
        source="iaai",
        title=title or f"IAAI {inventory_id}",
        brand=brand,
        model=model,
        year=year,
        price=price,
        currency="USD",
        mileage=_miles_to_km(miles),
        fuel=fuel,
        transmission=transmission,
        region=loc,
        description=_auction_description(
            damage=damage,
            secondary=str(secondary).strip() if secondary else None,
        ),
        images=images,
        url=url,
        seller_type="auction",
        seller_name="IAAI",
        vin=vin,
        engine_volume_l=_engine_volume_l(engine),
        source_data={
            "auction": "iaai",
            "inventory_id": inventory_id,
            "salvage_id": salvage_id or None,
            "stock_number": detail.get("stock_number") or lot.get("stock_number"),
            "damage": damage,
            "secondary_damage": secondary,
            "loss_type": loss_type,
            "odometer_miles": _as_int(miles, 0) or None,
            "odometer_brand": detail.get("odometer_brand") or lot.get("odometer_brand"),
            "acv": acv,
            "price_is_acv": price_is_acv,
            "current_bid": bid_price or None,
            "high_bid": detail.get("high_bid"),
            "buy_now_price": detail.get("buy_now_price"),
            "auction_datetime": auction_datetime,
            "run_and_drive": run_and_drive,
            "keys": keys,
            "starts": detail.get("starts"),
            "engine": engine,
            "drivetrain": detail.get("drivetrain"),
            "body_style": detail.get("body_style"),
            "exterior_color": detail.get("exterior_color"),
            "title_code": title_code,
            "usa_import": True,
        },
        price_history=[],
        is_duplicate=False,
        published_at=found,
        found_at=found,
        usa_import=True,
        had_accident=True if damage else None,
    )
