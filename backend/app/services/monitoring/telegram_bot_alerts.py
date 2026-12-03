"""Алерт: Bot API тоне в помилках — черга моніторингу знову отруюється."""

from __future__ import annotations

import html
import logging

from app.core.redis import get_redis
from app.core.timezone import now_kyiv
from app.services.admin.api_usage import _day_key, _hour_key, _read_hash_totals
from app.services.monitoring.alerts import notify_monitor_admins

logger = logging.getLogger(__name__)

# За останню годину: мінімум запитів і частка помилок.
_HOUR_MIN_TOTAL = 40
_HOUR_ERR_RATIO = 0.40
# За сьогодні (після накопичення): грубіший поріг.
_DAY_MIN_TOTAL = 200
_DAY_ERR_RATIO = 0.50
_ALERT_COOLDOWN_SECONDS = 3600


async def _mark_once(key: str) -> bool:
    try:
        redis = await get_redis()
        return bool(await redis.setnx_ex(f"monitor:alert_cd:{key}", _ALERT_COOLDOWN_SECONDS, "1"))
    except Exception:
        logger.debug("telegram bot alert mark failed", exc_info=True)
        return True


def _ratio(err: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return float(err) / float(total)


async def check_telegram_bot_error_alerts() -> dict | None:
    """Перевіряє api_usage telegram_bot; шле адмінам при високому err rate."""
    now = now_kyiv()
    hour = await _read_hash_totals(_hour_key("telegram_bot", now))
    day = await _read_hash_totals(_day_key("telegram_bot", now))

    hour_total = int(hour.get("total") or 0)
    hour_err = int(hour.get("err") or 0)
    day_total = int(day.get("total") or 0)
    day_err = int(day.get("err") or 0)
    hour_ratio = _ratio(hour_err, hour_total)
    day_ratio = _ratio(day_err, day_total)

    triggered: str | None = None
    detail = ""
    if hour_total >= _HOUR_MIN_TOTAL and hour_ratio >= _HOUR_ERR_RATIO:
        triggered = "hour"
        detail = (
            f"за годину err={hour_err}/{hour_total} ({hour_ratio:.0%})"
        )
    elif day_total >= _DAY_MIN_TOTAL and day_ratio >= _DAY_ERR_RATIO:
        triggered = "day"
        detail = (
            f"за день err={day_err}/{day_total} ({day_ratio:.0%})"
        )

    stats = {
        "hour_total": hour_total,
        "hour_err": hour_err,
        "hour_ratio": hour_ratio,
        "day_total": day_total,
        "day_err": day_err,
        "day_ratio": day_ratio,
        "triggered": triggered,
    }
    if not triggered:
        return stats

    if not await _mark_once(f"telegram_bot_err:{triggered}"):
        return stats

    await notify_monitor_admins(
        "🟡 <b>Telegram Bot API: високий err rate</b>\n"
        f"{html.escape(detail)}\n"
        "Ймовірно отруєна черга моніторингу (block/chat not found).\n"
        "Перевір hygiene / repair_telegram_queue."
    )
    logger.warning("Telegram bot error alert: %s", stats)
    return stats
