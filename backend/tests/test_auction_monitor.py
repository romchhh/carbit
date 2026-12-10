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

    # IAAI: лот з датою «сьогодні» (вже після live-вікна) лишається в «ще будуть».
    iaai_today = _lot(
        id="iaai_today-SID",
        source="iaai",
        source_data={
            "odometer_miles": 30000,
            "current_bid": 4100,
            "acv": 12000,
            "damage": "Side",
            "auction_datetime": datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc).isoformat(),
        },
    )
    assert listing_matches_timing(iaai_today, "upcoming", now=now) is True

    from app.services.auctions.timing import copart_auction_date_solr_range

    assert copart_auction_date_solr_range("upcoming", now=now) == (
        "auction_date_utc:[2026-12-09T15:00:00Z TO *]"
    )
    assert copart_auction_date_solr_range(None, now=now) is None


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


def test_monitor_rejects_missing_values_when_bounds_set():
    """Live search відкидає лоти без ACV/ставки/миль — монітор має так само."""
    base = _lot()
    no_miles = base.model_copy(
        update={"source_data": {**(base.source_data or {}), "odometer_miles": None}}
    )
    assert (
        listing_matches_auction_monitor(
            no_miles, SearchFilters(category="usa", max_odometer_miles=50000)
        )
        is False
    )

    no_acv = base.model_copy(
        update={"source_data": {**(base.source_data or {}), "acv": None}, "price": 4100}
    )
    assert (
        listing_matches_auction_monitor(
            no_acv, SearchFilters(category="usa", acv_from=5000, acv_to=20000)
        )
        is False
    )

    no_bid = base.model_copy(
        update={
            "price": 0,
            "source_data": {
                **(base.source_data or {}),
                "current_bid": None,
                "high_bid": None,
                "price_is_acv": True,
                "acv": 12000,
            },
        }
    )
    assert (
        listing_matches_auction_monitor(
            no_bid, SearchFilters(category="usa", bid_from=1000, bid_to=9000)
        )
        is False
    )

    no_year = base.model_copy(update={"year": None})
    assert (
        listing_matches_auction_monitor(
            no_year, SearchFilters(category="usa", year_from=2018, year_to=2022)
        )
        is False
    )


def test_monitor_timing_filter():
    upcoming = _lot(
        source_data={
            **(_lot().source_data or {}),
            "auction_datetime": "2099-06-01T15:00:00+00:00",
        }
    )
    ended = _lot(
        id="iaai_ended",
        source_data={
            **(_lot().source_data or {}),
            "auction_datetime": "2000-01-01T15:00:00+00:00",
        },
    )
    assert (
        listing_matches_auction_monitor(
            upcoming, SearchFilters(category="usa", auction_timing="upcoming")
        )
        is True
    )
    assert (
        listing_matches_auction_monitor(
            upcoming, SearchFilters(category="usa", auction_timing="ended")
        )
        is False
    )
    assert (
        listing_matches_auction_monitor(
            ended, SearchFilters(category="usa", auction_timing="ended")
        )
        is True
    )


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


def test_exclude_damage_rejects_unknown_damage():
    """Без даних про пошкодження не пропускаємо, якщо є exclude (flood/burn…)."""
    item = _lot(
        source_data={
            "odometer_miles": 30000,
            "current_bid": 4100,
            "acv": 12000,
            "damage": None,
            "secondary_damage": None,
            "loss_type": None,
        }
    )
    assert (
        listing_matches_auction_monitor(
            item, SearchFilters(category="usa", exclude_damages=["WATER/FLOOD"])
        )
        is False
    )


def test_brand_model_not_substring_false_positive():
    """Короткі марки не мають матчитись усередині інших слів."""
    item = _lot(
        brand="Program Auto",
        model="X",
        title="2020 Program Auto Special",
        source_data={
            "odometer_miles": 10000,
            "current_bid": 1000,
            "acv": 9000,
            "damage": "Side",
        },
    )
    assert (
        listing_matches_auction_monitor(item, SearchFilters(category="usa", brand="Ram"))
        is False
    )


def test_keyword_all_tokens_required():
    item = _lot(title="2020 Honda Civic LX", brand="Honda", model="Civic")
    assert (
        listing_matches_auction_monitor(
            item, SearchFilters(category="usa", keyword="civic lx")
        )
        is True
    )
    assert (
        listing_matches_auction_monitor(
            item, SearchFilters(category="usa", keyword="civic touring")
        )
        is False
    )
