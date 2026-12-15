"""Regression checks for live-search pool sizing / timeouts."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

from app.core.timezone import KYIV_TZ
from app.schemas.schemas import ListingOut, PaginatedListings, SearchFilters
from app.services.search import multi_source, pool_cache
from app.services.search.search_endpoint import _pool_market_total_for_cache


def _listing(listing_id: str, source: str, *, minutes_ago: int = 0) -> ListingOut:
    published = datetime(2026, 7, 17, 12, 0, tzinfo=KYIV_TZ) - timedelta(minutes=minutes_ago)
    return ListingOut(
        id=listing_id,
        source=source,
        title=f"{source} {listing_id}",
        brand="BMW",
        model="X5",
        year=2019,
        price=10_000,
        currency="USD",
        mileage=80_000,
        fuel="Бензин",
        transmission="Автомат",
        region="Київ",
        description=None,
        images=[],
        url=f"https://example.com/{listing_id}",
        seller_type="private",
        vin=None,
        source_data=None,
        price_history=[],
        is_duplicate=False,
        published_at=published,
        found_at=published,
    )


class LiveSearchPoolConfigTests(unittest.TestCase):
    def test_auto_ria_hydrate_caps_are_tight(self):
        self.assertLessEqual(multi_source.AUTO_RIA_INFO_HYDRATE_CAP, 40)
        self.assertLessEqual(multi_source.AUTO_RIA_PRICE_SORT_HYDRATE_CAP, 80)
        self.assertLessEqual(multi_source.AR_MODEL_POST_FILTER_CAP, 40)
        self.assertGreaterEqual(multi_source.AUTO_RIA_ID_COLLECT_CAP, 1000)
        self.assertEqual(multi_source._auto_ria_hydrate_cap("newest"), multi_source.AUTO_RIA_INFO_HYDRATE_CAP)
        self.assertEqual(
            multi_source._auto_ria_hydrate_cap("price_asc"),
            multi_source.AUTO_RIA_PRICE_SORT_HYDRATE_CAP,
        )

    def test_split_ar_ids_hydrates_interleaved_window(self):
        used, new = multi_source._split_ar_ids_for_hydrate(
            ["n:1", "10", "n:2", "11", "n:3", "12"],
            4,
        )
        self.assertEqual(used, ["10", "11"])
        self.assertEqual(new, ["1", "2"])

    def test_live_pool_ttl_is_five_to_ten_minutes(self):
        self.assertGreaterEqual(pool_cache.LIVE_POOL_TTL_SECONDS, 300)
        self.assertLessEqual(pool_cache.LIVE_POOL_TTL_SECONDS, 600)

    def test_pool_caps_support_full_catalog(self):
        self.assertGreaterEqual(pool_cache.LIVE_POOL_SIZE, 2000)
        self.assertGreaterEqual(multi_source.SOURCE_POOL_CAP, 2000)
        self.assertEqual(pool_cache.LIVE_POOL_SIZE, multi_source.SOURCE_POOL_CAP)
        self.assertLessEqual(multi_source.OLX_SEARCH_TIMEOUT_SECONDS, 25.0)

    def test_auto_ria_pool_timeout_defined(self):
        self.assertGreater(multi_source.AUTO_RIA_POOL_TIMEOUT_SECONDS, 0)
        self.assertGreater(multi_source.OLX_SEARCH_TIMEOUT_SECONDS, 0)

    def test_merge_multi_source_newest_is_globally_sorted(self):
        batches = [
            (
                "auto_ria",
                PaginatedListings(
                    items=[_listing("a20h", "auto_ria", minutes_ago=20 * 60)],
                    total=1,
                    page=1,
                    per_page=1,
                    pages=1,
                ),
            ),
            (
                "olx",
                PaginatedListings(
                    items=[
                        _listing("o1d", "olx", minutes_ago=24 * 60),
                        _listing("o6d", "olx", minutes_ago=6 * 24 * 60),
                    ],
                    total=2,
                    page=1,
                    per_page=2,
                    pages=1,
                ),
            ),
        ]
        page_items, _, _ = multi_source._merge_multi_source_page(
            batches,
            page=1,
            per_page=3,
            sort_by="newest",
        )
        self.assertEqual([item.id for item in page_items], ["a20h", "o1d", "o6d"])

    def test_fair_merge_newest_prefers_source_blend(self):
        batches = [
            (
                "auto_ria",
                PaginatedListings(
                    items=[_listing(f"a{i}", "auto_ria", minutes_ago=i) for i in range(30)],
                    total=30,
                    page=1,
                    per_page=30,
                    pages=1,
                ),
            ),
            (
                "olx",
                PaginatedListings(
                    items=[_listing(f"o{i}", "olx", minutes_ago=i + 40) for i in range(20)],
                    total=20,
                    page=1,
                    per_page=20,
                    pages=1,
                ),
            ),
            (
                "telegram",
                PaginatedListings(
                    items=[_listing(f"t{i}", "telegram", minutes_ago=i + 80) for i in range(20)],
                    total=20,
                    page=1,
                    per_page=20,
                    pages=1,
                ),
            ),
        ]
        page_items, nav_total, _market = multi_source._fair_merge_slice(
            batches,
            page=1,
            per_page=9,
            sort_by="newest",
        )
        self.assertEqual([item.id for item in page_items[:3]], ["o0", "t0", "a0"])
        self.assertGreaterEqual(nav_total, len(page_items))

    def test_sorted_merge_price_stays_global(self):
        batches = [
            (
                "auto_ria",
                PaginatedListings(
                    items=[_listing("a0", "auto_ria", minutes_ago=0)],
                    total=1,
                    page=1,
                    per_page=1,
                    pages=1,
                ),
            ),
            (
                "olx",
                PaginatedListings(
                    items=[_listing("o0", "olx", minutes_ago=0)],
                    total=1,
                    page=1,
                    per_page=1,
                    pages=1,
                ),
            ),
        ]
        page_items, _, _ = multi_source._sorted_merge_slice(
            batches,
            page=1,
            per_page=2,
            sort_by="price_asc",
        )
        self.assertEqual(len(page_items), 2)


class AutoRiaHtmlRemainingTests(unittest.TestCase):
    def test_html_remaining_ignores_other_sources(self):
        slots = (
            [{"s": "r", "i": str(i)} for i in range(40)]
            + [{"s": "o", "d": {}} for _ in range(21)]
        )
        self.assertEqual(pool_cache.auto_ria_slot_count(slots), 40)
        self.assertEqual(pool_cache.auto_ria_html_remaining(slots, 110), 70)

    def test_html_remaining_zero_when_catalog_loaded(self):
        slots = [{"s": "r", "i": str(i)} for i in range(110)]
        self.assertEqual(pool_cache.auto_ria_html_remaining(slots, 110), 0)

    def test_pool_market_total_for_cache_hides_equal_headline(self):
        self.assertIsNone(
            _pool_market_total_for_cache(model_post_filter=False, market_total=61, nav_total=61)
        )
        self.assertEqual(
            _pool_market_total_for_cache(model_post_filter=False, market_total=110, nav_total=61),
            110,
        )
        self.assertEqual(
            _pool_market_total_for_cache(model_post_filter=False, market_total=110, nav_total=131),
            110,
        )


class CollapsePoolTotalsTests(unittest.TestCase):
    def test_small_pool_counts_unique_cards_not_raw_slots(self):
        total, pages, offers, dups = pool_cache.collapse_pool_totals(
            slot_total=3,
            unique_count=2,
            page=1,
            per_page=20,
            slot_count=3,
        )
        self.assertEqual(total, 2)
        self.assertEqual(pages, 1)
        self.assertEqual(offers, 3)
        self.assertEqual(dups, 1)

    def test_large_pool_keeps_slot_pagination(self):
        total, pages, offers, dups = pool_cache.collapse_pool_totals(
            slot_total=200,
            unique_count=20,
            page=1,
            per_page=20,
            slot_count=200,
        )
        self.assertEqual(total, 200)
        self.assertEqual(pages, 10)
        self.assertEqual(offers, 200)
        self.assertIsNone(dups)

    def test_no_duplicates(self):
        total, pages, offers, dups = pool_cache.collapse_pool_totals(
            slot_total=2,
            unique_count=2,
            page=1,
            per_page=20,
            slot_count=2,
        )
        self.assertEqual(total, 2)
        self.assertEqual(offers, 2)
        self.assertEqual(dups, 0)
        self.assertEqual(pages, 1)

    def test_remote_html_more_keeps_pagination(self):
        total, pages, offers, dups = pool_cache.collapse_pool_totals(
            slot_total=28,
            unique_count=20,
            page=1,
            per_page=20,
            slot_count=28,
            remote_more=True,
        )
        self.assertEqual(total, 28)
        self.assertEqual(pages, 2)
        self.assertIsNone(dups)

    def test_market_extra_slots_keep_pagination(self):
        total, pages, offers, dups = pool_cache.collapse_pool_totals(
            slot_total=1573,
            unique_count=20,
            page=1,
            per_page=20,
            slot_count=28,
        )
        self.assertEqual(total, 1573)
        self.assertEqual(pages, 79)
        self.assertIsNone(dups)


class HtmlExtendPagesTests(unittest.TestCase):
    def test_deficit_maps_to_one_or_two_pages(self):
        self.assertEqual(pool_cache.html_pages_for_deficit(0), 0)
        self.assertEqual(pool_cache.html_pages_for_deficit(12), 1)
        self.assertEqual(pool_cache.html_pages_for_deficit(20), 1)
        self.assertEqual(pool_cache.html_pages_for_deficit(40), 2)
        self.assertEqual(pool_cache.html_pages_for_deficit(200), 2)


class HydrateHtmlCardSkipInfoTests(unittest.IsolatedAsyncioTestCase):
    async def test_html_card_skips_auto_ria_info(self):
        html = _listing("auto_ria_40307001", "auto_ria")
        html = html.model_copy(
            update={"source_data": {"html_search": True, "title": "HTML"}}
        )
        slots = [{"s": "r", "i": "40307001", "d": html.model_dump(mode="json")}]
        with patch(
            "app.services.search.pool_cache._batch_hydrate_auto_ria",
            new_callable=AsyncMock,
            return_value={},
        ) as used_mock, patch(
            "app.services.search.pool_cache._batch_hydrate_new_auto_ria",
            new_callable=AsyncMock,
            return_value={},
        ) as new_mock:
            items = await pool_cache._hydrate_page_slots(slots)
        used_mock.assert_awaited_once()
        new_mock.assert_awaited_once()
        self.assertEqual(used_mock.await_args.args[0], [])
        self.assertEqual(new_mock.await_args.args[0], [])
        self.assertEqual(
            used_mock.await_args.kwargs["html_cards"]["40307001"].id,
            "auto_ria_40307001",
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].id, "auto_ria_40307001")


class SlicePoolUniquePageTests(unittest.IsolatedAsyncioTestCase):
    async def test_backfills_duplicates_and_sorts_by_published_at(self):
        vin = "WBA8E9C50HK123456"
        slots: list[dict] = []
        for i in range(8):
            item = _listing(f"auto_ria_{i}", "auto_ria", minutes_ago=24 * 60)
            item = item.model_copy(update={"vin": vin})
            slots.append({"s": "o", "d": item.model_dump(mode="json")})
        for i, mins in enumerate((180, 5, 60, 10_000), start=10):
            item = _listing(f"auto_ria_{i}", "auto_ria", minutes_ago=mins)
            slots.append({"s": "o", "d": item.model_dump(mode="json")})

        async def no_db(items):
            from app.services.listings.duplicates import mark_duplicates_in_pool

            return mark_duplicates_in_pool(items)

        with patch.object(pool_cache, "_apply_vin_mirrors_to_page", no_db):
            result = await pool_cache.slice_pool(
                {"slots": slots, "total": len(slots), "market_total": 40},
                page=1,
                per_page=5,
                filters=None,
                sort_by="newest",
            )

        self.assertEqual(len(result.items), 5)
        self.assertEqual(
            [item.id for item in result.items],
            ["auto_ria_11", "auto_ria_12", "auto_ria_10", "auto_ria_0", "auto_ria_13"],
        )


class MonitorMultiSourceFixesTests(unittest.TestCase):
    def test_monitor_pool_timeouts_exceed_http_client(self):
        live = SearchFilters(brand="BMW")
        monitor = SearchFilters(brand="BMW", published_within_hours=24)
        self.assertEqual(multi_source.olx_timeout_seconds(live), 12.0)
        self.assertGreaterEqual(multi_source.olx_timeout_seconds(monitor), 28.0)
        self.assertEqual(
            multi_source.pool_timeout_seconds(multi_source.IMPERIYA_POOL_TIMEOUT_SECONDS, live),
            12.0,
        )
        self.assertGreaterEqual(
            multi_source.pool_timeout_seconds(multi_source.CAR_MARKET_POOL_TIMEOUT_SECONDS, monitor),
            28.0,
        )
        self.assertGreaterEqual(
            multi_source.pool_timeout_seconds(multi_source.REONO_POOL_TIMEOUT_SECONDS, monitor),
            28.0,
        )

    def test_monitor_merge_uses_fair_blend(self):
        batches = [
            (
                "auto_ria",
                PaginatedListings(
                    items=[_listing(f"a{i}", "auto_ria", minutes_ago=i) for i in range(20)],
                    total=20,
                    page=1,
                    per_page=20,
                    pages=1,
                ),
            ),
            (
                "olx",
                PaginatedListings(
                    items=[_listing(f"o{i}", "olx", minutes_ago=i + 30) for i in range(10)],
                    total=10,
                    page=1,
                    per_page=10,
                    pages=1,
                ),
            ),
        ]
        fair_page, _, _ = multi_source._merge_multi_source_page(
            batches, page=1, per_page=6, sort_by="published_desc", fair=True
        )
        live_page, _, _ = multi_source._merge_multi_source_page(
            batches, page=1, per_page=6, sort_by="published_desc", fair=False
        )
        self.assertTrue(any(i.source == "olx" for i in fair_page))
        self.assertEqual(fair_page[0].source, "olx")
        self.assertTrue(all(i.source == "auto_ria" for i in live_page[:6]))

    def test_published_age_keeps_recent_olx_bump_not_ancient(self):
        now = datetime.now(tz=KYIV_TZ)
        # OLX bump лише в MONITOR_MAX_PUBLISHED_AGE_DAYS (7); 10d уже відсікається.
        recent_bump = _listing("olx_ok", "olx", minutes_ago=0).model_copy(
            update={
                "published_at": now - timedelta(days=5),
                "refreshed_at": now - timedelta(hours=2),
            }
        )
        kept = multi_source._filter_listings_by_published_age(
            [recent_bump], timedelta(hours=24)
        )
        self.assertEqual([i.id for i in kept], ["olx_ok"])

        outside_horizon = recent_bump.model_copy(
            update={
                "id": "olx_10d",
                "published_at": now - timedelta(days=10),
                "refreshed_at": now - timedelta(hours=1),
            }
        )
        ancient = recent_bump.model_copy(
            update={
                "id": "olx_ancient",
                "published_at": now - timedelta(days=120),
                "refreshed_at": now - timedelta(hours=1),
            }
        )
        ar_ancient = _listing("auto_ria_ancient", "auto_ria", minutes_ago=0).model_copy(
            update={
                "published_at": now - timedelta(days=120),
                "refreshed_at": now - timedelta(minutes=30),
            }
        )
        ar_bump = _listing("auto_ria_ok", "auto_ria", minutes_ago=0).model_copy(
            update={
                "published_at": now - timedelta(days=4),
                "refreshed_at": now - timedelta(hours=1),
            }
        )
        kept_ar = multi_source._filter_listings_by_published_age(
            [ar_bump], timedelta(hours=24)
        )
        self.assertEqual([i.id for i in kept_ar], ["auto_ria_ok"])

        dropped = multi_source._filter_listings_by_published_age(
            [outside_horizon, ancient, ar_ancient], timedelta(hours=24)
        )
        self.assertEqual(dropped, [])


if __name__ == "__main__":
    unittest.main()
