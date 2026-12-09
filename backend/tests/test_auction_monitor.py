from datetime import datetime, timedelta, timezone

from app.core.timezone import now_kyiv
from app.schemas.schemas import ListingOut, SearchFilters
from app.services.auctions.monitor import (
    is_auction_monitor,
    is_bidding_window,
    listing_matches_auction_monitor,
    search_filters_to_auction,
    wants_bidding_alerts,
)
from app.services.parser.filter_groups import similar_fetch_signature


def _lot(**overrides) -> ListingOut:
    base = dict(
        id="iaai_1-SID",
        source="iaai",
        title="2020 Honda Civic",
        brand="Honda",
        model="Civic",
        year=2020,
        price=4100,
        currency="USD",
        mileage=48000,
        fuel="Бензин",
        transmission="Автомат",
        region="Dallas",
        description=None,
        images=[],
        url="https://www.iaai.com/VehicleDetail/1~SID",
        seller_type="auction",
        source_data={
            "odometer_miles": 30000,
            "current_bid": 4100,
            "acv": 12000,
            "damage": "Side",
        },
        price_history=[],
        is_duplicate=False,
        published_at=now_kyiv(),
        found_at=now_kyiv(),
    )
    base.update(overrides)
    return ListingOut(**base)


def test_is_auction_monitor():
    assert is_auction_monitor(SearchFilters(category="usa")) is True
    assert is_auction_monitor(SearchFilters(category="used")) is False
    assert is_auction_monitor({"category": "usa", "auctions": ["copart"]}) is True


def test_wants_bidding_alerts_default_on():
    assert wants_bidding_alerts(SearchFilters(category="usa")) is True
    assert wants_bidding_alerts(SearchFilters(category="usa", notify_bidding_start=None)) is True
    assert wants_bidding_alerts(SearchFilters(category="usa", notify_bidding_start=False)) is False
    assert wants_bidding_alerts(SearchFilters(category="used")) is False


def test_usa_not_similar_grouped():
    filters = SearchFilters(category="usa", brand="Toyota", model="Camry")
    assert similar_fetch_signature(filters) is None


def test_search_filters_to_auction():
    filters = SearchFilters(
        category="usa",
        brand="Toyota",
        model="Camry",
        year_from=2018,
        year_to=2022,
        max_odometer_miles=80000,
        damages=["FRONT END"],
        exclude_damages=["WATER/FLOOD"],
        acv_from=5000,
        acv_to=20000,
        bid_from=1000,
        auctions=["copart", "iaai"],
        notify_bidding_start=True,
    )
    auction = search_filters_to_auction(filters)
    assert auction.makes == ["Toyota"]
    assert auction.models == ["Camry"]
    assert auction.max_odometer_miles == 80000
    assert auction.exclude_damages == ["WATER/FLOOD"]
    assert auction.auctions == ["copart", "iaai"]


def test_bidding_window():
    now = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
    assert is_bidding_window(now, now=now) is True
    assert is_bidding_window(now - timedelta(minutes=10), now=now) is True
    assert is_bidding_window(now + timedelta(minutes=10), now=now) is True
    assert is_bidding_window(now - timedelta(hours=3), now=now) is False
    assert is_bidding_window(None, now=now) is False


def test_auction_timing_phase():
    from app.services.auctions.timing import auction_phase, listing_matches_timing

    now = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
    assert auction_phase(now, now=now) == "live"
    assert auction_phase(now + timedelta(hours=5), now=now) == "upcoming"
    assert auction_phase(now - timedelta(hours=5), now=now) == "ended"
    assert auction_phase(None, now=now) is None

    upcoming = _lot(
        source_data={
            "odometer_miles": 30000,
            "current_bid": 4100,
            "acv": 12000,
            "damage": "Side",
            "auction_datetime": (now + timedelta(hours=5)).isoformat(),
        }
    )
    ended = _lot(
        id="iaai_2-SID",
        source_data={
            "odometer_miles": 30000,
            "current_bid": 4100,
            "acv": 12000,
            "damage": "Side",
            "auction_datetime": (now - timedelta(hours=5)).isoformat(),
        },
    )
    assert listing_matches_timing(upcoming, "upcoming", now=now) is True
    assert listing_matches_timing(upcoming, "ended", now=now) is False
    assert listing_matches_timing(ended, "ended", now=now) is True
    assert listing_matches_timing(ended, None, now=now) is True


def test_search_filters_to_auction_timing():
    auction = search_filters_to_auction(
        SearchFilters(category="usa", brand="Toyota", auction_timing="live")
    )
    assert auction.auction_timing == "live"
    auction_all = search_filters_to_auction(SearchFilters(category="usa", auction_timing="nope"))
    assert auction_all.auction_timing is None


def test_listing_matches_auction_monitor():
    filters = SearchFilters(
        category="usa",
        brand="Honda",
        year_from=2019,
        auctions=["iaai"],
        max_odometer_miles=50000,
        exclude_damages=["WATER/FLOOD"],
        acv_from=8000,
        acv_to=20000,
    )
    item = _lot()
    assert listing_matches_auction_monitor(item, filters) is True

    other = item.model_copy(update={"brand": "Toyota", "title": "2020 Toyota Camry", "model": "Camry"})
    assert listing_matches_auction_monitor(other, filters) is False

    miles = item.model_copy(
        update={"source_data": {**(item.source_data or {}), "odometer_miles": 90000}}
    )
    assert listing_matches_auction_monitor(miles, filters) is False

    flood = item.model_copy(
        update={"source_data": {**(item.source_data or {}), "damage": "Flood Water"}}
    )
    assert listing_matches_auction_monitor(flood, filters) is False

    low_acv = item.model_copy(
        update={"source_data": {**(item.source_data or {}), "acv": 3000}}
    )
    assert listing_matches_auction_monitor(low_acv, filters) is False


def test_keyword_and_source_gates():
    filters = SearchFilters(category="usa", auctions=["copart"], keyword="81234567")
    copart = _lot(
        id="copart_81234567",
        source="copart",
        source_data={"lot_number": "81234567", "odometer_miles": 10, "damage": "Front End"},
    )
    assert listing_matches_auction_monitor(copart, filters) is True
    iaai = _lot(source="iaai")
    assert listing_matches_auction_monitor(iaai, filters) is False
