#!/usr/bin/env python3
"""Форс live-парс одного моніторингу + Telegram догонка.

Docker:
  docker compose exec -T backend python backend/scripts/force_monitor_notify.py \\
    --search-id 65831d40-cbfd-4bd7-8332-44c4607d7af0 --hours 48

  # Надіслати до N найсвіжіших навіть поза звичайним вікном (разова перевірка):
  docker compose exec -T backend python backend/scripts/force_monitor_notify.py \\
    --search-id 65831d40-cbfd-4bd7-8332-44c4607d7af0 --hours 72 --force-send 3
"""
from __future__ import annotations

import argparse
import asyncio
import logging

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.core.sqlite_retry import commit_session
from app.models.models import Notification, NotificationType, SearchListing, SearchQuery, User
from app.services.listings.upsert import upsert_listing
from app.services.notifications.service import (
    create_listing_notification,
    deliver_pending_monitor_telegram,
)
from app.services.parser.filter_groups import group_searches, listing_matches_search_query
from app.services.parser.linking import link_listing_to_search
from app.services.parser.runner import _process_group
from app.services.parser.settings import get_parser_settings
from app.schemas.schemas import SearchFilters
from app.services.auto_ria.discover import discover_auto_ria
from app.services.search.multi_source import (
    _filter_listings_by_published_age,
    search_listings_outcome,
)
from datetime import timedelta

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("force_monitor_notify")


async def _force_send_newest(
    db,
    search: SearchQuery,
    user: User,
    *,
    hours: int,
    limit: int,
    sources: list[str] | None,
) -> int:
    raw = search.filters if isinstance(search.filters, dict) else {}
    filters = SearchFilters.model_validate(raw).model_copy(
        update={
            "published_within_hours": max(1, hours),
            "sources": sources or (raw.get("sources") if isinstance(raw.get("sources"), list) else None),
        }
    )
    use_sources = list(filters.sources or [])
    if use_sources == ["auto_ria"] or set(use_sources) <= {"auto_ria"}:
        disc = await discover_auto_ria(filters, html_pages=1, allow_api_fallback=False)
        cards = list(disc.cards.values())
        items = _filter_listings_by_published_age(cards, timedelta(hours=max(1, hours)))
        print(f"discover cards={len(cards)} kept={len(items)} sources={use_sources}")
    else:
        outcome = await search_listings_outcome(
            filters,
            page=1,
            per_page=max(limit * 3, 20),
            sort_by="published_desc",
        )
        items = list(outcome.result.items or [])
        src_err = ", ".join(
            f"{s.source}:{s.error}" for s in (outcome.sources or []) if s.error
        )
        print(
            f"live items={len(items)} total={outcome.result.total} "
            f"src_err={src_err!r} sources={filters.sources}"
        )
    sent = 0
    for item in items:
        if sent >= limit:
            break
        if not listing_matches_search_query(item, search):
            continue
        listing = await upsert_listing(db, item)
        already = await db.scalar(
            select(Notification.id).where(
                Notification.user_id == user.id,
                Notification.listing_id == listing.id,
                Notification.type == NotificationType.listing_match,
                Notification.sent_telegram.is_(True),
            ).limit(1)
        )
        if already:
            print(f"  skip already sent {listing.id}")
            continue

        linked, _ = await link_listing_to_search(
            db,
            search=search,
            listing_id=listing.id,
            notify=False,
            user=user,
            max_notification_hours=None,
            mark_as_new=True,
        )
        sl = await db.scalar(
            select(SearchListing).where(
                SearchListing.search_id == search.id,
                SearchListing.listing_id == listing.id,
            )
        )
        note = await create_listing_notification(
            db,
            user,
            listing,
            search=search,
            skip_freshness_check=True,
            max_published_hours=float(hours),
        )
        if note.sent_telegram:
            sent += 1
            if sl:
                sl.notified_at = note.created_at
                sl.is_new = False
            print(f"  SENT {listing.id} {listing.title} {listing.published_at}")
        else:
            print(f"  FAIL {listing.id} attempts={(note.payload or {}).get('telegram_attempts')}")
        if not linked:
            # уже був у search_listings — все одно пробували TG
            pass
    return sent


async def run(*, search_id: str, hours: int, force_send: int, sources_only: list[str] | None) -> None:
    settings = await get_parser_settings()
    async with AsyncSessionLocal() as db:
        search = await db.get(SearchQuery, search_id)
        if not search:
            raise SystemExit(f"search not found: {search_id}")
        user = await db.get(User, search.user_id)
        if not user:
            raise SystemExit("user not found")
        print(
            f"search={search.name!r} user=@{user.telegram_username} "
            f"tg={user.telegram_connected}/{user.telegram_id}"
        )
        if not (user.telegram_connected and user.telegram_id):
            raise SystemExit("user telegram not connected")

        if force_send > 0:
            sent = await _force_send_newest(
                db,
                search,
                user,
                hours=hours,
                limit=force_send,
                sources=sources_only,
            )
            await commit_session(db)
            print(f"force_send done sent={sent}")
            return

        groups = group_searches([(search.id, search.filters)], similar=False)
        log: list[str] = []
        # Тимчасово розширюємо вікно discover через settings-aware process:
        # _process_group бере max(..., 24). Для ширшого — force_send.
        found, new, notif = await _process_group(
            db,
            groups[0],
            max_listings=int(settings["max_listings_per_group"]),
            notify=True,
            log=log,
            sources_only=sources_only,
        )
        pending = await deliver_pending_monitor_telegram(
            db, search_ids=[search.id], limit=50, persist_each=True
        )
        await commit_session(db)
        print(f"found={found} new={new} notif={notif} pending={pending}")
        for line in log[-30:]:
            print(line)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--search-id", required=True)
    p.add_argument("--hours", type=int, default=48, help="вікно для --force-send")
    p.add_argument(
        "--force-send",
        type=int,
        default=0,
        help="надіслати до N найсвіжіших live (skip freshness / навіть якщо вже в кабінеті без TG)",
    )
    p.add_argument(
        "--sources",
        default="auto_ria",
        help="comma sources або 'all'",
    )
    args = p.parse_args()
    sources = None if args.sources.strip().lower() == "all" else [
        s.strip() for s in args.sources.split(",") if s.strip()
    ]
    asyncio.run(
        run(
            search_id=args.search_id,
            hours=args.hours,
            force_send=args.force_send,
            sources_only=sources,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
