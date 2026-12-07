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
        listing.published_at = now_kyiv() - timedelta(days=40)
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


class GapHealImportTests(unittest.TestCase):
    def test_heal_helpers_importable(self):
        from app.services.notifications.queue_hygiene import (
            count_monitor_telegram_gaps,
            heal_monitor_telegram_gaps,
        )

        self.assertTrue(callable(count_monitor_telegram_gaps))
        self.assertTrue(callable(heal_monitor_telegram_gaps))


if __name__ == "__main__":
    unittest.main()
