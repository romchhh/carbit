#!/usr/bin/env python3
"""Фоновий worker: черга parse jobs + періодичний парсинг збережених пошуків."""
from __future__ import annotations

import asyncio
import logging
import sys
import uuid
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.database import AsyncSessionLocal  # noqa: E402
from app.core.timezone import now_kyiv  # noqa: E402
from app.models.models import ParseRun, ParseRunStatus  # noqa: E402
from app.services.health import beat  # noqa: E402
from app.services.parser.queue import (  # noqa: E402
    CYCLE_HARD_TIMEOUT_SECONDS,
    CYCLE_LOCK_TTL,
    DRAIN_JOBS_PER_TICK,
    STALE_RUNNING_SECONDS,
    acquire_cycle_lock,
    pop_parse_jobs,
    refresh_cycle_lock,
    release_cycle_lock,
)
from app.services.parser.runner import run_parser_cycle, run_parser_for_search  # noqa: E402
from app.services.parser.settings import get_parser_settings  # noqa: E402
from app.services.billing.maintenance import run_billing_maintenance  # noqa: E402
from sqlalchemy import select  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [worker] %(message)s")
logger = logging.getLogger("carbit.worker")


async def mark_stale_runs() -> None:
    cutoff = now_kyiv() - timedelta(seconds=STALE_RUNNING_SECONDS)
    async with AsyncSessionLocal() as db:
        rows = await db.scalars(
            select(ParseRun).where(
                ParseRun.status == ParseRunStatus.running,
                ParseRun.started_at < cutoff,
            )
        )
        stale = list(rows.all())
        for run in stale:
            run.status = ParseRunStatus.failed
            run.error = "Stale running parse (worker crash or timeout)"
            run.finished_at = now_kyiv()
            log = list(run.log or [])
            log.append("Позначено як failed: завислий running")
            run.log = log
        if stale:
            await db.commit()
            logger.warning("Marked %s stale ParseRun(s) as failed", len(stale))


async def drain_jobs() -> None:
    jobs = await pop_parse_jobs(limit=DRAIN_JOBS_PER_TICK)
    for job in jobs:
        search_id = job.get("search_id")
        if not search_id:
            continue
        async with AsyncSessionLocal() as db:
            try:
                await asyncio.wait_for(
                    run_parser_for_search(db, search_id),
                    timeout=180,
                )
                from app.services.notifications.service import deliver_pending_monitor_telegram

                await deliver_pending_monitor_telegram(db, search_ids=[search_id], limit=30)
                await db.commit()
                logger.info("Processed parse job for search %s", search_id)
            except asyncio.TimeoutError:
                await db.rollback()
                logger.error("Parse job timed out for search %s", search_id)
            except Exception:
                await db.rollback()
                logger.exception("Parse job failed for search %s", search_id)


async def run_billing_once() -> None:
    async with AsyncSessionLocal() as db:
        try:
            result = await run_billing_maintenance(db)
            await db.commit()
            if result.get("skipped"):
                logger.info("Billing maintenance skipped (%s)", result.get("reason"))
            else:
                logger.info(
                    "Billing maintenance: expired=%s past_due=%s",
                    result.get("expired_plans"),
                    result.get("past_due_cancelled"),
                )
        except Exception:
            await db.rollback()
            logger.exception("Billing maintenance failed")


async def run_auction_bidding_once() -> None:
    """Швидкий прохід: сповістити про старт торгів без повного auction search."""
    from app.services.auctions.monitor import run_auction_bidding_pass

    async with AsyncSessionLocal() as db:
        try:
            sent = await run_auction_bidding_pass(db)
            await db.commit()
            if sent:
                logger.info("Auction bidding alerts sent=%s", sent)
        except Exception:
            await db.rollback()
            logger.exception("Auction bidding pass failed")


async def _lock_heartbeat(owner: str, stop: asyncio.Event) -> None:
    """Поки цикл іде — продовжуємо TTL lock і worker beat."""
    while not stop.is_set():
        try:
            ok = await refresh_cycle_lock(owner, ttl=CYCLE_LOCK_TTL)
            if not ok:
                logger.warning("Cycle lock refresh lost ownership=%s", owner)
            await beat("worker")
        except Exception:
            logger.exception("Cycle lock heartbeat failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=45)
        except asyncio.TimeoutError:
            continue


async def run_once() -> tuple[bool, int]:
    """(ran, deferred_groups). ran=False → lock зайнятий (швидший retry)."""
    owner = f"worker-{uuid.uuid4().hex[:8]}"
    if not await acquire_cycle_lock(owner):
        logger.info("Cycle lock held — skipping scheduler cycle")
        return False, 0

    stop = asyncio.Event()
    hb_task = asyncio.create_task(_lock_heartbeat(owner, stop))
    deferred = 0
    try:
        await mark_stale_runs()
        await drain_jobs()

        async def _cycle() -> int:
            async with AsyncSessionLocal() as db:
                run = await run_parser_cycle(db, triggered_by="scheduler")
                await db.commit()
                deferred_n = int(getattr(run, "_monitor_deferred", 0) or 0)
                logger.info(
                    "Cycle %s: found=%s new=%s telegram=%s deferred=%s",
                    run.status.value,
                    run.listings_found,
                    run.listings_new,
                    run.notifications_sent,
                    deferred_n,
                )
                return deferred_n

        deferred = await asyncio.wait_for(
            _cycle(),
            timeout=CYCLE_HARD_TIMEOUT_SECONDS,
        )
        return True, deferred
    except asyncio.TimeoutError:
        logger.error(
            "Parser cycle hard-timeout after %ss — releasing lock",
            CYCLE_HARD_TIMEOUT_SECONDS,
        )
        try:
            await mark_stale_runs()
        except Exception:
            logger.exception("Failed to mark stale runs after hard-timeout")
        return True, 0
    finally:
        stop.set()
        hb_task.cancel()
        try:
            await hb_task
        except asyncio.CancelledError:
            pass
        await release_cycle_lock(owner)


async def main() -> None:
    logger.info("Carbit parser worker started")

    async def heartbeat_loop() -> None:
        while True:
            try:
                await beat("worker")
            except Exception:
                logger.exception("Worker heartbeat failed")
            await asyncio.sleep(30)

    async def auction_bidding_loop() -> None:
        # Торги короткі — перевіряємо частіше за повний цикл моніторингу.
        while True:
            try:
                await run_auction_bidding_once()
            except Exception:
                logger.exception("Auction bidding loop tick failed")
            await asyncio.sleep(120)

    from app.services.monitoring.runner import monitoring_loop

    asyncio.create_task(heartbeat_loop())
    asyncio.create_task(monitoring_loop())
    asyncio.create_task(auction_bidding_loop())

    while True:
        await beat("worker")
        settings = await get_parser_settings()
        interval = int(settings.get("interval_seconds", 300))
        cycle_started = asyncio.get_running_loop().time()
        try:
            await run_billing_once()
        except Exception:
            logger.exception("Billing tick failed")
        ran = False
        deferred = 0
        try:
            ran, deferred = await run_once()
        except Exception:
            logger.exception("Parser cycle failed")
            ran = True  # цикл стартував/впав — не крутимо lock-retry щосекунди
        await beat("worker")
        # Не додаємо повний interval після довгого циклу — інакше Zeekr чекає 30+ хв.
        from app.services.parser.runner import next_cycle_sleep_seconds

        elapsed = asyncio.get_running_loop().time() - cycle_started
        if ran:
            sleep_for = next_cycle_sleep_seconds(interval, elapsed)
            # Є відкладені групи — одразу наступний staleness-тік.
            if deferred > 0:
                sleep_for = min(sleep_for, 15)
        else:
            # Lock зайнятий — перевіряємо знову скоро, не чекаємо повні 5 хв.
            sleep_for = min(60, next_cycle_sleep_seconds(interval, elapsed))
        logger.info(
            "Cycle elapsed %.0fs — sleeping %ss (interval %ss, ran=%s, deferred=%s)",
            elapsed,
            sleep_for,
            interval,
            ran,
            deferred,
        )
        await asyncio.sleep(sleep_for)


if __name__ == "__main__":
    asyncio.run(main())
