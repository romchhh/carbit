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
    phase = auction_phase(listing_auction_datetime(listing), now=now)
    return phase == wanted
