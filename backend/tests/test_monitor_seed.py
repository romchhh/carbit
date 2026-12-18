"""Тести seed baseline для моніторингів."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.timezone import KYIV_TZ, now_kyiv
from app.schemas.schemas import ListingOut


def _listing(**kwargs) -> ListingOut:
    base = dict(
        id="auto_ria_1",
        source="auto_ria",
        title="BMW 320",
        brand="BMW",
        model="320",
        year=2019,
        price=15000,
        currency="USD",
        mileage=80000,
        fuel="Бензин",
        transmission="Автомат",
        region="Київ",
        description=None,
        images=[],
        url="https://example.com",
        seller_type="private",
        vin=None,
        source_data=None,
        price_history=[],
        is_duplicate=False,
        published_at=datetime(2026, 7, 1, tzinfo=KYIV_TZ),
        found_at=datetime(2026, 7, 1, tzinfo=KYIV_TZ),
    )
    base.update(kwargs)
    return ListingOut(**base)


class SeedBaselineTests(unittest.IsolatedAsyncioTestCase):
    async def test_seed_does_not_increment_new_count(self):
        from app.services.parser.linking import seed_search_baseline

        search = MagicMock()
        search.id = "search-1"
        search.new_count = 0
        search.total_count = 0

        listing = MagicMock()
        listing.id = "auto_ria_1"

        db = AsyncMock()
        db.scalar = AsyncMock(return_value=None)
        db.add = MagicMock()
        db.flush = AsyncMock()

        with patch(
            "app.services.listings.upsert.upsert_listing_with_mirrors",
            AsyncMock(return_value=listing),
        ):
            linked = await seed_search_baseline(db, search, [_listing()])

        self.assertEqual(linked, 1)
        self.assertEqual(search.new_count, 0)
        self.assertEqual(search.total_count, 1)
        added = db.add.call_args[0][0]
        self.assertFalse(added.is_new)

    async def test_seed_passes_alternate_sources_to_upsert(self):
        from app.schemas.schemas import ListingSourceLink
        from app.services.parser.linking import seed_search_baseline

        search = MagicMock()
        search.id = "search-1"
        search.new_count = 0
        search.total_count = 0

        db = AsyncMock()
        db.scalar = AsyncMock(return_value=None)
        db.add = MagicMock()
        db.flush = AsyncMock()

        upsert = AsyncMock(side_effect=lambda _db, data: MagicMock(id=data.id))
        with patch("app.services.listings.upsert.upsert_listing_with_mirrors", upsert):
            linked = await seed_search_baseline(
                db,
                search,
                [
                    _listing(
                        alternate_sources=[
                            ListingSourceLink(
                                source="olx",
                                url="https://olx.example/1",
                                id="olx_1",
                            )
                        ]
                    )
                ],
            )

        self.assertEqual(linked, 1)
        self.assertEqual(upsert.await_count, 1)
        payload = upsert.await_args.args[1]
        self.assertEqual(payload.id, "auto_ria_1")
        self.assertEqual(len(payload.alternate_sources), 1)
        self.assertEqual(payload.alternate_sources[0].id, "olx_1")


class LinkFreshnessTests(unittest.IsolatedAsyncioTestCase):
    async def test_stale_monitor_listing_linked_without_telegram(self):
        """Моніторинг: старі авто лінкуємо в кабінет без TG і без бейджа «нове»."""
        from app.services.parser.linking import link_listing_to_search

        search = MagicMock()
        search.id = "search-1"
        search.user_id = "user-1"
        search.new_count = 0
        search.total_count = 0

        listing = MagicMock()
        listing.id = "auto_ria_old"
        listing.published_at = now_kyiv() - timedelta(days=4)
        listing.found_at = now_kyiv() - timedelta(days=4)

        db = AsyncMock()
        db.scalar = AsyncMock(return_value=None)
        db.get = AsyncMock(return_value=listing)
        db.add = MagicMock()
        db.flush = AsyncMock()

        with patch(
            "app.services.parser.linking.notify_monitor_listing_after_link",
            AsyncMock(return_value=True),
        ) as notify:
            linked, sent = await link_listing_to_search(
                db,
                search=search,
                listing_id=listing.id,
                notify=True,
                user=MagicMock(id="user-1"),
                max_notification_hours=6,
            )

        self.assertTrue(linked)
        self.assertFalse(sent)
        notify.assert_not_awaited()
        added = db.add.call_args[0][0]
        self.assertFalse(added.is_new)
        self.assertEqual(search.new_count, 0)
        self.assertEqual(search.total_count, 1)

    async def test_live_daybucket_does_not_overwrite_create_date(self):
        """Старший create-date не замінюється «сьогодні» з live-картки."""
        from app.services.parser.linking import link_listing_to_search

        search = MagicMock()
        search.id = "search-1"
        search.user_id = "user-1"
        search.new_count = 0
        search.total_count = 0

        create = now_kyiv() - timedelta(days=10)
        listing = MagicMock()
        listing.id = "auto_ria_bumped"
        listing.published_at = create
        listing.found_at = now_kyiv() - timedelta(days=10)
        live = now_kyiv() - timedelta(hours=1)

        db = AsyncMock()
        db.scalar = AsyncMock(return_value=None)
        db.get = AsyncMock(return_value=listing)
        db.add = MagicMock()
        db.flush = AsyncMock()
        user = MagicMock(id="user-1")

        with patch(
            "app.services.parser.linking.notify_monitor_listing_after_link",
            AsyncMock(return_value=True),
        ) as notify:
            linked, sent = await link_listing_to_search(
                db,
                search=search,
                listing_id=listing.id,
                notify=True,
                user=user,
                max_notification_hours=24,
                live_published_at=live,
            )

        self.assertTrue(linked)
        self.assertFalse(sent)
        self.assertEqual(listing.published_at, create)
        notify.assert_not_awaited()
        added = db.add.call_args[0][0]
        self.assertFalse(added.is_new)
        self.assertEqual(search.new_count, 0)

    async def test_monitor_is_new_requires_notification(self):
        """Інваріант: без Notification is_new лишається False."""
        from app.services.parser.linking import link_listing_to_search

        search = MagicMock()
        search.id = "search-1"
        search.user_id = "user-1"
        search.new_count = 0
        search.total_count = 0

        listing = MagicMock()
        listing.id = "auto_ria_fresh"
        listing.published_at = now_kyiv() - timedelta(hours=1)
        listing.found_at = now_kyiv() - timedelta(days=30)

        db = AsyncMock()
        db.scalar = AsyncMock(return_value=None)
        db.get = AsyncMock(return_value=listing)
        db.add = MagicMock()
        db.flush = AsyncMock()

        with patch(
            "app.services.parser.linking.notify_monitor_listing_after_link",
            AsyncMock(return_value=False),
        ):
            linked, ensured = await link_listing_to_search(
                db,
                search=search,
                listing_id=listing.id,
                notify=True,
                user=MagicMock(id="user-1"),
                max_notification_hours=24,
            )

        self.assertTrue(linked)
        self.assertFalse(ensured)
        added = db.add.call_args[0][0]
        self.assertFalse(added.is_new)
        self.assertEqual(search.new_count, 0)
        self.assertEqual(search.total_count, 1)

    async def test_existing_bump_skips_ancient_published_at(self):
        """Бамп сьогодні не рятує лот, опублікований місяці тому."""
        from app.services.parser.linking import link_listing_to_search

        search = MagicMock()
        search.id = "search-1"
        search.user_id = "user-1"
        search.new_count = 0

        listing = MagicMock()
        listing.id = "auto_ria_q8_old"
        listing.published_at = now_kyiv() - timedelta(days=120)
        listing.refreshed_at = None
        listing.found_at = now_kyiv() - timedelta(days=30)

        existing = MagicMock()
        existing.is_new = False
        existing.first_seen_at = now_kyiv() - timedelta(days=30)
        prior_tg = MagicMock()
        prior_tg.created_at = now_kyiv() - timedelta(days=10)
        prior_tg.sent_telegram = True

        db = AsyncMock()
        db.scalar = AsyncMock(side_effect=[existing, prior_tg])
        db.get = AsyncMock(return_value=listing)
        db.flush = AsyncMock()

        with patch(
            "app.services.parser.linking.notify_monitor_listing_after_link",
            AsyncMock(return_value=True),
        ) as notify:
            linked, sent = await link_listing_to_search(
                db,
                search=search,
                listing_id=listing.id,
                notify=True,
                user=MagicMock(id="user-1"),
                max_notification_hours=24,
                live_published_at=listing.published_at,
                live_refreshed_at=now_kyiv() - timedelta(minutes=10),
            )

        self.assertFalse(linked)
        self.assertFalse(sent)
        notify.assert_not_awaited()

    async def test_seed_without_refresh_after_first_seen_skips_renotify(self):
        """Seed уже в кабінеті: той самий refreshed_at ≤ first_seen → без TG."""
        from app.services.parser.linking import link_listing_to_search

        search = MagicMock()
        search.id = "search-1"
        search.user_id = "user-1"
        search.new_count = 0

        first_seen = now_kyiv() - timedelta(hours=2)
        listing = MagicMock()
        listing.id = "auto_ria_seed"
        listing.published_at = now_kyiv() - timedelta(days=2)
        listing.refreshed_at = first_seen - timedelta(minutes=5)
        listing.found_at = first_seen

        existing = MagicMock()
        existing.is_new = False
        existing.first_seen_at = first_seen

        db = AsyncMock()
        db.scalar = AsyncMock(return_value=existing)
        db.get = AsyncMock(return_value=listing)
        db.flush = AsyncMock()

        with patch(
            "app.services.parser.linking.notify_monitor_listing_after_link",
            AsyncMock(return_value=True),
        ) as notify:
            linked, sent = await link_listing_to_search(
                db,
                search=search,
                listing_id=listing.id,
                notify=True,
                user=MagicMock(id="user-1"),
                max_notification_hours=24,
                live_refreshed_at=listing.refreshed_at,
            )

        self.assertFalse(linked)
        self.assertFalse(sent)
        notify.assert_not_awaited()

    async def test_existing_bump_renotifies_via_refreshed_at(self):
        """Day-bucket published ≤ last TG, але refreshed новіший після cooldown → повторний TG."""
        from app.services.parser.linking import link_listing_to_search

        search = MagicMock()
        search.id = "search-1"
        search.user_id = "user-1"
        search.new_count = 0

        day_bucket = now_kyiv().replace(hour=0, minute=0, second=0, microsecond=0)
        listing = MagicMock()
        listing.id = "auto_ria_q8"
        listing.published_at = day_bucket
        listing.refreshed_at = None
        listing.found_at = now_kyiv() - timedelta(days=30)

        existing = MagicMock()
        existing.is_new = False
        existing.first_seen_at = now_kyiv() - timedelta(days=5)

        # Попередній TG давно (поза 12h cooldown), інакше бамп ігнорується.
        prior_tg = MagicMock()
        prior_tg.created_at = now_kyiv() - timedelta(hours=13)
        prior_tg.sent_telegram = True

        live_refresh = now_kyiv() - timedelta(minutes=20)

        db = AsyncMock()
        db.scalar = AsyncMock(side_effect=[existing, prior_tg])
        db.get = AsyncMock(return_value=listing)
        db.flush = AsyncMock()
        user = MagicMock(id="user-1")

        with patch(
            "app.services.parser.linking.notify_monitor_listing_after_link",
            AsyncMock(return_value=True),
        ) as notify:
            linked, sent = await link_listing_to_search(
                db,
                search=search,
                listing_id=listing.id,
                notify=True,
                user=user,
                max_notification_hours=24,
                live_published_at=day_bucket,
                live_refreshed_at=live_refresh,
            )

        self.assertFalse(linked)
        self.assertTrue(sent)
        self.assertEqual(listing.refreshed_at, live_refresh)
        self.assertTrue(existing.is_new)
        notify.assert_awaited_once()

    async def test_existing_bump_skips_within_renotify_cooldown(self):
        """Часті refreshed_at бампи протягом 12 год не повинні слати дублі TG."""
        from app.services.parser.linking import link_listing_to_search

        search = MagicMock()
        search.id = "search-1"
        search.user_id = "user-1"
        search.new_count = 0

        day_bucket = now_kyiv().replace(hour=0, minute=0, second=0, microsecond=0)
        listing = MagicMock()
        listing.id = "auto_ria_q8"
        listing.published_at = day_bucket
        listing.refreshed_at = None
        listing.found_at = now_kyiv() - timedelta(days=30)

        existing = MagicMock()
        existing.is_new = False
        existing.first_seen_at = now_kyiv() - timedelta(days=5)

        prior_tg = MagicMock()
        prior_tg.created_at = now_kyiv() - timedelta(minutes=40)
        prior_tg.sent_telegram = True

        live_refresh = now_kyiv() - timedelta(minutes=5)

        db = AsyncMock()
        db.scalar = AsyncMock(side_effect=[existing, prior_tg])
        db.get = AsyncMock(return_value=listing)
        db.flush = AsyncMock()

        with patch(
            "app.services.parser.linking.notify_monitor_listing_after_link",
            AsyncMock(return_value=True),
        ) as notify:
            linked, sent = await link_listing_to_search(
                db,
                search=search,
                listing_id=listing.id,
                notify=True,
                user=MagicMock(id="user-1"),
                max_notification_hours=24,
                live_published_at=day_bucket,
                live_refreshed_at=live_refresh,
            )

        self.assertFalse(linked)
        self.assertFalse(sent)
        notify.assert_not_awaited()

    async def test_existing_bump_skips_when_tg_after_bump(self):
        from app.services.parser.linking import link_listing_to_search

        search = MagicMock()
        search.id = "search-1"
        search.user_id = "user-1"
        search.new_count = 0

        bump = now_kyiv() - timedelta(hours=2)
        listing = MagicMock()
        listing.id = "auto_ria_q8"
        listing.published_at = bump
        listing.refreshed_at = bump
        listing.found_at = now_kyiv() - timedelta(days=10)

        existing = MagicMock()
        existing.is_new = False
        existing.first_seen_at = now_kyiv() - timedelta(days=5)

        prior_tg = MagicMock()
        prior_tg.created_at = bump + timedelta(minutes=5)

        db = AsyncMock()
        db.scalar = AsyncMock(side_effect=[existing, prior_tg])
        db.get = AsyncMock(return_value=listing)
        db.flush = AsyncMock()

        with patch(
            "app.services.parser.linking.notify_monitor_listing_after_link",
            AsyncMock(return_value=True),
        ) as notify:
            linked, sent = await link_listing_to_search(
                db,
                search=search,
                listing_id=listing.id,
                notify=True,
                user=MagicMock(id="user-1"),
                max_notification_hours=24,
                live_published_at=bump,
                live_refreshed_at=bump,
            )

        self.assertFalse(linked)
        self.assertFalse(sent)
        notify.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
