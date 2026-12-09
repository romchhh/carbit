"""Telegram-привітання при підключенні / активації моніторингу."""

from __future__ import annotations

import logging
from html import escape

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.models import Notification, NotificationType, SearchQuery, User
from app.schemas.schemas import SearchFilters
from app.services.auctions.monitor import is_auction_monitor
from app.services.parser.filter_groups import parse_search_filters
from app.services.telegram.client import SOURCE_LABELS, telegram_button_url, telegram_client

logger = logging.getLogger(__name__)

SOURCE_UI: dict[str, str] = {
    **SOURCE_LABELS,
    "auto_ria_beta": "AUTO.RIA",
    "lubeavto": "Любе Авто",
    "car_market": "Car Market",
    "reono": "REONO",
    "udrive": "uDrive",
}

TIMING_UA = {
    "upcoming": "торги ще будуть",
    "live": "торги зараз",
    "ended": "торги вже були",
}


def _money(n: int | float | None, *, currency: str | None, usa: bool) -> str:
    if n is None:
        return "…"
    try:
        value = int(n)
    except (TypeError, ValueError):
        return "…"
    cur = (currency or "").upper()
    if usa or cur == "USD":
        suffix = "$"
    elif cur == "EUR":
        suffix = "€"
    else:
        suffix = "грн"
    return f"{value:,}".replace(",", " ") + f" {suffix}"


def format_monitor_filters_lines(filters: SearchFilters) -> list[str]:
    """Короткі рядки фільтрів для Telegram (без HTML)."""
    lines: list[str] = []
    usa = is_auction_monitor(filters)

    brands = [b for b in (filters.brands or []) if b]
    if filters.brand and filters.brand not in brands:
        brands = [filters.brand, *brands]
    models = [m for m in (filters.models or []) if m]
    if filters.model and filters.model not in models:
        models = [filters.model, *models]
    car_parts: list[str] = []
    if brands:
        car_parts.append(" / ".join(brands[:3]))
    if models:
        car_parts.append(" / ".join(models[:3]))
    if car_parts:
        lines.append(" ".join(car_parts))

    if usa:
        auctions = [str(a).upper() for a in (filters.auctions or ["copart", "iaai"]) if a]
        if auctions:
            lines.append("Аукціони: " + "+".join(auctions))
        if filters.year_from or filters.year_to:
            lines.append(f"Рік {filters.year_from or '…'}–{filters.year_to or '…'}")
        timing = TIMING_UA.get(str(filters.auction_timing or "").lower())
        if timing:
            lines.append(timing)
        if filters.max_odometer_miles:
            miles = f"{int(filters.max_odometer_miles):,}".replace(",", " ")
            lines.append(f"Пробіг ≤ {miles} mi")
        acv_from = filters.acv_from if filters.acv_from is not None else filters.price_from
        acv_to = filters.acv_to if filters.acv_to is not None else filters.price_to
        if acv_from is not None or acv_to is not None:
            lines.append(
                "ACV "
                f"{_money(acv_from, currency='USD', usa=True)} – "
                f"{_money(acv_to, currency='USD', usa=True)}"
            )
        if filters.bid_from is not None or filters.bid_to is not None:
            lines.append(
                "Ставка "
                f"{_money(filters.bid_from, currency='USD', usa=True)} – "
                f"{_money(filters.bid_to, currency='USD', usa=True)}"
            )
        if filters.damages:
            lines.append("Пошкодження: " + ", ".join(str(d) for d in filters.damages[:4]))
        if filters.exclude_damages:
            lines.append(
                "Без: " + ", ".join(str(d) for d in filters.exclude_damages[:4])
            )
        if filters.notify_bidding_start is not False:
            lines.append("Сповіщення, коли почнуться торги")
        if filters.keyword:
            lines.append(f"Ключове: {filters.keyword}")
    else:
        category = {
            "used": "Вживані",
            "new": "Нові",
            "import": "Під пригон",
        }.get(str(filters.category or "").lower())
        if category:
            lines.append(category)

        if filters.year_from or filters.year_to:
            lines.append(f"Рік {filters.year_from or '…'}–{filters.year_to or '…'}")

        if filters.price_from is not None or filters.price_to is not None:
            lines.append(
                "Ціна "
                f"{_money(filters.price_from, currency=filters.currency, usa=False)} – "
                f"{_money(filters.price_to, currency=filters.currency, usa=False)}"
            )

        regions = [r for r in (filters.regions or []) if r]
        if filters.region and filters.region not in regions:
            regions = [filters.region, *regions]
        if regions:
            lines.append("Регіон: " + ", ".join(regions[:4]))

        mileage_bits: list[str] = []
        if filters.mileage_from is not None:
            mileage_bits.append(
                f"від {int(filters.mileage_from):,} км".replace(",", " ")
            )
        if filters.mileage_to is not None:
            mileage_bits.append(
                f"до {int(filters.mileage_to):,} км".replace(",", " ")
            )
        if mileage_bits:
            lines.append("Пробіг " + " ".join(mileage_bits))

        if filters.fuel:
            lines.append("Паливо: " + ", ".join(filters.fuel[:4]))
        if filters.transmission:
            lines.append("КПП: " + ", ".join(filters.transmission[:4]))

        sources = [SOURCE_UI.get(str(s), str(s)) for s in (filters.sources or []) if s]
        if sources:
            lines.append("Джерела: " + ", ".join(sources[:6]))

    return [x for x in lines if x]


def build_monitor_connected_message(search: SearchQuery, filters: SearchFilters) -> str:
    usa = is_auction_monitor(filters)
    name = escape((search.name or "Моніторинг").strip() or "Моніторинг")
    lines = format_monitor_filters_lines(filters)
    bullets = "\n".join(f"• {escape(line)}" for line in lines) or "• Без додаткових фільтрів"

    if usa:
        promise = (
            "Тепер надсилатиму <b>нові лоти</b> з Copart/IAAI за цими фільтрами."
        )
        if filters.notify_bidding_start is not False:
            promise += "\nТакож сповіщу, <b>коли почнуться торги</b>."
    else:
        promise = "Тепер надсилатиму <b>нові авто</b> за цими фільтрами в Telegram."

    return (
        f"✅ <b>Моніторинг підключено</b>\n\n"
        f"<b>{name}</b>\n\n"
        f"{bullets}\n\n"
        f"{promise}"
    )


async def notify_monitor_connected(
    db: AsyncSession,
    user: User,
    search: SearchQuery,
) -> bool:
    """Пише в Telegram (якщо підключено) і створює in-app notification."""
    filters = parse_search_filters(search.filters)
    search_name = (search.name or "Моніторинг").strip() or "Моніторинг"
    body_lines = format_monitor_filters_lines(filters)
    body = f"«{search_name}». " + (
        " · ".join(body_lines[:4]) if body_lines else "Без додаткових фільтрів"
    )

    monitor_url = f"{settings.FRONTEND_URL.rstrip('/')}/app/monitors/{search.id}"
    button_url = telegram_button_url(monitor_url)
    reply_markup = None
    if button_url:
        reply_markup = {
            "inline_keyboard": [
                [{"text": "🔎 Відкрити моніторинг", "url": button_url}],
            ]
        }

    notification = Notification(
        user_id=user.id,
        type=NotificationType.system,
        title="Моніторинг підключено",
        body=body[:500],
        listing_id=None,
        search_id=search.id,
        payload={
            "kind": "monitor_connected",
            "search_id": search.id,
            "search_name": search_name,
        },
    )
    db.add(notification)

    sent = False
    if user.telegram_connected and user.telegram_id:
        tg_text = build_monitor_connected_message(search, filters)
        try:
            result = await telegram_client.send_message(
                user.telegram_id,
                tg_text,
                reply_markup=reply_markup,
            )
            if result:
                notification.sent_telegram = True
                sent = True
        except Exception:
            logger.exception(
                "Failed Telegram monitor-connected notify user=%s search=%s",
                user.id,
                search.id,
            )

    await db.flush()
    return sent
