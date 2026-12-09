from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.core.security import get_current_user_id
from app.schemas.schemas import (
    AuctionEnrichRequest,
    AuctionSearchFilters,
    ListingOut,
    PaginatedListings,
)
from app.services.auctions.enrich import enrich_auction_listing
from app.services.auctions.service import run_auction_search

router = APIRouter(prefix="/auctions", tags=["auctions"])


@router.post("/search", response_model=PaginatedListings)
async def search_us_auctions(
    filters: AuctionSearchFilters,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=50),
    _user_id: str = Depends(get_current_user_id),
):
    """Live-пошук лотів Copart / IAAI (категорія «З США»)."""
    return await run_auction_search(filters, page=page, per_page=per_page)


@router.post("/enrich", response_model=ListingOut)
async def enrich_us_auction_listing(
    body: AuctionEnrichRequest,
    _user_id: str = Depends(get_current_user_id),
):
    """Повна галерея + характеристики лота (для модалки, як gallery у UA-пошуку)."""
    return await enrich_auction_listing(body.listing)
