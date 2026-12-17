from __future__ import annotations

from datetime import datetime

from app.core.timezone import as_kyiv, now_kyiv
from app.services.auto_ria.constants import (
    AUTO_RIA_TOP_12H,
    AUTO_RIA_TOP_24H,
    AUTO_RIA_TOP_3H,
    AUTO_RIA_TOP_6H,
    AUTO_RIA_TOP_HOUR,
    AUTO_RIA_TOP_TODAY,
)

# Допускаємо невелику різницю годинників джерела
_MAX_FUTURE_SKEW_SECONDS = 300
DEFAULT_NOTIFICATION_MAX_HOURS = 6.0
# Єдине вікно для discover→link→TG і «нові» в кабінеті (за замовч. 6 год).
MONITOR_TELEGRAM_WINDOW_HOURS = DEFAULT_NOTIFICATION_MAX_HOURS
# Бамп/refreshed_at не робить «новим» лот, опублікований місяці тому (Audi Q8 з серпня тощо).
MONITOR_MAX_PUBLISHED_AGE_DAYS = 7


def monitor_telegram_window_hours(configured: object | None = None) -> float:
    """Скільки годин від create-date для моніторингу (кабінет = бот)."""
    return coerce_notification_max_hours(
        configured if configured is not None else MONITOR_TELEGRAM_WINDOW_HOURS
    )


def is_listing_fresh_for_monitor(
    published_at: datetime | None,
    *,
    max_hours: float,
    now: datetime | None = None,
) -> bool:
    """Свіжість для кабінету/TG: лише create-date (без found_at bypass)."""
    if not published_within_monitor_horizon(published_at, now=now):
        return False
    return is_listing_fresh_for_notification(
        published_at,
        max_hours=max_hours,
        now=now,
        allow_none=True,
        discovered_at=None,
    )


def coerce_notification_max_hours(value: object, default: float = DEFAULT_NOTIFICATION_MAX_HOURS) -> float:
    try:
        hours = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if hours <= 0:
        return default
    return min(hours, 24.0)


def auto_ria_top_for_max_hours(max_hours: float | int | None) -> int | None:
    """Підбирає параметр top для AUTO.RIA search за вікном свіжості."""
    if not max_hours:
        return None
    hours = float(max_hours)
    if hours <= 1:
        return AUTO_RIA_TOP_HOUR
    if hours <= 3:
        return AUTO_RIA_TOP_3H
    if hours <= 6:
        return AUTO_RIA_TOP_6H
    if hours <= 12:
        return AUTO_RIA_TOP_12H
    if hours <= 24:
        return AUTO_RIA_TOP_24H
    return AUTO_RIA_TOP_TODAY


def published_within_monitor_horizon(
    published_at: datetime | None,
    *,
    now: datetime | None = None,
    max_days: int = MONITOR_MAX_PUBLISHED_AGE_DAYS,
) -> bool:
    """True, якщо create-date ще «актуальний» для монітор-TG (не місяці тому)."""
    if published_at is None:
        return True
    try:
        pub = as_kyiv(published_at)
        age = (now or now_kyiv()) - pub
        return float(age.total_seconds()) <= float(max_days) * 86400
    except Exception:
        # Невалідна/мок дата — не блокуємо (інші гейти вирішать).
        return True


def is_listing_fresh_for_notification(
    published_at: datetime | None,
    *,
    max_hours: float,
    now: datetime | None = None,
    allow_none: bool = False,
    discovered_at: datetime | None = None,
) -> bool:
    """Чи достатньо свіже оголошення для Telegram-сповіщення.

    allow_none=True: якщо дата невідома — вважаємо свіжим (щойно знайдено).
    discovered_at: found_at у БД / момент виявлення моніторингом.

    Беремо НАЙСВІЖІШИЙ сигнал серед published_at і discovered_at: AUTO.RIA часто
    лишає стару дату створення, а бамп/знаходження — свіжі. Інакше авто потрапляє
    в кабінет моніторингу без Telegram.

    Абсолютний горизонт create-date — у published_within_monitor_horizon (linking /
    notify_monitor): тут published_at інколи = bump signal, не дата створення.
    """
    if max_hours <= 0:
        return False

    current = now or now_kyiv()
    candidates: list[datetime] = []
    for value in (published_at, discovered_at):
        if value is None:
            continue
        try:
            candidates.append(as_kyiv(value))
        except Exception:
            continue

    if not candidates:
        return allow_none

    # Найпізніша (найсвіжіша) мітка часу.
    reference = max(candidates)
    age_seconds = (current - reference).total_seconds()

    if age_seconds < -_MAX_FUTURE_SKEW_SECONDS:
        # Усі мітки далеко в майбутньому — підозріло.
        if all((current - c).total_seconds() < -_MAX_FUTURE_SKEW_SECONDS for c in candidates):
            return False
        # Є хоч одна адекватна мітка — оберемо найсвіжішу серед «не з майбутнього».
        sane = [c for c in candidates if (current - c).total_seconds() >= -_MAX_FUTURE_SKEW_SECONDS]
        if not sane:
            return False
        reference = max(sane)
        age_seconds = (current - reference).total_seconds()

    if age_seconds < 0:
        return True

    return age_seconds <= float(max_hours) * 3600
