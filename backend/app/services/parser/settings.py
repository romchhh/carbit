from __future__ import annotations

import json
import logging

from app.core.timezone import now_kyiv

from app.core.redis import get_redis

logger = logging.getLogger(__name__)

SETTINGS_KEY = "parser:settings"
CACHE_PREFIX = "parser:cache:"
DEFAULT_SETTINGS = {
    "enabled": True,
    # Моніторинг нових авто: 5 хв (коридор 5–10 хв).
    "interval_seconds": 300,
    "max_listings_per_group": 150,
    "cache_ttl_seconds": 600,
    "notify_telegram": True,
    "telegram_enabled": True,
    "telegram_history_limit": 500,
    "telegram_worker_poll_seconds": 3,
    "telegram_channel_sync_seconds": 45,
    "notification_max_published_hours": 6,
}

# Жорсткі межі — адмінка/KV не можуть знову поставити «1 годину» / «10 карток».
SETTINGS_BOUNDS = {
    "interval_seconds": (60, 86400),
    "max_listings_per_group": (50, 500),
    "cache_ttl_seconds": (300, 86400),
    "telegram_history_limit": (100, 3000),
    "telegram_worker_poll_seconds": (1, 120),
    "telegram_channel_sync_seconds": (15, 600),
    "notification_max_published_hours": (6, 24),
}


def _as_int(value: object, default: int) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def normalize_parser_settings(data: dict) -> tuple[dict, list[str]]:
    """Повертає (settings, список виправлених ключів)."""
    merged = dict(DEFAULT_SETTINGS)
    merged.update({k: v for k, v in (data or {}).items() if k in DEFAULT_SETTINGS})
    fixed: list[str] = []

    for key, (low, high) in SETTINGS_BOUNDS.items():
        raw = merged.get(key)
        value = _as_int(raw, int(DEFAULT_SETTINGS[key]))
        clamped = min(high, max(low, value))
        if clamped != value or raw != clamped:
            fixed.append(f"{key}:{raw!r}->{clamped}")
        merged[key] = clamped

    for key in ("enabled", "notify_telegram", "telegram_enabled"):
        merged[key] = bool(merged.get(key, DEFAULT_SETTINGS[key]))

    return merged, fixed


async def get_parser_settings() -> dict:
    redis = await get_redis()
    raw = await redis.get(SETTINGS_KEY)
    if not raw:
        return dict(DEFAULT_SETTINGS)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return dict(DEFAULT_SETTINGS)
    normalized, fixed = normalize_parser_settings(data if isinstance(data, dict) else {})
    if fixed:
        logger.warning("parser:settings clamped on read: %s", ", ".join(fixed))
        try:
            await redis.setex(
                SETTINGS_KEY,
                86400 * 365,
                json.dumps(normalized, ensure_ascii=False),
            )
        except Exception:
            logger.debug("Failed to persist clamped parser:settings", exc_info=True)
    return normalized


async def save_parser_settings(settings: dict) -> dict:
    redis = await get_redis()
    current = await get_parser_settings()
    current.update({k: v for k, v in settings.items() if k in DEFAULT_SETTINGS})
    normalized, fixed = normalize_parser_settings(current)
    if fixed:
        logger.warning("parser:settings clamped on save: %s", ", ".join(fixed))
    await redis.setex(SETTINGS_KEY, 86400 * 365, json.dumps(normalized, ensure_ascii=False))
    return normalized


async def get_filter_cache(filter_key: str) -> dict | None:
    redis = await get_redis()
    raw = await redis.get(f"{CACHE_PREFIX}{filter_key}")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


async def set_filter_cache(
    filter_key: str,
    listing_ids: list[str],
    *,
    ttl_seconds: int,
    total: int | None = None,
    pages: int | None = None,
) -> None:
    redis = await get_redis()
    payload: dict = {
        "listing_ids": listing_ids,
        "fetched_at": now_kyiv().isoformat(),
    }
    if total is not None:
        payload["total"] = total
    if pages is not None:
        payload["pages"] = pages
    await redis.setex(f"{CACHE_PREFIX}{filter_key}", ttl_seconds, json.dumps(payload, ensure_ascii=False))
