"""Пагінація / total після пост-фільтрів аукціонів — критичні регресії."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from app.core.timezone import now_kyiv
from app.schemas.schemas import AuctionSearchFilters, ListingOut
from app.services.auctions import service as auction_service


def _lot(source: str, n: int, *, hours: int = 48) -> ListingOut:
    when = datetime.now(timezone.utc) + timedelta(hours=hours)
    return ListingOut(
        id=f"{source}_{n}",
        source=source,
        title=f"{source} {n}",
        brand="Toyota",
        model="Camry",
        year=2020,
        price=1000 + n,
        currency="USD",
        mileage=10000,
        fuel="Бензин",
        transmission="Автомат",
        region="TX",
        description=None,
        images=[],
        url=f"https://example.com/{source}/{n}",
        seller_type="auction",
        source_data={
            "auction_datetime": when.isoformat(),
            "current_bid": 1000 + n,
            "odometer_miles": 10000,
        },
        price_history=[],
        is_duplicate=False,
        published_at=now_kyiv(),
        found_at=now_kyiv(),
    )


def test_paginate_filtered_does_not_cap_total_to_page_size():
    matched = [_lot("copart", i) for i in range(67)]
    items, total = auction_service._paginate_filtered(
        matched, page=1, per_page=20, exhausted=False
    )
    assert len(items) == 20
    assert total == 67
    assert total != 20


def test_paginate_filtered_page2_slice():
    matched = [_lot("copart", i) for i in range(67)]
    items, total = auction_service._paginate_filtered(
        matched, page=2, per_page=20, exhausted=True
    )
    assert [x.id for x in items] == [f"copart_{i}" for i in range(20, 40)]
    assert total == 67


def test_paginate_filtered_exhausted_exact():
    matched = [_lot("copart", i) for i in range(12)]
    items, total = auction_service._paginate_filtered(
        matched, page=1, per_page=20, exhausted=True
    )
    assert len(items) == 12
    assert total == 12


def test_merge_does_not_double_slice_and_total_not_always_20():
    """Раніше: кожне джерело різало до 20, merge ще раз → ~10+10 і total≈20/40."""

    async def fake_copart(**_kwargs):
        return [_lot("copart", i) for i in range(30)], True, None

    async def fake_iaai(**_kwargs):
        return [_lot("iaai", i) for i in range(30)], True, None

    async def run():
        auction_service._cache.clear()
        auction_service._inflight.clear()
        with (
            patch.object(auction_service, "_collect_copart", new=fake_copart),
            patch.object(auction_service, "_collect_iaai", new=fake_iaai),
        ):
            page = await auction_service.run_auction_search(
                AuctionSearchFilters(
                    auctions=["copart", "iaai"],
                    auction_timing="upcoming",
                ),
                page=1,
                per_page=20,
            )
        return page

    page = asyncio.run(run())
    assert len(page.items) == 20
    # Interleave: c0,i0,c1,i1,...
    assert page.items[0].id == "copart_0"
    assert page.items[1].id == "iaai_0"
    assert page.items[2].id == "copart_1"
    assert page.total == 60
    assert page.pages == 3
    assert page.total != 20


def test_merge_page2_continues_global_order():
    async def fake_copart(**_kwargs):
        return [_lot("copart", i) for i in range(30)], True, None

    async def fake_iaai(**_kwargs):
        return [_lot("iaai", i) for i in range(30)], True, None

    async def run():
        auction_service._cache.clear()
        auction_service._inflight.clear()
        with (
            patch.object(auction_service, "_collect_copart", new=fake_copart),
            patch.object(auction_service, "_collect_iaai", new=fake_iaai),
        ):
            return await auction_service.run_auction_search(
                AuctionSearchFilters(
                    auctions=["copart", "iaai"],
                    auction_timing="upcoming",
                ),
                page=2,
                per_page=20,
            )

    page = asyncio.run(run())
    assert len(page.items) == 20
    # Після 20 interleaved (10+10) наступні: copart_10, iaai_10, ...
    assert page.items[0].id == "copart_10"
    assert page.items[1].id == "iaai_10"
    assert page.total == 60


def test_single_source_total_from_pool_not_page_len():
    async def fake_copart(**_kwargs):
        return [_lot("copart", i) for i in range(45)], False, None

    async def run():
        auction_service._cache.clear()
        auction_service._inflight.clear()
        with patch.object(auction_service, "_collect_copart", new=fake_copart):
            return await auction_service.run_auction_search(
                AuctionSearchFilters(auctions=["copart"], auction_timing="upcoming"),
                page=1,
                per_page=20,
            )

    page = asyncio.run(run())
    assert len(page.items) == 20
    assert page.total == 45
    assert page.pages == 3


def test_old_bug_pattern_detected():
    """Документує антипатерн: truncate потім total=len(slice)."""
    matched = [_lot("copart", i) for i in range(80)]
    truncated = matched[:20]
    buggy_total = len(truncated)
    assert buggy_total == 20
    fixed_items, fixed_total = auction_service._paginate_filtered(
        matched, page=1, per_page=20, exhausted=False
    )
    assert len(fixed_items) == 20
    assert fixed_total == 80
    assert fixed_total != buggy_total


def test_iaai_empty_error_triggers_sequential_retry():
    calls = {"iaai": 0}

    async def fake_copart(**_kwargs):
        return [_lot("copart", i) for i in range(10)], True, None

    async def fake_iaai(**_kwargs):
        calls["iaai"] += 1
        if calls["iaai"] == 1:
            return [], True, "iaai_request: peer closed connection"
        return [_lot("iaai", i) for i in range(10)], True, None

    async def run():
        auction_service._cache.clear()
        auction_service._inflight.clear()
        with (
            patch.object(auction_service, "_collect_copart", new=fake_copart),
            patch.object(auction_service, "_collect_iaai", new=fake_iaai),
        ):
            return await auction_service.run_auction_search(
                AuctionSearchFilters(
                    auctions=["copart", "iaai"],
                    auction_timing="upcoming",
                ),
                page=1,
                per_page=20,
            )

    page = asyncio.run(run())
    assert calls["iaai"] == 2
    by = {x.source for x in page.items}
    assert by == {"copart", "iaai"}
