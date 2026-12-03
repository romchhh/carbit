"""Алерт високого err rate Telegram Bot API."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from app.services.monitoring.telegram_bot_alerts import check_telegram_bot_error_alerts


class TelegramBotAlertTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_alert_when_healthy(self):
        with (
            patch(
                "app.services.monitoring.telegram_bot_alerts._read_hash_totals",
                new_callable=AsyncMock,
                side_effect=[
                    {"total": 100, "ok": 95, "err": 5},
                    {"total": 500, "ok": 480, "err": 20},
                ],
            ),
            patch(
                "app.services.monitoring.telegram_bot_alerts.notify_monitor_admins",
                new_callable=AsyncMock,
            ) as notify,
        ):
            stats = await check_telegram_bot_error_alerts()
        self.assertIsNone(stats["triggered"])
        notify.assert_not_awaited()

    async def test_alerts_on_hour_error_spike(self):
        with (
            patch(
                "app.services.monitoring.telegram_bot_alerts._read_hash_totals",
                new_callable=AsyncMock,
                side_effect=[
                    {"total": 100, "ok": 20, "err": 80},
                    {"total": 100, "ok": 20, "err": 80},
                ],
            ),
            patch(
                "app.services.monitoring.telegram_bot_alerts._mark_once",
                new_callable=AsyncMock,
                return_value=True,
            ),
            patch(
                "app.services.monitoring.telegram_bot_alerts.notify_monitor_admins",
                new_callable=AsyncMock,
            ) as notify,
        ):
            stats = await check_telegram_bot_error_alerts()
        self.assertEqual(stats["triggered"], "hour")
        notify.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
