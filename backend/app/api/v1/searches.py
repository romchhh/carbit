from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user_id
from app.models.models import User, SearchQuery
from app.schemas.schemas import (
    GuestLiveSearchOut,
    PaginatedListings,
    SearchFilters,
    SearchLiveResultsOut,
    SearchQueryCreate,
    SearchQueryOut,
    SearchQueryUpdate,
)
from app.services.parser.linking import seed_search_baseline
from app.services.parser.monitor_results import get_monitor_results
from app.services.parser.results import (
    mark_search_listings_seen,
    search_queries_to_out,
    search_query_to_out,
)
from app.services.parser.tasks import schedule_parse_search
from app.services.search.guest_guard import (
    enforce_guest_search_protection,
    verify_guest_internal_secret,
)
from app.services.search.guest_search import GUEST_SEARCH_LIMIT, enforce_guest_search_limit
from app.services.search.search_endpoint import run_live_search
from app.services.rate_limit import client_ip

router = APIRouter(prefix="/searches", tags=["searches"])


async def _get_user(user_id: str, db: AsyncSession) -> User:
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    return user


@router.get("", response_model=list[SearchQueryOut])
async def list_searches(
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    user = await _get_user(user_id, db)
    from app.services.billing.plans import enforce_active_searches_quota

    await enforce_active_searches_quota(db, user)

    result = await db.scalars(
        select(SearchQuery).where(SearchQuery.user_id == user_id).order_by(SearchQuery.created_at.desc())
    )
    return await search_queries_to_out(db, list(result.all()))


@router.post("/live", response_model=PaginatedListings)
async def live_search(
    filters: SearchFilters,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=50),
    sort_by: str = Query("newest"),
    mode: str = Query("preview", pattern="^(preview|browse)$"),
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Live multi-source search (AUTO.RIA + OLX). Also exposed as POST /auto-ria/search."""
    from app.services.billing.plans import effective_live_searches_hour

    user = await _get_user(user_id, db)
    return await run_live_search(
        filters,
        user_id=user_id,
        page=page,
        per_page=per_page,
        sort_by=sort_by,
        mode=mode,
        hourly_limit=effective_live_searches_hour(user),
    )


@router.post("/live/guest", response_model=GuestLiveSearchOut)
async def guest_live_search(
    filters: SearchFilters,
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=20),
    sort_by: str = Query("newest"),
    _: None = Depends(verify_guest_internal_secret),
):
    """Безкоштовний пошук без реєстрації (обмежено по IP, лише через frontend proxy)."""
    await enforce_guest_search_protection(request)
    if page != 1:
        raise HTTPException(400, "Гостьовий пошук доступний лише для першої сторінки")

    remaining = await enforce_guest_search_limit(request)
    ip = client_ip(request)
    result = await run_live_search(
        filters,
        user_id=f"guest:{ip}",
        page=1,
        per_page=per_page,
        sort_by=sort_by,
        mode="preview",
        hourly_limit=10_000,
        skip_rate_limit=True,
    )
    payload = result.model_dump()
    return GuestLiveSearchOut(
        **payload,
        guest_searches_remaining=remaining,
        guest_searches_limit=GUEST_SEARCH_LIMIT,
    )


@router.post("/seen-all")
async def mark_all_searches_seen(
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Скидає new_count для всіх моніторингів користувача (відкриття розділу)."""
    from app.services.notifications.service import deliver_pending_monitor_telegram

    result = await db.scalars(select(SearchQuery).where(SearchQuery.user_id == user_id))
    marked = 0
    for sq in result.all():
        if (sq.new_count or 0) > 0:
            for _ in range(5):
                batch = await deliver_pending_monitor_telegram(
                    db,
                    search_ids=[sq.id],
                    limit=100,
                )
                if not batch:
                    break
            await mark_search_listings_seen(db, sq)
            marked += 1
    return {"marked": marked}


@router.get("/{search_id}", response_model=SearchQueryOut)
async def get_search(
    search_id: str,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    sq = await db.get(SearchQuery, search_id)
    if not sq or sq.user_id != user_id:
        raise HTTPException(404, "Search not found")
    return await search_query_to_out(db, sq)


@router.get("/{search_id}/results", response_model=SearchLiveResultsOut)
async def get_search_results(
    search_id: str,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=50),
    sort_by: str = Query("newest"),
    mark_seen: bool = Query(False),
    price_drops_only: bool = Query(False),
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    sq = await db.get(SearchQuery, search_id)
    if not sq or sq.user_id != user_id:
        raise HTTPException(404, "Search not found")

    results = await get_monitor_results(
        db,
        sq,
        user_id=user_id,
        page=page,
        per_page=per_page,
        sort_by=sort_by,
        price_drops_only=price_drops_only,
    )

    if (sq.new_count or 0) > 0:
        from app.services.notifications.service import deliver_pending_monitor_telegram

        await deliver_pending_monitor_telegram(db, search_ids=[sq.id], limit=50)

    if mark_seen:
        await mark_search_listings_seen(db, sq)

    return SearchLiveResultsOut(search=await search_query_to_out(db, sq), results=results)


@router.post("/{search_id}/seen", response_model=SearchQueryOut)
async def mark_search_seen(
    search_id: str,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    sq = await db.get(SearchQuery, search_id)
    if not sq or sq.user_id != user_id:
        raise HTTPException(404, "Search not found")
    if (sq.new_count or 0) > 0:
        from app.services.notifications.service import deliver_pending_monitor_telegram

        await deliver_pending_monitor_telegram(db, search_ids=[sq.id], limit=50)
    await mark_search_listings_seen(db, sq)
    return await search_query_to_out(db, sq)


@router.post("", response_model=SearchQueryOut, status_code=201)
async def create_search(
    body: SearchQueryCreate,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    user = await _get_user(user_id, db)
    from app.services.billing.plans import enforce_active_searches_quota

    await enforce_active_searches_quota(db, user)
    active_count = await db.scalar(
        select(func.count())
        .select_from(SearchQuery)
        .where(SearchQuery.user_id == user_id, SearchQuery.is_active.is_(True))
    )
    if (active_count or 0) >= user.searches_limit:
        raise HTTPException(403, f"Plan limit reached ({user.searches_limit} searches)")

    sq = SearchQuery(user_id=user_id, name=body.name, filters=body.filters.model_dump(exclude_none=True))
    db.add(sq)
    await db.flush()

    if body.seed_listings:
        await seed_search_baseline(db, sq, body.seed_listings)

    from app.services.notifications.monitor_welcome import notify_monitor_connected

    await notify_monitor_connected(db, user, sq)

    schedule_parse_search(sq.id)
    return await search_query_to_out(db, sq)


@router.patch("/{search_id}", response_model=SearchQueryOut)
async def update_search(
    search_id: str,
    body: SearchQueryUpdate,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    sq = await db.get(SearchQuery, search_id)
    if not sq or sq.user_id != user_id:
        raise HTTPException(404, "Search not found")

    updates = body.model_dump(exclude_none=True)
    was_inactive = not sq.is_active
    user = await _get_user(user_id, db)
    if updates.get("is_active") is True and was_inactive:
        active_count = await db.scalar(
            select(func.count())
            .select_from(SearchQuery)
            .where(SearchQuery.user_id == user_id, SearchQuery.is_active.is_(True))
        )
        if (active_count or 0) >= user.searches_limit:
            raise HTTPException(403, f"Plan limit reached ({user.searches_limit} searches)")

    for field, val in updates.items():
        if field == "filters":
            setattr(sq, field, val.model_dump(exclude_none=True) if hasattr(val, "model_dump") else val)
        else:
            setattr(sq, field, val)

    if "filters" in updates or updates.get("is_active") is True:
        schedule_parse_search(sq.id)

    if updates.get("is_active") is True and was_inactive:
        from app.services.notifications.monitor_welcome import notify_monitor_connected

        await notify_monitor_connected(db, user, sq)

    return await search_query_to_out(db, sq)


@router.delete("/{search_id}", status_code=204)
async def delete_search(
    search_id: str,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    sq = await db.get(SearchQuery, search_id)
    if not sq or sq.user_id != user_id:
        raise HTTPException(404, "Search not found")
    await db.delete(sq)
