"""Тести швидкого scheduler-тіка: budget, staleness, sleep, parallel claim."""

from __future__ import annotations

import asyncio
import unittest
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.timezone import now_kyiv
from app.schemas.schemas import SearchFilters
from app.services.parser.filter_groups import FilterGroup
from app.services.parser.runner import (
    _process_groups_parallel,
    cycle_work_budget_seconds,
    group_concurrency_for_db,
    next_cycle_sleep_seconds,
    sort_groups_by_staleness,
)


def _group(key: str, *search_ids: str) -> FilterGroup:
    return FilterGroup(
        key=key,
        filters=SearchFilters(brand=key.upper()),
        search_ids=list(search_ids) or [key],
    )


class CycleSchedulingHelpersTests(unittest.TestCase):
    def test_budget_clamped(self):
        self.assertEqual(cycle_work_budget_seconds(300), 600)
        self.assertEqual(cycle_work_budget_seconds(60), 180)
        self.assertEqual(cycle_work_budget_seconds(120), 240)
        self.assertEqual(cycle_work_budget_seconds(900), 600)
        self.assertEqual(cycle_work_budget_seconds(0), 180)  # 0 → clamp 60 → budget 180
        self.assertEqual(cycle_work_budget_seconds(None), 600)

    def test_next_cycle_sleep_subtracts_elapsed(self):
        self.assertEqual(next_cycle_sleep_seconds(300, 40), 260)
        self.assertEqual(next_cycle_sleep_seconds(300, 290), 15)
        self.assertEqual(next_cycle_sleep_seconds(300, 500), 15)
        self.assertEqual(next_cycle_sleep_seconds(300, 0), 300)

    def test_worst_case_group_lag_under_one_hour(self):
        """Навіть якщо половину груп відкладаємо — не години очікування."""
        from app.services.parser.queue import CYCLE_LOCK_TTL, STALE_RUNNING_SECONDS
        from app.services.search.multi_source import (
            MONITOR_MARKETPLACE_TIMEOUT_SECONDS,
            MONITOR_OLX_TIMEOUT_SECONDS,
            olx_timeout_seconds,
            pool_timeout_seconds,
            CAR_MARKET_POOL_TIMEOUT_SECONDS,
        )
        from app.schemas.schemas import SearchFilters

        interval = 300
        budget = cycle_work_budget_seconds(interval)
        tick = budget + next_cycle_sleep_seconds(interval, budget)  # 600+15
        # 2 тіки: deferred → наступний staleness-прохід
        self.assertLess(tick, 15 * 60)
        self.assertLess(2 * tick, 60 * 60)
        from app.services.parser.queue import (
            CYCLE_HARD_TIMEOUT_SECONDS,
            DRAIN_JOBS_PER_TICK,
        )

        # TTL ≥ budget drain; інакше lock зникає під час довгого циклу.
        self.assertGreaterEqual(CYCLE_LOCK_TTL, 600)
        self.assertLessEqual(CYCLE_LOCK_TTL, 30 * 60)
        self.assertLessEqual(STALE_RUNNING_SECONDS, 30 * 60)
        self.assertGreaterEqual(CYCLE_HARD_TIMEOUT_SECONDS, CYCLE_LOCK_TTL - 300)
        self.assertLessEqual(CYCLE_HARD_TIMEOUT_SECONDS, CYCLE_LOCK_TTL)
        self.assertGreaterEqual(DRAIN_JOBS_PER_TICK, 1)
        self.assertLessEqual(DRAIN_JOBS_PER_TICK, 5)


        monitor = SearchFilters(brand="BMW", published_within_hours=24)
        self.assertGreaterEqual(olx_timeout_seconds(monitor), MONITOR_OLX_TIMEOUT_SECONDS)
        self.assertGreaterEqual(
            pool_timeout_seconds(CAR_MARKET_POOL_TIMEOUT_SECONDS, monitor),
            MONITOR_MARKETPLACE_TIMEOUT_SECONDS,
        )

    def test_sqlite_concurrency_is_one(self):
        self.assertEqual(group_concurrency_for_db("sqlite+aiosqlite:///x.db"), 1)
        self.assertEqual(
            group_concurrency_for_db("postgresql+asyncpg://u:p@h/db"),
            3,
        )

    def test_staleness_order_and_multi_search_min(self):
        now = now_kyiv()
        g_fresh = _group("fresh", "a")
        g_stale = _group("stale", "b")
        g_mixed = _group("mixed", "c1", "c2")  # один свіжий, один старий → як старий
        g_never = _group("never", "d")
        ordered = sort_groups_by_staleness(
            [g_fresh, g_stale, g_mixed, g_never],
            {
                "a": now - timedelta(minutes=3),
                "b": now - timedelta(hours=3),
                "c1": now - timedelta(minutes=1),
                "c2": now - timedelta(hours=5),
                "d": None,
            },
        )
        self.assertEqual([g.key for g in ordered], ["never", "mixed", "stale", "fresh"])


class ProcessGroupsParallelTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_groups(self):
        stats = await _process_groups_parallel(
            [],
            max_listings=50,
            notify=True,
            sources_only=None,
            budget_seconds=60,
            log=[],
        )
        self.assertEqual(stats["done"], 0)
        self.assertEqual(stats["deferred"], 0)

    async def test_processes_all_within_budget(self):
        groups = [_group(f"g{i}") for i in range(5)]
        log: list[str] = []
        calls: list[str] = []

        async def fake_process(db, group, **kwargs):
            calls.append(group.key)
            await asyncio.sleep(0.01)
            return 2, 1, 1

        session = AsyncMock()
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=None)

        with (
            patch("app.core.database.AsyncSessionLocal", return_value=session),
            patch("app.core.sqlite_retry.commit_session", AsyncMock()),
            patch("app.services.parser.runner._process_group", new=fake_process),
        ):
            stats = await _process_groups_parallel(
                groups,
                max_listings=50,
                notify=True,
                sources_only=None,
                budget_seconds=30,
                log=log,
                concurrency=2,
            )

        self.assertEqual(stats["done"], 5)
        self.assertEqual(stats["deferred"], 0)
        self.assertEqual(stats["found"], 10)
        self.assertEqual(stats["new"], 5)
        self.assertEqual(stats["notifications"], 5)
        self.assertEqual(stats["errors"], 0)
        self.assertEqual(sorted(calls), sorted(g.key for g in groups))
        self.assertTrue(any("done=5/5" in line for line in log))

    async def test_budget_defers_remaining_in_staleness_order(self):
        groups = [_group(f"g{i}") for i in range(6)]
        log: list[str] = []
        clock = {"t": 0.0}

        async def slow_process(db, group, **kwargs):
            # Після першої групи «витрачаємо» бюджет — наступні claim → deferred.
            clock["t"] += 2.0
            return 1, 0, 0

        session = AsyncMock()
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=None)

        with (
            patch("app.core.database.AsyncSessionLocal", return_value=session),
            patch("app.core.sqlite_retry.commit_session", AsyncMock()),
            patch("app.services.parser.runner._process_group", new=slow_process),
            patch("app.services.parser.runner.time.monotonic", side_effect=lambda: clock["t"]),
        ):
            stats = await _process_groups_parallel(
                groups,
                max_listings=50,
                notify=True,
                sources_only=None,
                budget_seconds=1,
                log=log,
                concurrency=1,
            )

        self.assertEqual(stats["done"], 1)
        self.assertEqual(stats["deferred"], 5)
        self.assertEqual(stats["done"] + stats["deferred"], 6)
        self.assertTrue(any("deferred=5" in line for line in log))

    async def test_group_error_counts_but_continues(self):
        groups = [_group("ok"), _group("bad"), _group("ok2")]
        log: list[str] = []

        async def flaky(db, group, **kwargs):
            if group.key == "bad":
                raise RuntimeError("boom")
            return 3, 2, 1

        session = AsyncMock()
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=None)

        with (
            patch("app.core.database.AsyncSessionLocal", return_value=session),
            patch("app.core.sqlite_retry.commit_session", AsyncMock()),
            patch("app.services.parser.runner._process_group", new=flaky),
        ):
            stats = await _process_groups_parallel(
                groups,
                max_listings=50,
                notify=True,
                sources_only=None,
                budget_seconds=30,
                log=log,
                concurrency=1,
            )

        self.assertEqual(stats["done"], 3)
        self.assertEqual(stats["errors"], 1)
        self.assertEqual(stats["found"], 6)
        self.assertEqual(stats["deferred"], 0)
        self.assertTrue(any("boom" in line or "Група bad" in line for line in log))


class RenotifyCooldownRegressionTests(unittest.IsolatedAsyncioTestCase):
    async def test_notify_after_link_skips_recent_same_listing(self):
        from app.services.notifications import service as notif_service
        from app.services.parser.linking import RENNOTIFY_COOLDOWN

        self.assertEqual(RENNOTIFY_COOLDOWN, notif_service.MONITOR_LISTING_RENNOTIFY_COOLDOWN)
        self.assertEqual(RENNOTIFY_COOLDOWN.total_seconds(), 12 * 3600)

        user = MagicMock(id="u1", telegram_connected=True, telegram_id="1")
        listing = MagicMock(id="auto_ria_1", published_at=now_kyiv() - timedelta(hours=2))
        search = MagicMock(id="s1")
        sl = MagicMock()
        recent = MagicMock(created_at=now_kyiv())

        db = AsyncMock()
        db.scalar = AsyncMock(return_value=recent)

        with (
            patch.object(
                notif_service,
                "get_parser_settings",
                AsyncMock(return_value={"notify_telegram": True}),
            ),
            patch.object(notif_service, "listing_matches_search_query", return_value=True),
            patch.object(
                notif_service,
                "create_listing_notification",
                AsyncMock(),
            ) as create,
        ):
            ok = await notif_service.notify_monitor_listing_after_link(
                db, user, listing, search, sl=sl
            )

        self.assertFalse(ok)
        create.assert_not_awaited()

    async def test_notify_after_link_creates_when_no_recent_tg(self):
        from app.services.notifications import service as notif_service

        user = MagicMock(id="u1", telegram_connected=True, telegram_id="1")
        listing = MagicMock(
            id="auto_ria_2",
            source=MagicMock(value="auto_ria"),
            published_at=now_kyiv() - timedelta(hours=2),
        )
        search = MagicMock(id="s1")
        sl = MagicMock()
        note = MagicMock(sent_telegram=False, payload={})

        db = AsyncMock()
        db.scalar = AsyncMock(return_value=None)

        with (
            patch.object(
                notif_service,
                "get_parser_settings",
                AsyncMock(return_value={"notify_telegram": True}),
            ),
            patch.object(notif_service, "listing_matches_search_query", return_value=True),
            patch.object(
                notif_service,
                "create_listing_notification",
                AsyncMock(return_value=note),
            ) as create,
            patch.object(
                notif_service,
                "_attempt_listing_match_telegram",
                AsyncMock(return_value=True),
            ),
            patch.object(
                notif_service,
                "build_cross_source_telegram_alert",
                AsyncMock(return_value=(None, "🚗")),
            ),
            patch.object(notif_service, "monitor_telegram_delivery_done", return_value=False),
        ):
            ok = await notif_service.notify_monitor_listing_after_link(
                db, user, listing, search, sl=sl
            )

        self.assertTrue(ok)
        create.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
