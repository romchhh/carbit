"""Моніторинг AUTO.RIA не має ходити публічним ключем developers.ria.com."""

from __future__ import annotations

import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.core.timezone import KYIV_TZ
from app.schemas.schemas import ListingOut, SearchFilters


def _card(aid: str, *, hours_ago: float = 12) -> ListingOut:
    from datetime import timedelta

    published = datetime.now(KYIV_TZ) - timedelta(hours=hours_ago)
    return ListingOut(
        id=f"auto_ria_{aid}",
        source="auto_ria",
        title=f"Zeekr {aid}",
        brand="Zeekr",
        model="001",
        year=2024,
        price=40000,
        currency="USD",
        mileage=1000,
        region="Київ",
        fuel="Електро",
        transmission="Автомат",
        url=f"https://auto.ria.com/uk/auto_zeekr_001_{aid}.html",
        description="",
        images=[],
        seller_type="private",
        price_history=[],
        is_duplicate=False,
        published_at=published,
        found_at=published,
    )


class MonitorAutoRiaFreshTests(unittest.IsolatedAsyncioTestCase):
    async def test_fresh_window_does_not_use_public_rest_key(self):
        from app.services.search.multi_source import _fetch_source_pool

        filters = SearchFilters(brand="Zeekr", model="001", published_within_hours=24)
        discover = AsyncMock(
            return_value=SimpleNamespace(ids=[], cards={}, market_total=0, error=None)
        )
        hydrate = AsyncMock(return_value=[])
        collect = AsyncMock()

        with (
            patch("app.services.auto_ria.discover.discover_auto_ria", discover),
            patch("app.services.search.pool_cache.hydrate_tagged_auto_ria_ids", hydrate),
            patch("app.services.auto_ria.service.collect_auto_ria_ids", collect),
        ):
            await _fetch_source_pool(
                "auto_ria",
                filters,
                need=40,
                sort_by="published_desc",
            )

        discover.assert_awaited()
        collect.assert_not_awaited()

    async def test_cards_with_posted_date_skip_detail_hydrate(self):
        from app.services.search.multi_source import _fetch_source_pool

        card = _card("39923806", hours_ago=10)
        filters = SearchFilters(brand="Zeekr", model="001", published_within_hours=24)
        discover = AsyncMock(
            return_value=SimpleNamespace(
                ids=["39923806"],
                cards={"39923806": card},
                market_total=1,
                error=None,
            )
        )
        hydrate = AsyncMock(return_value=[])

        with (
            patch("app.services.auto_ria.discover.discover_auto_ria", discover),
            patch("app.services.search.pool_cache.hydrate_tagged_auto_ria_ids", hydrate),
        ):
            result = await _fetch_source_pool(
                "auto_ria",
                filters,
                need=40,
                sort_by="published_desc",
            )

        hydrate.assert_not_awaited()
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0].id, "auto_ria_39923806")
