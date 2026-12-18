"""Моніторинг показує той самий live-пошук, що й дашборд."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from app.schemas.schemas import ListingOut, ListingSourceLink, PaginatedListings, SearchFilters
from app.services.parser.monitor_results import (
    _filters_for_live_monitor,
    get_monitor_results,
    overlay_monitor_new_flags,
)


def _listing(listing_id: str, **kwargs) -> ListingOut:
    now = datetime.now(timezone.utc)
    data = dict(
        id=listing_id,
        source="auto_ria",
        title="Zeekr 001",
        brand="Zeekr",
        model="001",
        year=2024,
        price=40000,
        currency="USD",
        mileage=1000,
        fuel="Електро",
        transmission="Автомат",
        region="Київ",
        description="",
        url=f"https://auto.ria.com/{listing_id}",
        images=[],
        seller_type="private",
        price_history=[],
        is_duplicate=False,
        published_at=now,
        found_at=now,
    )
    data.update(kwargs)
    return ListingOut(**data)


class OverlayMonitorFlagsTests(unittest.IsolatedAsyncioTestCase):
    async def test_marks_new_from_primary_or_mirror(self):
        items = [
            _listing("auto_ria_1"),
            _listing(
                "auto_ria_2",
                alternate_sources=[
                    ListingSourceLink(source="olx", url="https://olx.ua/2", id="olx_2")
                ],
            ),
            _listing("auto_ria_3"),
        ]
        db = AsyncMock()
        db.execute = AsyncMock(
            return_value=MagicMock(
                all=MagicMock(
                    return_value=[
                        ("auto_ria_1", True),
                        ("olx_2", True),
                        ("auto_ria_3", False),
                    ]
                )
            )
        )

        overlaid = await overlay_monitor_new_flags(db, "search-1", items)
        self.assertTrue(overlaid[0].is_new)
        self.assertTrue(overlaid[1].is_new)
        self.assertFalse(overlaid[2].is_new)


class MonitorLiveResultsTests(unittest.IsolatedAsyncioTestCase):
    def test_strips_worker_hour_window(self):
        filters = _filters_for_live_monitor(
            {"brand": "Zeekr", "model": "001", "published_within_hours": 6}
        )
        self.assertEqual(filters.brand, "Zeekr")
        self.assertIsNone(filters.published_within_hours)

    async def test_ua_monitor_uses_live_search_and_skips_rate_limit(self):
        search = MagicMock()
        search.id = "search-zeekr"
        search.filters = {"brand": "Zeekr", "model": "001"}

        live = PaginatedListings(
            items=[_listing("auto_ria_1"), _listing("auto_ria_2")],
            total=2,
            page=1,
            per_page=20,
            pages=1,
        )
        live_search = AsyncMock(return_value=live)
        overlay = AsyncMock(side_effect=lambda db, search_id, items: items)

        with (
            patch("app.services.search.search_endpoint.run_live_search", live_search),
            patch(
                "app.services.parser.monitor_results.overlay_monitor_new_flags",
                overlay,
            ),
        ):
            result = await get_monitor_results(
                AsyncMock(),
                search,
                user_id="user-1",
                page=1,
                per_page=20,
                sort_by="newest",
            )

        self.assertEqual([item.id for item in result.items], ["auto_ria_1", "auto_ria_2"])
        kwargs = live_search.await_args.kwargs
        self.assertEqual(kwargs["sort_by"], "newest")
        self.assertEqual(kwargs["mode"], "preview")
        self.assertTrue(kwargs["skip_rate_limit"])
        filters = live_search.await_args.args[0]
        self.assertIsInstance(filters, SearchFilters)
        self.assertEqual(filters.brand, "Zeekr")

    async def test_price_drops_stay_on_db(self):
        search = MagicMock()
        search.id = "search-1"
        search.filters = {"brand": "Zeekr"}
        db_result = PaginatedListings(items=[], total=0, page=1, per_page=20, pages=0)
        db_fetch = AsyncMock(return_value=db_result)
        live_search = AsyncMock()

        with (
            patch(
                "app.services.parser.monitor_results.get_search_results_from_db",
                db_fetch,
            ),
            patch("app.services.search.search_endpoint.run_live_search", live_search),
        ):
            await get_monitor_results(
                AsyncMock(),
                search,
                user_id="user-1",
                price_drops_only=True,
            )

        db_fetch.assert_awaited()
        live_search.assert_not_awaited()
        self.assertTrue(db_fetch.await_args.kwargs["price_drops_only"])
