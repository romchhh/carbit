"""Copart lot search (з auctionsparser/main.py)."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import unquote

import httpx

from app.services.search.http_proxy import httpx_proxy_kwargs, resolve_search_proxy_url

logger = logging.getLogger(__name__)

BASE = "https://www.copart.com"
SEARCH_URL = f"{BASE}/public/lots/search-results"
SORT = ["auction_date_type desc", "auction_date_utc asc", "lot_number asc"]
PAGE_SIZE_MAX = 100


def _solr_range(lo: int | None, hi: int | None) -> str | None:
    if lo is None and hi is None:
        return None
    left = "*" if lo is None else str(int(lo))
    right = "*" if hi is None else str(int(hi))
    return f"[{left} TO {right}]"


def build_filter(
    *,
    makes: list[str] | None = None,
    models: list[str] | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    max_odometer: int | None = None,
    damages: list[str] | None = None,
    exclude_damages: list[str] | None = None,
    acv_from: int | None = None,
    acv_to: int | None = None,
) -> dict[str, list[str]]:
    from app.services.auctions.damage import build_copart_damage_expr

    flt: dict[str, list[str]] = {}
    if makes:
        flt["MAKE"] = [f'lot_make_desc:"{m.upper()}"' for m in makes if m.strip()]
    if models:
        # lot_model_desc:"CAMRY" — перевірений facet Copart
        flt["MODEL"] = [
            f'lot_model_desc:"{m.strip().upper()}"' for m in models if m and m.strip()
        ]
    if year_from is not None or year_to is not None:
        y1 = year_from if year_from is not None else 1900
        y2 = year_to if year_to is not None else 2100
        flt["YEAR"] = [f"lot_year:[{y1} TO {y2}]"]
    if max_odometer is not None:
        flt["ODM"] = [f"odometer_reading_received:[* TO {int(max_odometer)}]"]
    dmg = build_copart_damage_expr(include=damages, exclude=exclude_damages)
    if dmg:
        flt["DAMAGE"] = [dmg]
    acv_rng = _solr_range(acv_from, acv_to)
    if acv_rng:
        # Перевірений facet: lot_plug_acv
        flt["ACV"] = [f"lot_plug_acv:{acv_rng}"]
    return flt


async def _prime_session(client: httpx.AsyncClient) -> None:
    r = await client.get(BASE, timeout=20.0)
    xsrf = r.cookies.get("XSRF-TOKEN")
    if xsrf:
        client.headers["X-XSRF-TOKEN"] = unquote(xsrf)


async def search_page(
    *,
    flt: dict[str, list[str]],
    page: int = 0,
    page_size: int = 20,
    proxy: str | None = None,
    keyword: str | None = None,
) -> tuple[list[dict[str, Any]], int | None, str | None]:
    """Повертає (лоти, totalElements, error)."""
    size = max(1, min(int(page_size), PAGE_SIZE_MAX))
    q = (keyword or "").strip()
    payload = {
        "query": [q] if q else ["*"],
        "filter": flt,
        "sort": SORT,
        "page": page,
        "size": size,
        "start": page * size,
        "watchListOnly": False,
        "freeFormSearch": bool(q),
        "hideImages": False,
        "defaultSort": False,
        "specificRowProvided": False,
    }
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Content-Type": "application/json",
        "Origin": BASE,
        "Referer": f"{BASE}/lotSearchResults?free=true&query=*",
        "X-Requested-With": "XMLHttpRequest",
    }
    try:
        async with httpx.AsyncClient(
            headers=headers,
            follow_redirects=True,
            trust_env=False,
            **httpx_proxy_kwargs(proxy),
        ) as client:
            await _prime_session(client)
            r = await client.post(SEARCH_URL, json=payload, timeout=30.0)
    except Exception as exc:
        logger.warning("Copart search failed: %s", exc)
        return [], None, f"copart_request: {exc}"

    ctype = (r.headers.get("content-type") or "").lower()
    if r.status_code != 200 or "json" not in ctype:
        return [], None, f"copart_http_{r.status_code}"

    data = r.json()
    if data.get("returnCode") not in (1, "1", None):
        return [], None, f"copart_api:{data.get('returnCodeDesc') or data.get('returnCode')}"

    results = (data.get("data") or {}).get("results") or {}
    content = results.get("content") or []
    total = results.get("totalElements")
    try:
        total_i = int(total) if total is not None else None
    except (TypeError, ValueError):
        total_i = None
    return list(content), total_i, None


async def search_lots(
    *,
    makes: list[str] | None = None,
    models: list[str] | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    max_odometer: int | None = None,
    keyword: str | None = None,
    damages: list[str] | None = None,
    exclude_damages: list[str] | None = None,
    acv_from: int | None = None,
    acv_to: int | None = None,
    page: int = 0,
    page_size: int = 20,
) -> tuple[list[dict[str, Any]], int | None, str | None]:
    flt = build_filter(
        makes=makes,
        models=models,
        year_from=year_from,
        year_to=year_to,
        max_odometer=max_odometer,
        damages=damages,
        exclude_damages=exclude_damages,
        acv_from=acv_from,
        acv_to=acv_to,
    )
    proxy = await resolve_search_proxy_url(sticky=True)
    lots, total, err = await search_page(
        flt=flt, page=page, page_size=page_size, proxy=proxy, keyword=keyword
    )
    if err and proxy:
        from app.services.search.http_proxy import invalidate_sticky_proxy

        invalidate_sticky_proxy()
        proxy2 = await resolve_search_proxy_url(sticky=True)
        lots, total, err = await search_page(
            flt=flt,
            page=page,
            page_size=page_size,
            proxy=proxy2,
            keyword=keyword,
        )
    return lots, total, err


def _prefer_copart_hd(url: str) -> str:
    if "_thb." in url:
        return url.replace("_thb.", "_hrs.")
    return url


def _image_urls_from_lot_images_payload(data: dict[str, Any]) -> list[str]:
    images: list[str] = []
    images_list = ((data.get("data") or {}).get("imagesList") or {})
    content = images_list.get("content") or []

    def _add(url: str | None) -> None:
        if not isinstance(url, str) or not url.startswith("http"):
            return
        hd = _prefer_copart_hd(url)
        if hd not in images:
            images.append(hd)

    for item in content:
        if isinstance(item, str):
            _add(item)
            continue
        if not isinstance(item, dict):
            continue
        picked = False
        for key in (
            "highResUrl",
            "fullUrl",
            "imageUrl",
            "originalUrl",
            "swiftStatusUrl",
            "thumbnailUrl",
            "url",
            "link",
            "src",
        ):
            if key in item:
                _add(item.get(key) if isinstance(item.get(key), str) else None)
                picked = True
                break
        if picked:
            continue
        for nest_key in ("highRes", "full", "image", "link", "thumbnail"):
            nest = item.get(nest_key)
            if isinstance(nest, dict):
                _add(nest.get("url") or nest.get("href") or nest.get("src"))
                picked = True
                break
            if isinstance(nest, str):
                _add(nest)
                picked = True
                break
        if picked:
            continue
        # Fallback: будь-який http jpg у значенннях рядка.
        for value in item.values():
            if isinstance(value, str) and value.startswith("http") and (
                ".jpg" in value.lower() or ".jpeg" in value.lower() or ".png" in value.lower()
            ):
                _add(value)
                break
    return images


def _copart_headers(lot_no: str) -> dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Content-Type": "application/json",
        "Origin": BASE,
        "Referer": f"{BASE}/lot/{lot_no}",
        "X-Requested-With": "XMLHttpRequest",
    }


async def fetch_lot_details(
    lot_number: str,
    *,
    proxy: str | None = None,
) -> dict[str, Any] | None:
    """Деталі лота: GET /public/data/lotdetails/solr/{lot}."""
    lot_no = str(lot_number or "").strip()
    if not lot_no:
        return None
    url = f"{BASE}/public/data/lotdetails/solr/{lot_no}"
    try:
        async with httpx.AsyncClient(
            headers=_copart_headers(lot_no),
            follow_redirects=True,
            trust_env=False,
            **httpx_proxy_kwargs(proxy),
        ) as client:
            await _prime_session(client)
            r = await client.get(url, timeout=30.0)
    except Exception as exc:
        logger.warning("Copart lotDetails failed lot=%s: %s", lot_no, exc)
        return None

    ctype = (r.headers.get("content-type") or "").lower()
    if r.status_code != 200 or "json" not in ctype:
        return None
    try:
        data = r.json()
    except Exception:
        return None
    if data.get("returnCode") not in (1, "1", None):
        return None
    details = ((data.get("data") or {}).get("lotDetails")) or None
    return details if isinstance(details, dict) else None


async def fetch_lot_images(
    lot_number: str,
    *,
    proxy: str | None = None,
    country: str = "USA",
) -> list[str]:
    """Повна галерея лота: /public/data/lotdetails/solr/lotImages/{lot}/{country}."""
    lot_no = str(lot_number or "").strip()
    if not lot_no:
        return []
    cc = (country or "USA").strip().upper() or "USA"
    url = f"{BASE}/public/data/lotdetails/solr/lotImages/{lot_no}/{cc}"
    try:
        async with httpx.AsyncClient(
            headers=_copart_headers(lot_no),
            follow_redirects=True,
            trust_env=False,
            **httpx_proxy_kwargs(proxy),
        ) as client:
            await _prime_session(client)
            r = await client.get(url, timeout=30.0)
    except Exception as exc:
        logger.warning("Copart lotImages failed lot=%s: %s", lot_no, exc)
        return []

    ctype = (r.headers.get("content-type") or "").lower()
    if r.status_code != 200 or "json" not in ctype:
        return []
    try:
        data = r.json()
    except Exception:
        return []
    return _image_urls_from_lot_images_payload(data)
