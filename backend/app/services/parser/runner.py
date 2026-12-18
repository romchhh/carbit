from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime

from app.core.timezone import as_kyiv, format_kyiv, now_kyiv

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Listing, ParseRun, ParseRunStatus, SearchQuery, User
from app.schemas.schemas import ListingOut
from app.services.admin.monitor_api_usage import (
    record_monitor_cycle,
    reset_monitor_search_ids,
    set_monitor_search_ids,
)
from app.services.listings.serialize import listing_to_out
from app.services.listings.upsert import upsert_listing
from app.services.parser.filter_groups import FilterGroup, filters_group_key, group_searches, parse_search_filters
from app.services.telegram_channels.mapper import listing_out_matches_filters
from app.services.parser.linking import link_listing_to_search
from app.services.parser.settings import get_filter_cache, get_parser_settings, set_filter_cache
from app.services.notifications.freshness import monitor_telegram_window_hours
from app.services.monitoring.parser_status import is_benign_parser_error, is_transient_partial_source_error
from app.services.search.multi_source import (
    normalize_sources,
    search_listings_outcome,
    sources_for_filters,
)
from app.services.search.pool_cache import try_load_pool_listings
from app.services.telegram_channels.ingest import (
    mark_searches_checked,
    telegram_found_after_cutoff,
)
from app.services.telegram_channels.cycle import run_telegram_channels_cycle

logger = logging.getLogger(__name__)

UpsertedListing = tuple[ListingOut, Listing]

# Паралельні групи + ліміт роботи за один тік → сповіщення ближче до interval,
# а не «чекати повний прохід усіх моніторингів 20–30 хв».
_GROUP_CONCURRENCY = 3


def cycle_work_budget_seconds(interval_seconds: int | None) -> int:
    """Скільки секунд обробляти групи за один scheduler-тік."""
    try:
        raw = 300 if interval_seconds is None else int(interval_seconds)
    except (TypeError, ValueError):
        raw = 300
    interval = max(60, raw)
    return max(180, min(interval * 2, 600))


def next_cycle_sleep_seconds(
    interval_seconds: int | None,
    elapsed_seconds: float,
    *,
    min_sleep: int = 15,
) -> int:
    """Пауза до наступного тіка: interval мінус уже витрачений час циклу."""
    try:
        raw = 300 if interval_seconds is None else int(interval_seconds)
    except (TypeError, ValueError):
        raw = 300
    interval = max(60, raw)
    remaining = int(interval - max(0.0, float(elapsed_seconds)))
    return max(int(min_sleep), remaining)


def group_concurrency_for_db(database_url: str | None = None) -> int:
    """SQLite погано тримає паралельні commit — лишаємо 1; Postgres — пул."""
    from app.core.config import settings

    url = (database_url if database_url is not None else settings.DATABASE_URL) or ""
    if str(url).lower().startswith("sqlite"):
        return 1
    return _GROUP_CONCURRENCY


def sort_groups_by_staleness(
    groups: list[FilterGroup],
    checked_at_by_search: dict[str, datetime | None],
) -> list[FilterGroup]:
    """Спочатку групи, які найдовше не перевіряли (None = найвищий пріоритет)."""

    def _key(group: FilterGroup) -> float:
        stamps: list[float] = []
        for sid in group.search_ids:
            raw = checked_at_by_search.get(sid)
            if raw is None:
                return float("-inf")
            try:
                stamps.append(as_kyiv(raw).timestamp())
            except Exception:
                return float("-inf")
        return min(stamps) if stamps else float("-inf")

    return sorted(groups, key=_key)


async def _deliver_monitor_telegram_for_searches(
    db: AsyncSession,
    searches: list[SearchQuery],
    notifications: int,
    log: list[str],
) -> int:
    try:
        from app.services.notifications.service import deliver_pending_monitor_telegram

        pending = await deliver_pending_monitor_telegram(
            db,
            search_ids=[s.id for s in searches],
            limit=100,
        )
        if pending:
            log.append(f"  · Догонка Telegram: +{pending}")
        return notifications + pending
    except Exception:
        logger.exception("Pending monitor Telegram delivery failed")
        return notifications


def _monitor_cache_ttl(settings: dict) -> int:
    interval = int(settings.get("interval_seconds") or 300)
    configured = int(settings.get("cache_ttl_seconds") or 1800)
    # Не довше половини інтервалу циклу і не більше 5 хв — достатньо для dedupe.
    return min(configured, max(60, interval // 2), 300)


def _sources_for_group(
    group: FilterGroup,
    searches: list[SearchQuery],
    *,
    sources_only: list[str] | None,
) -> list[str]:
    """Джерела як у живому пошуку: category + sources_for_filters, не сирий список."""
    union: set[str] = set()
    for search in searches:
        union.update(sources_for_filters(parse_search_filters(search.filters)))
    if not union:
        union.update(sources_for_filters(group.filters))
    if sources_only:
        allowed = set(normalize_sources(sources_only))
        return sorted(union & allowed) or sorted(allowed)
    return sorted(union)


async def _link_listings_to_searches(
    db: AsyncSession,
    *,
    searches: list[SearchQuery],
    upserted: list[UpsertedListing],
    parse_sources: list[str],
    notify: bool,
    max_hours: float,
    log: list[str],
) -> tuple[int, int]:
    new_total = 0
    notifications = 0
    users_cache: dict[str, User | None] = {}

    for item, listing in upserted:
        for search in searches:
            search_filters = parse_search_filters(search.filters)
            search_sources = sources_for_filters(search_filters)
            if item.source not in search_sources:
                continue
            if not listing_out_matches_filters(item, search_filters):
                continue
            if search.user_id not in users_cache:
                users_cache[search.user_id] = await db.get(User, search.user_id)
            user = users_cache[search.user_id]

            do_notify = notify

            before_new = search.new_count or 0
            is_new, sent = await link_listing_to_search(
                db,
                search=search,
                listing_id=listing.id,
                notify=do_notify,
                user=user,
                max_notification_hours=max_hours,
                # Дата з live-картки (бамп), не застарілий create-date після hydrate/БД.
                live_published_at=getattr(item, "published_at", None),
                live_refreshed_at=getattr(item, "refreshed_at", None),
            )
            if (search.new_count or 0) > before_new:
                new_total += 1
            if sent and user:
                notifications += 1

    return new_total, notifications


async def _process_group(
    db: AsyncSession,
    group: FilterGroup,
    *,
    max_listings: int,
    notify: bool,
    log: list[str],
    sources_only: list[str] | None = None,
) -> tuple[int, int, int]:
    """Returns found, new, notifications."""
    log.append(f"Група {group.key[:8]}… — {len(group.search_ids)} пошук(ів)" + (" [схожі]" if group.similar else ""))

    settings = await get_parser_settings()
    notify_hours = monitor_telegram_window_hours(
        settings.get("notification_max_published_hours", 6)
    )
    max_hours_int = max(1, int(round(notify_hours)))
    # Telegram шле лише свіжі create-date. Сторінка моніторингу показує той самий live-пошук.
    discover_hours = max_hours_int
    monitor_ttl = _monitor_cache_ttl(settings)
    monitor_run = notify

    searches: list[SearchQuery] = []
    for search_id in group.search_ids:
        search = await db.get(SearchQuery, search_id)
        if search and search.is_active:
            searches.append(search)

    # Аукціони США — окремий пайплайн (Copart/IAAI), не UA multi-source.
    from app.services.auctions.monitor import is_auction_monitor, process_auction_monitor_group

    if searches and all(is_auction_monitor(s.filters) for s in searches):
        monitor_ids = [search.id for search in searches]
        monitor_ctx = set_monitor_search_ids(monitor_ids)
        try:
            found, new_total, notifications = await process_auction_monitor_group(
                db,
                searches,
                notify=notify,
                log=log,
            )
            if new_total or notifications:
                await db.commit()
            await record_monitor_cycle(
                monitor_ids,
                event="auction",
                listings_found=found,
                listings_new=new_total,
            )
            notifications = await _deliver_monitor_telegram_for_searches(
                db, searches, notifications, log
            )
            return found, new_total, notifications
        except Exception as exc:
            log.append(f"  ✗ Auction monitor: {exc}")
            logger.exception("Auction monitor group failed")
            await record_monitor_cycle(monitor_ids, event="error")
            return 0, 0, 0
        finally:
            reset_monitor_search_ids(monitor_ctx)

    monitor_ids = [search.id for search in searches]
    monitor_ctx = set_monitor_search_ids(monitor_ids)

    parse_sources = _sources_for_group(group, searches, sources_only=sources_only)
    upserted: list[UpsertedListing] = []
    tg_found_after = (
        telegram_found_after_cutoff(searches, max_hours=discover_hours)
        if "telegram" in parse_sources
        else None
    )

    try:
        parse_filters = group.filters.model_copy(
            update={
                "sources": parse_sources,
                "published_within_hours": discover_hours,
            },
        )
        fetch_key = filters_group_key(parse_filters)

        # Короткий dedupe: нещодавно вже тягнули цю групу (on-demand + scheduler).
        # Для моніторингу — не ховаємося в кеш довше ніж половина monitor_ttl,
        # щоб нові авто не пропускати між циклами.
        cache_reuse_max = monitor_ttl // 2
        if not sources_only and not monitor_run:
            cached = await get_filter_cache(fetch_key)
            if cached and cached.get("fetched_at"):
                try:
                    fetched_at = datetime.fromisoformat(str(cached["fetched_at"]))
                    age = (now_kyiv() - fetched_at).total_seconds()
                except (TypeError, ValueError):
                    age = cache_reuse_max + 1
                if age < cache_reuse_max:
                    log.append(f"  ⊘ Кеш {int(age)}s — пропуск API")
                    listing_ids = list(cached.get("listing_ids") or [])
                    upserted.clear()
                    for listing_id in listing_ids:
                        listing = await db.get(Listing, listing_id)
                        if not listing:
                            continue
                        upserted.append((listing_to_out(listing), listing))
                    new_total, notifications = await _link_listings_to_searches(
                        db,
                        searches=searches,
                        upserted=upserted,
                        parse_sources=parse_sources,
                        notify=notify,
                        max_hours=notify_hours,
                        log=log,
                    )
                    if new_total or notifications:
                        await db.commit()  # зразу в кабінеті + Telegram
                    log.append(f"  ✓ З кешу: {len(upserted)} оголошень, нових {new_total}")
                    mark_searches_checked(searches)
                    notifications = await _deliver_monitor_telegram_for_searches(
                        db, searches, notifications, log
                    )
                    await record_monitor_cycle(
                        monitor_ids,
                        event="cache_hit",
                        listings_found=len(upserted),
                        listings_new=new_total,
                    )
                    return len(upserted), new_total, notifications

        # Live-pool переважно AUTO.RIA — для інших джерел завжди live API.
        needs_live_api = bool(
            set(parse_sources)
            & {"olx", "telegram", "car_market", "lubeavto", "reono", "udrive", "imperiya"}
        )
        pooled = await try_load_pool_listings(
            parse_filters,
            "published_desc",
            max_items=max_listings,
        )
        if pooled and not sources_only and not needs_live_api and not monitor_run:
            log.append(f"  ↺ Live-pool ({len(pooled)} огол.) — без зовнішніх API")
            upserted.clear()
            for item in pooled:
                listing = await upsert_listing(db, item)
                upserted.append((item, listing))
            listing_ids = [row.id for _, row in upserted]
            new_total, notifications = await _link_listings_to_searches(
                db,
                searches=searches,
                upserted=upserted,
                parse_sources=parse_sources,
                notify=notify,
                max_hours=notify_hours,
                log=log,
            )
            if new_total or notifications:
                await db.commit()
            await set_filter_cache(fetch_key, listing_ids, ttl_seconds=settings["cache_ttl_seconds"])
            log.append(f"  ✓ З live-pool: {len(pooled)}, нових {new_total}")
            mark_searches_checked(searches)
            notifications = await _deliver_monitor_telegram_for_searches(
                db, searches, notifications, log
            )
            await record_monitor_cycle(
                monitor_ids,
                event="pool_hit",
                listings_found=len(pooled),
                listings_new=new_total,
            )
            return len(pooled), new_total, notifications

        if tg_found_after is not None:
            log.append(f"  · Telegram DB: found_at > {format_kyiv(tg_found_after)}")

        outcome = await search_listings_outcome(
            parse_filters,
            page=1,
            per_page=max_listings,
            sort_by="published_desc",
            use_cache=not monitor_run,
            cache_ttl_seconds=monitor_ttl,
            db=db,
            keyword_refresh=False,
            olx_enrich_details=False,
            telegram_found_after=tg_found_after,
        )
    except Exception as exc:
        log.append(f"  ✗ Помилка пошуку: {exc}")
        await record_monitor_cycle(monitor_ids, event="error")
        return 0, 0, 0
    finally:
        reset_monitor_search_ids(monitor_ctx)

    log.append(
        f"  · Джерела: {', '.join(parse_sources)} · пошук і Telegram ≤ {discover_hours} год"
    )

    for status in outcome.sources:
        if status.error and not is_benign_parser_error(status.error):
            if is_transient_partial_source_error(status.error):
                log.append(f"  · {status.source}: {status.error} (тимчасово)")
                from app.services.monitoring.parser_status import record_parser_status

                await record_parser_status(
                    status.source,
                    ok=True,
                    count=status.item_count,
                )
                continue
            log.append(f"  ⚠ {status.source}: {status.error}")
            from app.services.monitoring.parser_status import record_parser_status

            await record_parser_status(
                status.source,
                ok=False,
                error=status.error,
                count=status.item_count,
            )
        else:
            if status.error:
                log.append(f"  · {status.source}: {status.error} (порожня видача)")
            else:
                log.append(f"  ✓ {status.source}: {status.item_count} оголошень")
            from app.services.monitoring.parser_status import record_parser_status

            await record_parser_status(
                status.source,
                ok=True,
                count=status.item_count,
            )

    results = outcome.result
    merged_items = list(results.items)
    if monitor_run and len(merged_items) >= max_listings and (results.pages or 0) > 1:
        try:
            extra_outcome = await search_listings_outcome(
                parse_filters,
                page=2,
                per_page=max_listings,
                sort_by="published_desc",
                use_cache=False,
                cache_ttl_seconds=monitor_ttl,
                db=db,
                keyword_refresh=False,
                olx_enrich_details=False,
                telegram_found_after=tg_found_after,
            )
            seen = {item.id for item in merged_items}
            for item in extra_outcome.result.items:
                if item.id not in seen:
                    merged_items.append(item)
                    seen.add(item.id)
            if len(merged_items) > len(results.items):
                log.append(
                    f"  · Додаткова сторінка: +{len(merged_items) - len(results.items)} оголошень"
                )
        except Exception as exc:
            log.append(f"  · Додаткова сторінка: {exc}")

    found = len(merged_items)
    listing_ids: list[str] = []

    upserted.clear()
    for item in merged_items:
        listing = await upsert_listing(db, item)
        listing_ids.append(listing.id)
        upserted.append((item, listing))

    new_total, notifications = await _link_listings_to_searches(
        db,
        searches=searches,
        upserted=upserted,
        parse_sources=parse_sources,
        notify=notify,
        max_hours=notify_hours,
        log=log,
    )
    if new_total or notifications:
        await db.commit()  # миттєво видно в кабінеті + Telegram вже відправлено

    await set_filter_cache(
        fetch_key,
        listing_ids,
        ttl_seconds=settings["cache_ttl_seconds"],
    )
    olx_count = sum(1 for lid in listing_ids if lid.startswith("olx_"))
    auto_count = sum(1 for lid in listing_ids if lid.startswith("auto_ria_") or lid.startswith("new_auto_ria_"))
    tg_count = sum(1 for lid in listing_ids if lid.startswith("telegram_"))
    log.append(
        f"  ✓ Знайдено {found}, нових {new_total}, Telegram {notifications} "
        f"(AUTO.RIA {auto_count}, OLX {olx_count}, TG {tg_count})"
    )
    mark_searches_checked(searches)
    notifications = await _deliver_monitor_telegram_for_searches(
        db, searches, notifications, log
    )
    await record_monitor_cycle(
        monitor_ids,
        event="live_api",
        listings_found=found,
        listings_new=new_total,
    )
    return found, new_total, notifications


async def _process_groups_parallel(
    groups: list[FilterGroup],
    *,
    max_listings: int,
    notify: bool,
    sources_only: list[str] | None,
    budget_seconds: int,
    log: list[str],
    concurrency: int | None = None,
) -> dict[str, int]:
    """Обробляє групи з тайм-боксом; незабрані — на наступний тік (staleness)."""
    from app.core.database import AsyncSessionLocal
    from app.core.sqlite_retry import commit_session

    if not groups:
        return {"found": 0, "new": 0, "notifications": 0, "errors": 0, "deferred": 0, "done": 0}

    started = time.monotonic()
    workers_n = max(1, int(concurrency if concurrency is not None else group_concurrency_for_db()))
    workers_n = min(workers_n, len(groups))
    claim_idx = 0
    claim_lock = asyncio.Lock()
    totals = {"found": 0, "new": 0, "notifications": 0, "errors": 0, "deferred": 0, "done": 0}
    agg_lock = asyncio.Lock()
    log_chunks: list[str] = []

    async def _claim() -> FilterGroup | None:
        nonlocal claim_idx
        async with claim_lock:
            if time.monotonic() - started >= max(1, int(budget_seconds)):
                return None
            if claim_idx >= len(groups):
                return None
            group = groups[claim_idx]
            claim_idx += 1
            return group

    async def _worker() -> None:
        while True:
            group = await _claim()
            if group is None:
                return
            chunk: list[str] = []
            try:
                async with AsyncSessionLocal() as gdb:
                    found, new, sent = await _process_group(
                        gdb,
                        group,
                        max_listings=max_listings,
                        notify=notify,
                        log=chunk,
                        sources_only=sources_only,
                    )
                    await commit_session(gdb)
                async with agg_lock:
                    totals["found"] += found
                    totals["new"] += new
                    totals["notifications"] += sent
                    totals["done"] += 1
                    log_chunks.extend(chunk)
            except Exception as exc:
                async with agg_lock:
                    totals["errors"] += 1
                    totals["done"] += 1
                    log_chunks.append(f"  ✗ Група {group.key[:8]}…: {exc}")
                logger.exception("Monitor group failed key=%s", group.key[:12])

    await asyncio.gather(*[asyncio.create_task(_worker()) for _ in range(workers_n)])

    deferred = max(0, len(groups) - claim_idx)
    totals["deferred"] = deferred
    log.extend(log_chunks)
    elapsed = int(time.monotonic() - started)
    log.append(
        f"  · Групи: done={totals['done']}/{len(groups)} "
        f"deferred={deferred} errors={totals['errors']} "
        f"workers={workers_n} elapsed={elapsed}s"
    )
    return totals


async def run_parser_cycle(
    db: AsyncSession,
    *,
    triggered_by: str = "scheduler",
    sources: list[str] | None = None,
) -> ParseRun:
    """
    Запуск циклу парсингу.
    sources: None — усі джерела; інакше лише вказані (auto_ria, olx, telegram).
    """
    settings = await get_parser_settings()
    if not settings.get("enabled", True) and triggered_by == "scheduler":
        run = ParseRun(
            status=ParseRunStatus.success,
            triggered_by=triggered_by,
            log=["Парсинг вимкнено в налаштуваннях"],
            finished_at=now_kyiv(),
        )
        db.add(run)
        await db.flush()
        return run

    sources_only = None
    if sources:
        sources_only = normalize_sources(sources)

    run = ParseRun(status=ParseRunStatus.running, triggered_by=triggered_by, log=[])
    db.add(run)
    await db.flush()
    run._monitor_deferred = 0

    source_label = ", ".join(sources_only) if sources_only else "усі джерела"
    log: list[str] = [f"Старт {format_kyiv()} ({source_label})"]
    total_found = 0
    total_new = 0
    total_notifications = 0
    groups_count = 0
    searches_count = 0
    had_errors = False

    try:
        # Строк зберігання стосується всіх джерел, тож чистимо до парсингу
        # і незалежно від того, чи увімкнений Telegram.
        try:
            from app.services.listings.retention import (
                listing_max_age_days,
                purge_stale_listings,
            )

            purged = await purge_stale_listings(db)
            if purged:
                log.append(
                    f"Видалено {purged} оголошень старших за {listing_max_age_days()} днів"
                )
        except Exception as exc:
            log.append(f"Очищення старих оголошень: {exc}")
            logger.exception("Stale listings purge failed")

        run_telegram = sources_only is None or "telegram" in sources_only
        if run_telegram and settings.get("telegram_enabled", True):
            try:
                tg_saved = await run_telegram_channels_cycle(db, settings, log)
                total_found += tg_saved
                from app.services.monitoring.parser_status import record_parser_status

                await record_parser_status("telegram", ok=True, count=tg_saved)
            except Exception as exc:
                had_errors = True
                log.append(f"Telegram ingest: {exc}")
                from app.services.monitoring.parser_status import record_parser_status

                await record_parser_status("telegram", ok=False, error=str(exc))
                logger.exception("Telegram channels cycle failed")

        from app.models.models import User
        from app.services.billing.plans import enforce_active_searches_quota

        # Після кінця trial / downgrade — вимкнути зайві активні моніторинги.
        active_user_ids = await db.scalars(
            select(SearchQuery.user_id).where(SearchQuery.is_active.is_(True)).distinct()
        )
        for uid in active_user_ids.all():
            owner = await db.get(User, uid)
            if owner:
                await enforce_active_searches_quota(db, owner)

        rows = await db.scalars(select(SearchQuery).where(SearchQuery.is_active.is_(True)))
        active_rows = list(rows.all())
        active = [(sq.id, sq.filters) for sq in active_rows]
        checked_at_by_search = {sq.id: sq.last_checked_at for sq in active_rows}
        searches_count = len(active)

        if not active:
            log.append("Немає активних пошуків")
        else:
            groups = sort_groups_by_staleness(
                group_searches(active, similar=True),
                checked_at_by_search,
            )
            groups_count = len(groups)
            similar_count = sum(1 for g in groups if g.similar)
            interval_s = int(settings.get("interval_seconds") or 300)
            # Scheduler — короткий тік; ручний/admin — повний прохід.
            budget_s = (
                cycle_work_budget_seconds(interval_s)
                if triggered_by == "scheduler"
                else 10_000
            )
            log.append(
                f"Активних пошуків: {searches_count}, груп fetch: {groups_count}"
                + (f" (схожих {similar_count})" if similar_count else "")
                + f" · бюджет {budget_s}s · паралель {group_concurrency_for_db()}"
            )

            pending = [
                g
                for g in groups
                if not (
                    sources_only == ["telegram"]
                    and "telegram" not in sources_for_filters(g.filters)
                )
            ]
            skipped_tg_only = groups_count - len(pending)
            if skipped_tg_only:
                log.append(f"  ⊘ Пропущено {skipped_tg_only} груп без telegram у джерелах")

            group_stats = await _process_groups_parallel(
                pending,
                max_listings=settings["max_listings_per_group"],
                notify=settings.get("notify_telegram", True),
                sources_only=sources_only,
                budget_seconds=budget_s,
                log=log,
            )
            total_found += group_stats["found"]
            total_new += group_stats["new"]
            total_notifications += group_stats["notifications"]
            # Worker читає для швидкого retry (не ORM-колонка).
            run._monitor_deferred = int(group_stats.get("deferred") or 0)
            if group_stats["errors"]:
                had_errors = True
            if group_stats["deferred"]:
                log.append(
                    f"  ⏱ Відкладено {group_stats['deferred']} груп на наступний тік "
                    "(staleness-черга)"
                )

        try:
            from app.services.notifications.queue_hygiene import (
                heal_monitor_telegram_gaps,
                run_telegram_queue_hygiene,
            )

            hygiene = await run_telegram_queue_hygiene(db)
            if hygiene and (hygiene.get("abandoned") or hygiene.get("heavy_disconnected")):
                log.append(
                    "· Hygiene Telegram: "
                    f"abandon={hygiene.get('abandoned', 0)}, "
                    f"heavy_off={hygiene.get('heavy_disconnected', 0)}, "
                    f"unsent≈{hygiene.get('deliverable_unsent', 0)}"
                )
            # Кожен цикл: gap без sent TG (не лише is_new), навіть якщо hygiene на cooldown.
            if not hygiene:
                gap = await heal_monitor_telegram_gaps(db, limit=40)
                if gap.get("notifications_created") or gap.get("delivered"):
                    log.append(
                        "· Gap heal Telegram: "
                        f"created={gap.get('notifications_created', 0)}, "
                        f"delivered={gap.get('delivered', 0)}, "
                        f"left={gap.get('remaining_gap', 0)}"
                    )
                    total_notifications += int(gap.get("delivered") or 0)
        except Exception:
            logger.exception("Telegram queue hygiene in parser cycle failed")

        try:
            from app.services.notifications.service import deliver_pending_monitor_telegram

            for _ in range(4):
                extra = await deliver_pending_monitor_telegram(db, limit=30)
                if not extra:
                    break
                total_notifications += extra
                log.append(f"· Догонка Telegram (глобально): +{extra}")
        except Exception:
            logger.exception("Global pending monitor Telegram delivery failed")

        run.status = ParseRunStatus.partial if had_errors else ParseRunStatus.success
        run.filter_groups = groups_count
        run.searches_processed = searches_count
        run.listings_found = total_found
        run.listings_new = total_new
        run.notifications_sent = total_notifications
        run.log = log
        run.finished_at = now_kyiv()
        await db.flush()
        return run

    except Exception as exc:
        run.status = ParseRunStatus.failed
        run.error = str(exc)
        log.append(f"Критична помилка: {exc}")
        run.log = log
        run.finished_at = now_kyiv()
        await db.flush()
        raise


async def ingest_preview_results(
    db: AsyncSession,
    filters,
    items: list[ListingOut],
    *,
    total: int | None = None,
    pages: int | None = None,
) -> None:
    """Зберігає результати preview-пошуку в кеш і БД."""
    listing_ids: list[str] = []
    for item in items:
        listing = await upsert_listing(db, item)
        listing_ids.append(listing.id)

    key = filters_group_key(filters)
    settings = await get_parser_settings()
    await set_filter_cache(
        key,
        listing_ids,
        ttl_seconds=settings["cache_ttl_seconds"],
        total=total if total is not None else len(listing_ids),
        pages=pages,
    )


async def run_parser_for_search(db: AsyncSession, search_id: str) -> None:
    search = await db.get(SearchQuery, search_id)
    if not search or not search.is_active:
        return
    settings = await get_parser_settings()
    group = group_searches([(search.id, search.filters)])[0]
    log: list[str] = []
    await _process_group(
        db,
        group,
        max_listings=settings["max_listings_per_group"],
        notify=settings.get("notify_telegram", True),
        log=log,
    )
    await _deliver_monitor_telegram_for_searches(db, [search], 0, log)
