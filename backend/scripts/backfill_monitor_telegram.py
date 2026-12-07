#!/usr/bin/env python3
"""Догонка Telegram для авто вже в моніторингу без sent_telegram.

За останні N днів створює/відправляє listing_match з skip_freshness,
знімає telegram_abandoned, щоб кабінет = Telegram.

Docker:
  docker compose exec -T backend python backend/scripts/backfill_monitor_telegram.py --days 3 --dry-run
  docker compose exec -T backend python backend/scripts/backfill_monitor_telegram.py --days 3 --apply
  docker compose exec -T backend python backend/scripts/backfill_monitor_telegram.py --days 3 --apply --user ideaspatcher
"""
from __future__ import annotations

import argparse
import asyncio
import logging
from datetime import timedelta

from sqlalchemy import and_, desc, exists, or_, select, text

from app.core.database import AsyncSessionLocal
from app.core.sqlite_retry import commit_session
from app.core.timezone import now_kyiv
from app.models.models import (
    Listing,
    Notification,
    NotificationType,
    SearchListing,
    SearchQuery,
    User,
)
from app.services.notifications.service import (
    create_listing_notification,
    monitor_telegram_delivery_done,
)
from app.services.parser.filter_groups import listing_matches_search_query

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("backfill_monitor_telegram")


async def _resolve_user_ids(db, user_query: str | None) -> list[str] | None:
    if not user_query:
        return None
    q = user_query.strip().lstrip("@")
    rows = (
        await db.execute(
            select(User.id).where(
                or_(
                    User.telegram_username.ilike(f"%{q}%"),
                    User.email.ilike(f"%{q}%"),
                    User.id == q,
                )
            )
        )
    ).scalars().all()
    if not rows:
        raise SystemExit(f"user not found: {user_query}")
    return [str(x) for x in rows]


async def _clear_abandoned(db, notification: Notification) -> None:
    payload = dict(notification.payload or {})
    changed = False
    for key in (
        "telegram_abandoned",
        "telegram_abandon_reason",
        "telegram_give_up",
        "telegram_attempts",
    ):
        if key in payload:
            payload.pop(key, None)
            changed = True
    if changed:
        notification.payload = payload
        await db.flush()


async def _collect_candidates(db, *, since, user_ids, limit: int, include_bumps: bool):
    """Невідправлені; опційно — лише свіжі AUTO.RIA бампи без TG після бампу."""
    sent_exists = (
        select(Notification.id)
        .where(
            Notification.user_id == User.id,
            Notification.search_id == SearchListing.search_id,
            Notification.listing_id == SearchListing.listing_id,
            Notification.type == NotificationType.listing_match,
            Notification.sent_telegram.is_(True),
        )
        .limit(1)
    )
    never_sent = (
        select(SearchListing, SearchQuery, User, Listing)
        .join(SearchQuery, SearchQuery.id == SearchListing.search_id)
        .join(User, User.id == SearchQuery.user_id)
        .join(Listing, Listing.id == SearchListing.listing_id)
        .where(
            or_(
                SearchListing.first_seen_at >= since,
                Listing.published_at >= since,
                Listing.found_at >= since,
            ),
            SearchQuery.is_active.is_(True),
            User.telegram_connected.is_(True),
            User.telegram_id.isnot(None),
            ~exists(sent_exists),
        )
        .order_by(desc(Listing.published_at).nulls_last())
        .limit(max(1, limit))
    )
    if user_ids:
        never_sent = never_sent.where(User.id.in_(user_ids))

    rows = list((await db.execute(never_sent)).all())
    if not include_bumps:
        return rows

    seen = {(str(sl.search_id), str(sl.listing_id)) for sl, _, _, _ in rows}

    # Лише first_seen у вікні + published_at після last TG (без масових фейкових бампів).
    bump_sql = text(
        """
        SELECT sl.search_id, sl.listing_id
        FROM search_listings sl
        JOIN search_queries sq ON sq.id = sl.search_id
        JOIN users u ON u.id = sq.user_id
        JOIN listings l ON l.id = sl.listing_id
        WHERE sq.is_active = true
          AND u.telegram_connected = true
          AND u.telegram_id IS NOT NULL
          AND l.source = 'auto_ria'
          AND sl.first_seen_at >= :since
          AND l.published_at >= :since
          AND EXISTS (
            SELECT 1 FROM notifications n
            WHERE n.user_id = u.id AND n.search_id = sq.id AND n.listing_id = l.id
              AND n.type = 'listing_match' AND n.sent_telegram = true
          )
          AND NOT EXISTS (
            SELECT 1 FROM notifications n
            WHERE n.user_id = u.id AND n.search_id = sq.id AND n.listing_id = l.id
              AND n.type = 'listing_match' AND n.sent_telegram = true
              AND n.created_at >= l.published_at
          )
        ORDER BY l.published_at DESC
        LIMIT :lim
        """
    )
    params = {"since": since, "lim": max(1, limit)}
    bump_ids = list((await db.execute(bump_sql, params)).all())
    for search_id, listing_id in bump_ids:
        key = (str(search_id), str(listing_id))
        if key in seen:
            continue
        row = await db.execute(
            select(SearchListing, SearchQuery, User, Listing)
            .join(SearchQuery, SearchQuery.id == SearchListing.search_id)
            .join(User, User.id == SearchQuery.user_id)
            .join(Listing, Listing.id == SearchListing.listing_id)
            .where(
                SearchListing.search_id == search_id,
                SearchListing.listing_id == listing_id,
            )
            .limit(1)
        )
        item = row.first()
        if not item:
            continue
        if user_ids and str(item[2].id) not in user_ids:
            continue
        rows.append(item)
        seen.add(key)
        if len(rows) >= limit:
            break
    return rows


async def run(
    *,
    days: int,
    apply: bool,
    user_query: str | None,
    limit: int,
    sleep_ms: int,
    include_bumps: bool,
) -> None:
    since = now_kyiv() - timedelta(days=max(1, days))
    async with AsyncSessionLocal() as db:
        user_ids = await _resolve_user_ids(db, user_query)
        rows = await _collect_candidates(
            db,
            since=since,
            user_ids=user_ids,
            limit=limit,
            include_bumps=include_bumps,
        )
        print(
            f"candidates={len(rows)} since={since.isoformat()} "
            f"apply={apply} user={user_query or 'ALL'}"
        )
        if not apply:
            by_user: dict[str, int] = {}
            by_brand: dict[str, int] = {}
            for sl, search, user, listing in rows:
                key = f"@{user.telegram_username or user.email}"
                by_user[key] = by_user.get(key, 0) + 1
                brand = (listing.brand or "?").lower()
                by_brand[brand] = by_brand.get(brand, 0) + 1
            for k, v in sorted(by_user.items(), key=lambda x: -x[1])[:20]:
                print(f"  user {k}: {v}")
            for k, v in sorted(by_brand.items(), key=lambda x: -x[1])[:20]:
                print(f"  brand {k}: {v}")
            return

        sent = 0
        skipped = 0
        failed = 0
        for sl, search, user, listing in rows:
            if not listing_matches_search_query(listing, search):
                skipped += 1
                print(f"  SKIP mismatch {listing.id} search={search.name!r}")
                continue

            latest = await db.scalar(
                select(Notification)
                .where(
                    Notification.user_id == user.id,
                    Notification.search_id == search.id,
                    Notification.listing_id == listing.id,
                    Notification.type == NotificationType.listing_match,
                )
                .order_by(desc(Notification.created_at))
                .limit(1)
            )
            if latest and latest.sent_telegram:
                skipped += 1
                continue
            if latest and monitor_telegram_delivery_done(latest):
                await _clear_abandoned(db, latest)

            try:
                note = await create_listing_notification(
                    db,
                    user,
                    listing,
                    search=search,
                    skip_freshness_check=True,
                    max_published_hours=24.0,
                )
            except Exception as exc:
                failed += 1
                print(f"  FAIL {listing.id} {listing.brand} {listing.model}: {exc}")
                continue

            if note.sent_telegram:
                sent += 1
                sl.notified_at = now_kyiv()
                sl.is_new = False
                print(
                    f"  SENT {listing.brand} {listing.model} {listing.id} "
                    f"@{user.telegram_username} search={search.name!r}"
                )
            else:
                failed += 1
                attempts = (note.payload or {}).get("telegram_attempts")
                print(
                    f"  UNSENT {listing.id} attempts={attempts} "
                    f"abandoned={(note.payload or {}).get('telegram_abandoned')}"
                )
            await commit_session(db)
            if sleep_ms > 0:
                await asyncio.sleep(sleep_ms / 1000.0)

        print(f"done sent={sent} skipped={skipped} failed={failed}")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--days", type=int, default=3)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--user", default=None, help="telegram_username / email / id")
    p.add_argument("--limit", type=int, default=2000)
    p.add_argument("--sleep-ms", type=int, default=80, help="пауза між відправками")
    p.add_argument(
        "--include-bumps",
        action="store_true",
        help="також AUTO.RIA бампи (first_seen у вікні) без TG після published_at",
    )
    args = p.parse_args()
    apply = bool(args.apply) and not args.dry_run
    asyncio.run(
        run(
            days=args.days,
            apply=apply,
            user_query=args.user,
            limit=args.limit,
            sleep_ms=args.sleep_ms,
            include_bumps=bool(args.include_bumps),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
