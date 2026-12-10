"""Фази торгів за auction_datetime: upcoming / live / ended."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Literal

AuctionTiming = Literal["upcoming", "live", "ended"]
AUCTION_TIMING_VALUES = frozenset({"upcoming", "live", "ended"})

# Вікно «торги зараз»: трохи до / після auction_datetime.
BIDDING_WINDOW_BEFORE = timedelta(minutes=20)
BIDDING_WINDOW_AFTER = timedelta(minutes=90)


def normalize_auction_timing(raw: Any) -> AuctionTiming | None:
    text = str(raw or "").strip().lower()
    if text in AUCTION_TIMING_VALUES:
        return text  # type: ignore[return-value]
    return None


def parse_auction_datetime(raw: Any) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def listing_auction_datetime(listing: Any) -> datetime | None:
    sd = getattr(listing, "source_data", None)
    if not isinstance(sd, dict):
        return None
    return parse_auction_datetime(sd.get("auction_datetime"))


def is_bidding_window(dt: datetime | None, *, now: datetime | None = None) -> bool:
    if dt is None:
        return False
    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    return (dt - BIDDING_WINDOW_BEFORE) <= now_dt <= (dt + BIDDING_WINDOW_AFTER)


def auction_phase(
    dt: datetime | None,
    *,
    now: datetime | None = None,
) -> AuctionTiming | None:
    """Повертає фазу торгів або None, якщо дати немає."""
    if dt is None:
        return None
    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    if is_bidding_window(dt, now=now_dt):
        return "live"
    if now_dt < dt - BIDDING_WINDOW_BEFORE:
        return "upcoming"
    return "ended"


def _utc(now: datetime | None = None) -> datetime:
    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        return now_dt.replace(tzinfo=timezone.utc)
    return now_dt.astimezone(timezone.utc)


def solr_auction_date_utc(dt: datetime) -> str:
    """ISO UTC без millis — Copart Solr приймає саме такий формат у range."""
    return _utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def copart_auction_date_solr_range(
    timing: AuctionTiming | None,
    *,
    now: datetime | None = None,
) -> str | None:
    """Solr-вираз auction_date_utc для префільтра Copart під фазу торгів."""
    wanted = normalize_auction_timing(timing)
    if wanted is None:
        return None
    now_dt = _utc(now)
    if wanted == "upcoming":
        # Від «зараз» вперед; live відсікає вже клієнтський listing_matches_timing.
        return f"auction_date_utc:[{solr_auction_date_utc(now_dt)} TO *]"
    if wanted == "live":
        # now ∈ [dt−BEFORE, dt+AFTER] ⇔ dt ∈ [now−AFTER, now+BEFORE]
        lo = solr_auction_date_utc(now_dt - BIDDING_WINDOW_AFTER)
        hi = solr_auction_date_utc(now_dt + BIDDING_WINDOW_BEFORE)
        return f"auction_date_utc:[{lo} TO {hi}]"
    if wanted == "ended":
        hi = solr_auction_date_utc(now_dt - BIDDING_WINDOW_BEFORE)
        return f"auction_date_utc:[* TO {hi}]"
    return None


def listing_matches_timing(
    listing: Any,
    timing: AuctionTiming | None,
    *,
    now: datetime | None = None,
) -> bool:
    """Без фільтра — усі; з фільтром — лише лоти з відомою датою у потрібній фазі."""
    wanted = normalize_auction_timing(timing)
    if wanted is None:
        return True
    dt = listing_auction_datetime(listing)
    phase = auction_phase(dt, now=now)
    if phase == wanted:
        return True

    # IAAI у пошуку часто віддає «сьогоднішні» слоти, частина вже після вікна live.
    # Для «ще будуть» лишаємо лоти з датою торгів сьогодні або пізніше (US Central).
    source = str(getattr(listing, "source", "") or "").strip().lower()
    if source == "iaai" and wanted == "upcoming":
        if dt is None:
            return True
        try:
            from zoneinfo import ZoneInfo

            tz = ZoneInfo("America/Chicago")
        except Exception:
            tz = timezone.utc
        now_dt = _utc(now)
        return dt.astimezone(tz).date() >= now_dt.astimezone(tz).date()
    return False
