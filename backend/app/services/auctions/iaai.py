"""IAAI lot search (з auctionsparser/iaai.py)."""

from __future__ import annotations

import html as html_lib
import json
import logging
import re
import time
from typing import Any

import httpx
from bs4 import BeautifulSoup

from app.services.search.http_proxy import (
    auction_proxy_country,
    httpx_proxy_kwargs,
    invalidate_sticky_proxy,
    resolve_auction_proxy_url,
)

logger = logging.getLogger(__name__)

BASE = "https://www.iaai.com"
# Старий POST /Search з ~грудня 2026 віддає порожній shell (total=0).
SEARCH_URL = f"{BASE}/Search/GetSearchResults"
SEARCH_WARMUP_URL = f"{BASE}/Search?Keyword=*"
IMG_BASE = "https://vis.iaai.com/resizer"
PAGE_SIZE_ALLOWED = {25, 50, 100}

_IMG_CLICK_RE = re.compile(
    r"ImageModalClicked\(\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'"
    r"\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'",
)
_ACV_RE = re.compile(r"ACV:\s*\$?([\d,]+)", re.I)
_ODO_RE = re.compile(r"([\d,]+)\s*mi(?:\s*\(([^)]+)\))?", re.I)
# «Wed Dec 09, 1:34am CST» — дата торгів у рядку пошуку.
_AUCTION_DT_RE = re.compile(
    r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+"
    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+"
    r"(\d{1,2}),\s+(\d{1,2}):(\d{2})\s*([ap]m)\s+([A-Z]{2,4})",
    re.I,
)
_DAMAGE_BLOCK_RE = re.compile(
    r"(Salvage|Clear|Non-Repairable)\s+(.+?)\s+"
    r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+",
    re.I,
)
_MONTH_NUM = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_US_TZ = {
    "EST": "America/New_York",
    "EDT": "America/New_York",
    "CST": "America/Chicago",
    "CDT": "America/Chicago",
    "MST": "America/Denver",
    "MDT": "America/Denver",
    "PST": "America/Los_Angeles",
    "PDT": "America/Los_Angeles",
}


def _parse_search_auction_datetime(text: str) -> str | None:
    """ISO datetime з фрагмента пошуку IAAI."""
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo

    m = _AUCTION_DT_RE.search(text or "")
    if not m:
        return None
    mon = _MONTH_NUM.get(m.group(1).lower())
    if not mon:
        return None
    day = int(m.group(2))
    hour = int(m.group(3)) % 12
    minute = int(m.group(4))
    if m.group(5).lower() == "pm":
        hour += 12
    tz_name = _US_TZ.get(m.group(6).upper(), "America/Chicago")
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc
    now = datetime.now(tz)
    year = now.year
    try:
        dt = datetime(year, mon, day, hour, minute, tzinfo=tz)
    except ValueError:
        return None
    # Рік у сніпеті відсутній: якщо дата далеко в минулому — наступний рік.
    if dt < now - timedelta(days=180):
        try:
            dt = dt.replace(year=year + 1)
        except ValueError:
            pass
    return dt.isoformat()


def _parse_search_damage(text: str) -> tuple[str | None, str | None]:
    """Пошкодження + loss type з блоку перед датою торгів."""
    m = _DAMAGE_BLOCK_RE.search(text or "")
    if not m:
        return None, None
    raw = m.group(2).strip()
    raw = re.sub(r"^Title Not Yet Available\s+", "", raw, flags=re.I).strip()
    loss = None
    if re.search(r"\bRepossession\b", raw, re.I):
        loss = "Repossession"
        raw = re.sub(r"\bRepossession\b", "", raw, flags=re.I).strip()
    parts = [p for p in raw.split() if p]
    deduped: list[str] = []
    for part in parts:
        if not deduped or deduped[-1].lower() != part.lower():
            deduped.append(part)
    # «Theft Left Side Theft» → loss=Theft, damage=Left Side
    if len(deduped) >= 3 and deduped[0].lower() == deduped[-1].lower():
        loss = loss or deduped[0]
        middle = " ".join(deduped[1:-1]).strip()
        damage = middle or deduped[0]
        return damage, loss
    damage = " ".join(deduped).strip() or None
    return damage, loss


def build_searches(
    *,
    makes: list[str] | None = None,
    models: list[str] | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    max_odometer: int | None = None,
    keyword: str | None = None,
) -> list[dict[str, Any]]:
    searches: list[dict[str, Any]] = []
    if keyword and keyword.strip():
        searches.append(
            {"Facets": None, "FullSearch": keyword.strip(), "LongRanges": None}
        )
    for make in makes or []:
        if not make.strip():
            continue
        searches.append(
            {
                "Facets": [{"Group": "Make", "Value": make.strip().upper()}],
                "FullSearch": None,
                "LongRanges": None,
            }
        )
    for model in models or []:
        if not model.strip():
            continue
        searches.append(
            {
                "Facets": [{"Group": "Model", "Value": model.strip().upper()}],
                "FullSearch": None,
                "LongRanges": None,
            }
        )
    if year_from is not None or year_to is not None:
        searches.append(
            {
                "Facets": None,
                "FullSearch": None,
                "LongRanges": [
                    {
                        "From": year_from if year_from is not None else 1900,
                        "Name": "Year",
                        "To": year_to if year_to is not None else 2100,
                    }
                ],
            }
        )
    if max_odometer is not None:
        searches.append(
            {
                "Facets": None,
                "FullSearch": None,
                "LongRanges": [
                    {"From": 0, "Name": "ODOValue", "To": int(max_odometer)}
                ],
            }
        )
    if not searches:
        searches.append({"Facets": None, "FullSearch": "*", "LongRanges": None})
    return searches


def parse_search_row(row) -> dict[str, Any] | None:
    btn = row.select_one(".btn-allimages")
    onclick = btn.get("onclick") if btn else ""
    m = _IMG_CLICK_RE.search(onclick or "")
    if not m:
        link = row.select_one('a[href*="VehicleDetail/"]')
        if not link:
            return None
        href = link.get("href") or ""
        sid_m = re.search(r"VehicleDetail/([^\"'?]+)", href)
        if not sid_m:
            return None
        inventory_id = sid_m.group(1)
        stock = year = make = model = series = vin = None
        branch = None
    else:
        stock, inventory_id, vin, branch, year, make, model, series = m.groups()

    img = row.select_one("img.lazyload, img[data-src], a[aria-label='image'] img")
    photo = None
    if img:
        photo = img.get("data-src") or img.get("src")
        if photo:
            photo = html_lib.unescape(photo)

    text = " ".join(row.stripped_strings)
    acv = None
    am = _ACV_RE.search(text)
    if am:
        acv = int(am.group(1).replace(",", ""))

    odometer = odometer_brand = None
    om = _ODO_RE.search(text)
    if om:
        odometer = int(om.group(1).replace(",", ""))
        odometer_brand = om.group(2)

    damage, loss_type = _parse_search_damage(text)
    auction_datetime = _parse_search_auction_datetime(text)
    run_and_drive = bool(re.search(r"\bRun\s*&\s*Drive\b|\bRun and Drive\b", text, re.I))
    keys = None
    if re.search(r"\bKey Available\b", text, re.I):
        keys = "Yes"
    elif re.search(r"\bNo Key\b|\bKeys?\s*:\s*No\b", text, re.I):
        keys = "No"

    branch_name = None
    bm = re.search(r"([A-Za-z .]+(?:\([A-Za-z]{2}\)))\s+[A-Z]\s+-\s+#\d+", text)
    if bm:
        branch_name = bm.group(1).strip()

    salvage_id = inventory_id.split("~")[0] if inventory_id else None
    if not photo and salvage_id:
        photo = f"{IMG_BASE}?imageKeys={salvage_id}~SID~I1&width=400&height=300"

    return {
        "inventory_id": inventory_id,
        "salvage_id": salvage_id,
        "stock_number": stock,
        "name": " ".join(x for x in [year, make, model, series] if x),
        "year": year,
        "make": make,
        "model": model,
        "series": series,
        "vin": vin,
        "branch_number": branch,
        "branch": branch_name,
        "odometer": odometer,
        "odometer_brand": odometer_brand,
        "damage": damage,
        "loss_type": loss_type,
        "auction_datetime": auction_datetime,
        "run_and_drive": run_and_drive or None,
        "keys": keys,
        "acv": acv,
        "photo": photo,
        "url": f"{BASE}/VehicleDetail/{inventory_id}",
        "raw_snippet": text[:400],
    }


def _parse_result_total(soup: BeautifulSoup) -> int | None:
    rc = soup.find("input", {"name": "ResultCount"})
    if rc and rc.get("value"):
        try:
            return int(str(rc["value"]).replace(",", "").strip())
        except ValueError:
            pass
    el = soup.select_one("#TotalVehicleAmount")
    if el:
        digits = re.sub(r"[^\d]", "", el.get_text(" ", strip=True) or "")
        if digits:
            try:
                return int(digits)
            except ValueError:
                pass
    return None


def _parse_lots_html(html: str) -> tuple[list[dict[str, Any]], int | None]:
    soup = BeautifulSoup(html, "html.parser")
    total = _parse_result_total(soup)

    lots: list[dict[str, Any]] = []
    seen: set[str] = set()
    rows = soup.select(".table-body > .table-row.table-row-border")
    if not rows:
        rows = soup.select(".table-row.table-row-border")
    for row in rows:
        lot = parse_search_row(row)
        if not lot:
            continue
        iid = lot.get("inventory_id")
        if not iid or iid in seen:
            continue
        seen.add(iid)
        lots.append(lot)
    return lots, total


async def fetch_detail(
    client: httpx.AsyncClient,
    inventory_id: str,
    *,
    timeout: float = 25.0,
) -> dict[str, Any]:
    r = await client.get(f"{BASE}/VehicleDetail/{inventory_id}", timeout=timeout)
    if r.status_code != 200:
        return {"error": f"HTTP {r.status_code}"}

    sample = (r.text or "")[:1200].lower()
    if (
        "productdetailsvm" not in sample
        and any(
            marker in sample
            for marker in (
                "incapsula",
                "_incapsula_resource",
                "cdn-cgi",
                "access denied",
                "just a moment",
            )
        )
    ):
        return {"error": "iaai_incapsula"}

    soup = BeautifulSoup(r.text, "html.parser")
    script = soup.find("script", id="ProductDetailsVM")
    if not script or not script.string:
        return {"error": "ProductDetailsVM not found"}

    try:
        vm = json.loads(script.string)
    except json.JSONDecodeError as e:
        return {"error": f"JSON parse: {e}"}

    attrs = ((vm.get("inventoryView") or {}).get("attributes")) or {}
    bidding = ((vm.get("auctionInformation") or {}).get("biddingInformation")) or {}
    prebid = ((vm.get("auctionInformation") or {}).get("prebidInformation")) or {}
    vehicle_info = {
        item.get("key"): item.get("value")
        for item in ((vm.get("vehicleInformation") or {}).get("$values") or [])
        if isinstance(item, dict) and item.get("key")
    }

    image_keys = (
        ((vm.get("inventoryView") or {}).get("imageDimensions") or {}).get("keys") or {}
    ).get("$values") or []
    photos: list[str] = []
    for img in image_keys:
        key = img.get("k") or ""
        short = None
        sm = re.search(r"(\d+)~SID~.*?~I(\d+)", key)
        if sm:
            short = f"{sm.group(1)}~SID~I{sm.group(2)}"
        elif key:
            short = key
        if short:
            photos.append(f"{IMG_BASE}?imageKeys={short}&width=800&height=600")

    if not photos and attrs.get("SalvageId"):
        photos = [
            f"{IMG_BASE}?imageKeys={attrs['SalvageId']}~SID~I1&width=800&height=600"
        ]

    def pick(*keys, default=None):
        for k in keys:
            v = attrs.get(k)
            if v not in (None, "", " "):
                return v
        return default

    acv = vehicle_info.get("ACV") or vehicle_info.get("ActualCashValue")
    if not acv:
        for k, v in vehicle_info.items():
            if v and "acv" in str(k).lower():
                acv = v
                break

    high_bid = prebid.get("highBidAmount") or prebid.get("decimalHighBidAmount")
    buy_now = (
        bidding.get("buyNowPrice")
        or prebid.get("buyNowPrice")
        or bidding.get("buyNowAmount")
    )

    return {
        "name": pick("YearMakeModelSeries")
        or " ".join(
            str(pick(k) or "") for k in ("Year", "Make", "Model", "Series")
        ).strip(),
        "year": pick("Year"),
        "make": pick("Make"),
        "model": pick("Model"),
        "series": pick("Series"),
        "vin": pick("VIN", "VINMask"),
        "stock_number": pick("StockNumber"),
        "salvage_id": pick("SalvageId"),
        "title": pick("Title"),
        "primary_damage": pick("PrimaryDamageDesc"),
        "secondary_damage": pick("SecondaryDamageDesc"),
        "loss_type": pick("LossTypeDesc"),
        "odometer": pick("ODOValue"),
        "odometer_brand": pick("ODOBrand"),
        "odometer_unit": pick("ODOUoM"),
        "keys": pick("Keys"),
        "starts": pick("StartsDesc"),
        "run_and_drive": pick("RunAndDrive"),
        "engine": (pick("EngineInformation", "EngineSize") or "").strip() or None,
        "fuel": pick("FuelTypeDesc", "FuelTypeCode"),
        "transmission": pick("Transmission", "TransmissionDesc"),
        "drivetrain": pick("DriveLineTypeDesc"),
        "body_style": pick("BodyStyleName", "Segment", "VehicleClass"),
        "exterior_color": pick("ExteriorColor"),
        "branch": pick("BranchName"),
        "auction_datetime": pick("AuctionDateTime"),
        "acv": acv or pick("ProviderACV"),
        "buy_now_price": buy_now,
        "high_bid": high_bid if high_bid not in ("", None) else None,
        "bid_count_text": prebid.get("bidCountText"),
        "photos": photos,
        "photo": photos[0] if photos else None,
        "url": f"{BASE}/VehicleDetail/{inventory_id}",
    }


def _money_range(lo: int | None, hi: int | None) -> dict[str, int] | None:
    if lo is None and hi is None:
        return None
    out: dict[str, int] = {}
    if lo is not None:
        out["Min"] = int(lo)
    if hi is not None:
        out["Max"] = int(hi)
    return out or None


def _search_get_url(
    *,
    makes: list[str] | None = None,
    models: list[str] | None = None,
    keyword: str | None = None,
    prefer_live_auctions: bool = True,
) -> str:
    """GET /Search — POST body зараз ігнорується (Incapsula/кеш), фільтри лише в query."""
    from urllib.parse import urlencode

    params: list[tuple[str, str]] = []
    q = (keyword or "").strip()
    if not q:
        for make in makes or []:
            if make and make.strip():
                q = make.strip()
                break
    if not q:
        for model in models or []:
            if model and model.strip():
                q = model.strip()
                break
    if q:
        params.append(("Keyword", q))
    if prefer_live_auctions and not q:
        # Без Keyword=* (віддає 0). Live Auctions — робочий browse з датами торгів.
        params.append(("queryFilterValue", "Live Auctions"))
        params.append(("queryFilterGroup", "AuctionType"))
    if not params:
        params.append(("queryFilterValue", "Live Auctions"))
        params.append(("queryFilterGroup", "AuctionType"))
    return f"{BASE}/Search?{urlencode(params)}"


async def search_page(
    *,
    searches: list[dict[str, Any]] | None = None,
    page: int = 1,
    page_size: int = 25,
    proxy: str | None = None,
    acv_from: int | None = None,
    acv_to: int | None = None,
    bid_from: int | None = None,
    bid_to: int | None = None,
    makes: list[str] | None = None,
    models: list[str] | None = None,
    keyword: str | None = None,
) -> tuple[list[dict[str, Any]], int | None, str | None]:
    del page, page_size, acv_from, acv_to, bid_from, bid_to, searches  # GET не пагінує надійно
    url = _search_get_url(makes=makes, models=models, keyword=keyword)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        async with httpx.AsyncClient(
            headers=headers,
            follow_redirects=True,
            trust_env=False,
            **httpx_proxy_kwargs(proxy),
        ) as client:
            r = await client.get(url, timeout=45.0)
    except Exception as exc:
        logger.warning("IAAI search failed: %s", exc)
        return [], None, f"iaai_request: {exc}"

    if r.status_code != 200:
        return [], None, f"iaai_http_{r.status_code}"
    html = r.text
    if "<title>Error</title>" in html[:2000] or "Server Error" in html[:2000]:
        return [], None, "iaai_error_page"

    lots, total = _parse_lots_html(html)
    if not lots and (total or 0) == 0:
        logger.warning("IAAI search returned empty shell url=%s", url)
        return [], None, "iaai_empty_results"
    return lots, total, None


async def search_lots(
    *,
    makes: list[str] | None = None,
    models: list[str] | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    max_odometer: int | None = None,
    keyword: str | None = None,
    acv_from: int | None = None,
    acv_to: int | None = None,
    bid_from: int | None = None,
    bid_to: int | None = None,
    page: int = 1,
    page_size: int = 25,
    fetch_details: int = 0,
) -> tuple[list[dict[str, Any]], int | None, str | None]:
    del year_from, year_to, max_odometer  # клієнтський пост-фільтр у service/match
    proxy = await resolve_auction_proxy_url(sticky=True, slot="iaai")
    lots, total, err = await search_page(
        page=page,
        page_size=page_size,
        proxy=proxy,
        acv_from=acv_from,
        acv_to=acv_to,
        bid_from=bid_from,
        bid_to=bid_to,
        makes=makes,
        models=models,
        keyword=keyword,
    )
    if err and proxy:
        invalidate_sticky_proxy(country=auction_proxy_country(), slot="iaai")
        proxy2 = await resolve_auction_proxy_url(sticky=True, slot="iaai")
        lots, total, err = await search_page(
            page=page,
            page_size=page_size,
            proxy=proxy2,
            acv_from=acv_from,
            acv_to=acv_to,
            bid_from=bid_from,
            bid_to=bid_to,
            makes=makes,
            models=models,
            keyword=keyword,
        )

    if fetch_details > 0 and lots and not err:
        proxy = await resolve_auction_proxy_url(sticky=True, slot="iaai")

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": f"{BASE}/Search",
        }
        try:
            async with httpx.AsyncClient(
                headers=headers,
                follow_redirects=True,
                trust_env=False,
                **httpx_proxy_kwargs(proxy),
            ) as client:
                await client.get(BASE, timeout=8.0)
                for lot in lots[: max(0, fetch_details)]:
                    iid = lot.get("inventory_id")
                    if not iid:
                        continue
                    detail = await fetch_detail(client, str(iid), timeout=25.0)
                    if detail and not detail.get("error"):
                        lot["detail"] = detail
        except Exception as exc:
            logger.warning("IAAI detail enrich failed: %s", exc)

    return lots, total, err
