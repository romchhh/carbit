import unittest
from datetime import timedelta

from app.core.timezone import now_kyiv
from app.services.auto_ria.constants import AUTO_RIA_TOP_3H, AUTO_RIA_TOP_HOUR
from app.services.notifications.freshness import (
    DEFAULT_NOTIFICATION_MAX_HOURS,
    auto_ria_top_for_max_hours,
    coerce_notification_max_hours,
    is_listing_fresh_for_notification,
)


class NotificationFreshnessTests(unittest.TestCase):
    def test_fresh_within_one_hour(self):
        now = now_kyiv()
        published = now - timedelta(minutes=45)
        self.assertTrue(is_listing_fresh_for_notification(published, max_hours=1, now=now))

    def test_stale_after_one_hour(self):
        now = now_kyiv()
        published = now - timedelta(hours=1, minutes=5)
        self.assertFalse(is_listing_fresh_for_notification(published, max_hours=1, now=now))

    def test_stale_one_day_old(self):
        now = now_kyiv()
        published = now - timedelta(days=1)
        self.assertFalse(is_listing_fresh_for_notification(published, max_hours=1, now=now))
        self.assertFalse(is_listing_fresh_for_notification(published, max_hours=2, now=now))

    def test_missing_published_at(self):
        self.assertFalse(is_listing_fresh_for_notification(None, max_hours=1))

    def test_missing_published_at_uses_discovered_at(self):
        now = now_kyiv()
        discovered = now - timedelta(minutes=20)
        self.assertTrue(
            is_listing_fresh_for_notification(
                None,
                max_hours=1,
                now=now,
                discovered_at=discovered,
            )
        )

    def test_coerce_hours(self):
        self.assertEqual(coerce_notification_max_hours("2"), 2.0)
        self.assertEqual(coerce_notification_max_hours(None), DEFAULT_NOTIFICATION_MAX_HOURS)
        self.assertEqual(coerce_notification_max_hours(-1), DEFAULT_NOTIFICATION_MAX_HOURS)
        self.assertEqual(coerce_notification_max_hours(48), 24.0)

    def test_monitor_window_respects_configured_hours(self):
        from app.services.notifications.freshness import monitor_telegram_window_hours

        self.assertEqual(monitor_telegram_window_hours(6), 6.0)
        self.assertEqual(monitor_telegram_window_hours(12), 12.0)
        self.assertEqual(monitor_telegram_window_hours(None), 6.0)
        self.assertEqual(monitor_telegram_window_hours(48), 24.0)

    def test_monitor_fresh_ignores_found_at_bypass(self):
        from datetime import timedelta

        from app.core.timezone import now_kyiv
        from app.services.notifications.freshness import is_listing_fresh_for_monitor

        now = now_kyiv()
        self.assertFalse(
            is_listing_fresh_for_monitor(
                now - timedelta(hours=12),
                max_hours=6,
                now=now,
            )
        )
        self.assertTrue(
            is_listing_fresh_for_monitor(
                now - timedelta(hours=2),
                max_hours=6,
                now=now,
            )
        )

    def test_auto_ria_top_mapping(self):
        self.assertEqual(auto_ria_top_for_max_hours(1), AUTO_RIA_TOP_HOUR)
        self.assertEqual(auto_ria_top_for_max_hours(2), AUTO_RIA_TOP_3H)


if __name__ == "__main__":
    unittest.main()
