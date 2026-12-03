from __future__ import annotations

import asyncio
import logging

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.services.backup.scheduler import run_db_backup_if_due
from app.services.monitoring.alerts import run_daily_report_if_due, run_monitoring_tick
from app.services.monitoring.telegram_bot_alerts import check_telegram_bot_error_alerts
from app.services.notifications.queue_hygiene import run_telegram_queue_hygiene
from app.services.search.proxy_alerts import check_webshare_alerts

logger = logging.getLogger(__name__)


async def _run_telegram_queue_hygiene_tick() -> None:
    try:
        async with AsyncSessionLocal() as db:
            stats = await run_telegram_queue_hygiene(db)
            if stats:
                await db.commit()
    except Exception:
        logger.exception("Telegram queue hygiene tick failed")


async def monitoring_loop() -> None:
    await asyncio.sleep(20)
    while True:
        try:
            await run_monitoring_tick()
            await check_webshare_alerts()
            await check_telegram_bot_error_alerts()
            await _run_telegram_queue_hygiene_tick()
            await run_daily_report_if_due()
            await run_db_backup_if_due()
        except Exception:
            logger.exception("Monitoring loop tick failed")
        await asyncio.sleep(max(60, int(settings.MONITOR_CHECK_INTERVAL_SECONDS)))
