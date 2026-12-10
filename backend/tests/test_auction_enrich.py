"""Регресії enrich аукціонів: Incapsula, VIN, ретраї."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import httpx

from app.core.timezone import now_kyiv
from app.schemas.schemas import ListingOut
from app.services.auctions import enrich as enrich_mod
from app.services.auctions.copart import _parse_lot_details_response, _response_looks_blocked
from app.services.auctions.enrich import _pick_vin, enrich_auction_listing


def _listing(*, source: str = "copart", n: str = "41848126") -> ListingOut:
    found = now_kyiv()
    return ListingOut(
        id=f"{source}_{n}",
        source=source,
        title="Test lot",
        brand="Ford",
        model="Edge",
        year=2018,
        price=500,
        currency="USD",
        mileage=10000,
        fuel="Бензин",
        transmission="Автомат",
        region="TX",
        description=None,
        images=["https://example.com/a.jpg"],
        url=f"https://example.com/{source}/{n}",
        seller_type="auction",
        vin="2FMPK4G92JB******",
        source_data={
            "lot_number": n if source == "copart" else None,
            "inventory_id": n.replace("-", "~") if source == "iaai" else None,
            "auction_datetime": datetime.now(timezone.utc).isoformat(),
            "odometer_miles": 10000,
            "current_bid": 500,
        },
        price_history=[],
        is_duplicate=False,
        published_at=found,
        found_at=found,
        usa_import=True,
    )


def test_pick_vin_keeps_masked_when_enrich_empty():
    assert _pick_vin(None, "2FMPK4G92JB******") == "2FMPK4G92JB******"
    assert _pick_vin("", "2FMPK4G92JB******") == "2FMPK4G92JB******"
    assert _pick_vin("1FT********", "2FMPK4G92JB******").startswith("2FMP")


def test_response_looks_blocked_incapsula_html():
    r = httpx.Response(
        200,
        headers={"content-type": "text/html"},
        content=b"<html><head><script src='/_Incapsula_Resource?x'></script></head></html>",
    )
    assert _response_looks_blocked(r) is True
    assert _parse_lot_details_response(r) is None


def test_response_json_not_blocked():
    body = b'{"returnCode":1,"data":{"lotDetails":{"ln":"1","lcy":2018,"mkn":"FORD","lm":"EDGE"}}}'
    r = httpx.Response(200, headers={"content-type": "application/json"}, content=body)
    assert _response_looks_blocked(r) is False
    details = _parse_lot_details_response(r)
    assert details and details.get("ln") == "1"


def test_copart_enrich_retries_after_incapsula():
    base = _listing()
    details = {
        "ln": "41848126",
        "lcy": 2018,
        "mkn": "FORD",
        "lm": "EDGE",
        "fv": "2FMPK4G92JB12345",
        "orr": 50000,
        "dd": "FRONT END",
        "egn": "2.0L 4",
        "ft": "GAS",
        "tsmn": "AUTOMATIC",
        "clr": "BLACK",
        "hk": "YES",
    }
    images = [f"https://cs.copart.com/img/{i}.jpg" for i in range(8)]
    calls = {"n": 0}

    async def fake_fetch(lot_number, *, proxy=None, country="USA"):
        calls["n"] += 1
        if calls["n"] < 3:
            return [], None, "copart_incapsula"
        return images, details, None

    async def run():
        enrich_mod._enrich_cache.clear()
        with (
            patch.object(enrich_mod.copart_mod, "fetch_lot_enrichment", new=fake_fetch),
            patch.object(
                enrich_mod,
                "resolve_auction_proxy_url",
                new=AsyncMock(return_value="http://u:p@proxy.test:80"),
            ),
            patch.object(enrich_mod, "invalidate_sticky_proxy"),
        ):
            return await enrich_auction_listing(base)

    out = asyncio.run(run())
    assert calls["n"] == 3
    assert out.source_data.get("details_enriched") is True
    assert out.source_data.get("gallery_enriched") is True
    assert len(out.images or []) >= 8
    assert out.source_data.get("damage") == "FRONT END"
    assert out.vin and "12345" in out.vin


def test_enrich_cache_skips_second_fetch():
    base = _listing()
    details = {
        "ln": "41848126",
        "lcy": 2018,
        "mkn": "FORD",
        "lm": "EDGE",
        "fv": "2FMPK4G92JB******",
        "orr": 50000,
        "dd": "SIDE",
    }
    calls = {"n": 0}

    async def fake_fetch(lot_number, *, proxy=None, country="USA"):
        calls["n"] += 1
        return ["https://cs.copart.com/a.jpg", "https://cs.copart.com/b.jpg"], details, None

    async def run():
        enrich_mod._enrich_cache.clear()
        with (
            patch.object(enrich_mod.copart_mod, "fetch_lot_enrichment", new=fake_fetch),
            patch.object(
                enrich_mod,
                "resolve_auction_proxy_url",
                new=AsyncMock(return_value="http://u:p@proxy.test:80"),
            ),
            patch.object(enrich_mod, "invalidate_sticky_proxy"),
        ):
            first = await enrich_auction_listing(base)
            second = await enrich_auction_listing(base)
            return first, second

    first, second = asyncio.run(run())
    assert calls["n"] == 1
    assert first.source_data.get("details_enriched") is True
    assert second.source_data.get("details_enriched") is True
