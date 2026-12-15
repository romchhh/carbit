"""Інваріант monitor → Telegram: Notification без другого freshness-gate."""

from __future__ import annotations

import unittest
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.timezone import now_kyiv


class NotifyMonitorInvariantTests(unittest.IsolatedAsyncioTestCase):
    async def test_creates_notification_despite_stale_found_at(self):
        from app.services.notifications.service import notify_monitor_listing_after_link

        user = MagicMock()
        user.id = "u1"
        user.telegram_connected = True
        user.telegram_id = "123"

        listing = MagicMock()
        listing.id = "auto_ria_1"
        # Свіжий create-date, але старий found_at — раніше другий freshness-gate різав TG.
        listing.published_at = now_kyiv() - timedelta(hours=3)
        listing.found_at = now_kyiv() - timedelta(days=40)
        listing.source = MagicMock(value="auto_ria")

        search = MagicMock()
        search.id = "s1"
        sl = MagicMock()
        sl.is_new = True
        sl.notified_at = None

        note = MagicMock()
        note.sent_telegram = False
        note.payload = {}

        db = AsyncMock()
        # Немає недавнього TG-дубля (12h cooldown) → створюємо notification.
        db.scalar = AsyncMock(return_value=None)

        with (
            patch(
                "app.services.notifications.service.get_parser_settings",
                AsyncMock(return_value={"notify_telegram": True, "notification_max_published_hours": 6}),
            ),
            patch(
                "app.services.notifications.service.listing_matches_search_query",
                return_value=True,
            ),
            patch(
                "app.services.notifications.service.create_listing_notification",
                AsyncMock(return_value=note),
            ) as create,
            patch(
                "app.services.notifications.service._attempt_listing_match_telegram",
                AsyncMock(return_value=True),
            ),
            patch(
                "app.services.notifications.service.build_cross_source_telegram_alert",
                AsyncMock(return_value=(None, "🚗")),
            ),
            patch(
                "app.services.notifications.service.monitor_telegram_delivery_done",
                return_value=False,
            ),
        ):
            ok = await notify_monitor_listing_after_link(
                db, user, listing, search, sl=sl
            )

        self.assertTrue(ok)
        create.assert_awaited_once()
        kwargs = create.await_args.kwargs
        self.assertTrue(kwargs.get("skip_freshness_check"))

    async def test_skips_ancient_published_at_even_with_skip_freshness(self):
        from app.services.notifications.service import notify_monitor_listing_after_link

        user = MagicMock(id="u1", telegram_connected=True, telegram_id="123")
        listing = MagicMock()
        listing.id = "auto_ria_old"
        listing.published_at = now_kyiv() - timedelta(days=120)
        listing.found_at = now_kyiv()
        listing.source = MagicMock(value="auto_ria")
        search = MagicMock(id="s1")
        sl = MagicMock()
        db = AsyncMock()
        db.scalar = AsyncMock(return_value=None)

        with (
            patch(
                "app.services.notifications.service.get_parser_settings",
                AsyncMock(return_value={"notify_telegram": True}),
            ),
            patch(
                "app.services.notifications.service.listing_matches_search_query",
                return_value=True,
            ),
            patch(
                "app.services.notifications.service.create_listing_notification",
                AsyncMock(),
            ) as create,
        ):
            ok = await notify_monitor_listing_after_link(
                db, user, listing, search, sl=sl
            )

        self.assertFalse(ok)
        create.assert_not_awaited()


class GapHealImportTests(unittest.TestCase):
    def test_heal_helpers_importable(self):
        from app.services.notifications.queue_hygiene import (
            count_monitor_telegram_gaps,
            heal_monitor_telegram_gaps,
        )

        self.assertTrue(callable(count_monitor_telegram_gaps))
        self.assertTrue(callable(heal_monitor_telegram_gaps))


class MarkSeenInvariantTests(unittest.IsolatedAsyncioTestCase):
    async def test_keeps_is_new_without_notified_at(self):
        from app.services.parser.results import mark_search_listings_seen

        search = MagicMock()
        search.id = "s1"
        search.user_id = "u1"
        search.new_count = 1

        row = MagicMock()
        row.is_new = True
        row.notified_at = None
        row.listing_id = "l1"

        owner = MagicMock()
        owner.telegram_connected = True
        owner.telegram_id = "1"

        db = AsyncMock()
        db.scalars = AsyncMock(
            return_value=MagicMock(all=MagicMock(return_value=[row]))
        )
        db.get = AsyncMock(return_value=owner)
        db.flush = AsyncMock()

        cleared = await mark_search_listings_seen(db, search)
        self.assertEqual(cleared, 0)
        self.assertTrue(row.is_new)
        self.assertEqual(search.new_count, 1)


if __name__ == "__main__":
    unittest.main()
