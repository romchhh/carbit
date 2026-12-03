"""parser:settings не приймає небезпечно вузькі значення."""

from __future__ import annotations

import unittest

from app.services.parser.settings import (
    DEFAULT_SETTINGS,
    normalize_parser_settings,
)


class ParserSettingsBoundsTests(unittest.TestCase):
    def test_defaults_pass_through(self):
        normalized, fixed = normalize_parser_settings(dict(DEFAULT_SETTINGS))
        self.assertEqual(normalized["max_listings_per_group"], 150)
        self.assertEqual(normalized["notification_max_published_hours"], 6)
        self.assertEqual(fixed, [])

    def test_clamps_poison_values(self):
        normalized, fixed = normalize_parser_settings(
            {
                "max_listings_per_group": 10,
                "notification_max_published_hours": 1,
                "telegram_history_limit": 5,
            }
        )
        self.assertEqual(normalized["max_listings_per_group"], 50)
        self.assertEqual(normalized["notification_max_published_hours"], 6)
        self.assertEqual(normalized["telegram_history_limit"], 100)
        self.assertTrue(any(item.startswith("max_listings_per_group:") for item in fixed))
        self.assertTrue(
            any(item.startswith("notification_max_published_hours:") for item in fixed)
        )

    def test_caps_too_high(self):
        normalized, _fixed = normalize_parser_settings(
            {
                "max_listings_per_group": 9999,
                "notification_max_published_hours": 72,
            }
        )
        self.assertEqual(normalized["max_listings_per_group"], 500)
        self.assertEqual(normalized["notification_max_published_hours"], 24)


if __name__ == "__main__":
    unittest.main()
