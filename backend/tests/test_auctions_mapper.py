from app.services.auctions.copart import build_filter
from app.services.auctions.damage import (
    build_copart_damage_expr,
    damage_ua,
    lot_matches_damage,
    normalize_damage_code,
)
from app.services.auctions.iaai import (
    _parse_search_auction_datetime,
    _parse_search_damage,
    build_searches,
)
from app.services.auctions.mapper import (
    _copart_images,
    _upgrade_copart_thumb,
    copart_lot_to_listing,
    iaai_lot_to_listing,
)


def test_copart_build_filter():
    flt = build_filter(
        makes=["Toyota"],
        models=["Camry"],
        year_from=2018,
        year_to=2023,
        max_odometer=100000,
        exclude_damages=["WATER/FLOOD"],
        acv_from=5000,
        acv_to=15000,
    )
    assert 'lot_make_desc:"TOYOTA"' in flt["MAKE"][0]
    assert 'lot_model_desc:"CAMRY"' in flt["MODEL"][0]
    assert "lot_year:[2018 TO 2023]" in flt["YEAR"][0]
    assert "odometer_reading_received:[* TO 100000]" in flt["ODM"][0]
    assert '-damage_desc:"WATER/FLOOD"' in flt["DAMAGE"][0]
    assert "lot_plug_acv:[5000 TO 15000]" in flt["ACV"][0]
    assert "AUCTION_DATE_UTC" not in flt


def test_copart_build_filter_upcoming_date_range():
    from datetime import datetime, timezone

    from app.services.auctions.timing import solr_auction_date_utc

    now = datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc)
    # Підміняємо «зараз» через прямий виклик helper у build_filter — передаємо timing
    # і перевіряємо формат; точний timestamp плаває, тому патчимо range builder.
    from unittest.mock import patch

    with patch(
        "app.services.auctions.timing.copart_auction_date_solr_range",
        return_value=f"auction_date_utc:[{solr_auction_date_utc(now)} TO *]",
    ):
        flt = build_filter(auction_timing="upcoming")
    assert flt["AUCTION_DATE_UTC"][0].startswith("auction_date_utc:[2026-12-10T20:00:00Z TO *]")


def test_damage_helpers():
    assert normalize_damage_code("Flood Water") == "WATER/FLOOD"
    assert damage_ua("NORMAL WEAR & TEAR") == "Знос / нормальний"
    assert build_copart_damage_expr(include=["FRONT END", "REAR END"])
    assert lot_matches_damage(
        primary="Flood Water",
        include=None,
        exclude=["WATER/FLOOD"],
    ) is False
    assert lot_matches_damage(primary="FRONT END", include=["FRONT END"], exclude=None) is True


def test_iaai_search_snippet_parsers():
    snippet = (
        "2022 TOYOTA HIGHLANDER XLE Stock #: 46810784 Clear Normal Wear & Tear "
        "Wed Dec 09, 1:34am CST SUVs 128,352 mi Run & Drive Intact Key Available"
    )
    dt = _parse_search_auction_datetime(snippet)
    assert dt is not None
    assert "2026-12-09" in dt or "T01:34" in dt or "T07:34" in dt or "01:34" in dt
    damage, loss = _parse_search_damage(snippet)
    assert damage and "Normal Wear" in damage
    assert loss is None

    flood = (
        "2018 TOYOTA CAMRY Salvage Flood Water Wed Dec 09, 1:30am CST Automobiles"
    )
    damage2, _ = _parse_search_damage(flood)
    assert damage2 == "Flood Water"


def test_iaai_build_searches():
    searches = build_searches(
        makes=["BMW"],
        models=["X5"],
        year_from=2020,
        year_to=2024,
        max_odometer=80000,
        keyword="VIN123",
    )
    assert any(s.get("Facets") and s["Facets"][0]["Value"] == "BMW" for s in searches)
    assert any(
        s.get("Facets") and s["Facets"][0].get("Group") == "Model" and s["Facets"][0]["Value"] == "X5"
        for s in searches
    )
    assert any(s.get("FullSearch") == "VIN123" for s in searches)
    assert any(
        (s.get("LongRanges") or [{}])[0].get("Name") == "Year" for s in searches
    )


def test_copart_thumb_upgrade():
    thb = "https://cs.copart.com/v1/AUTH_x/lpp/0926/abc_thb.jpg"
    assert _upgrade_copart_thumb(thb).endswith("_hrs.jpg")
    assert "_thb." not in _upgrade_copart_thumb(thb)
    # Не вигадуємо битий URL без суфікса.
    images = _copart_images({"tims": thb})
    assert images == [thb.replace("_thb.", "_hrs.")]


def test_copart_lot_to_listing():
    lot = {
        "lotNumberStr": "81234567",
        "lcy": 2019,
        "mkn": "TOYOTA",
        "lm": "CAMRY",
        "ld": "2019 Toyota Camry SE",
        "orr": 45000,
        "ord": "ACTUAL",
        "dd": "Front End",
        "sdd": "Minor Dent/Scratches",
        "yn": "TX - Dallas",
        "hb": 3200,
        "ad": 1796828400000,  # 2026-12-09 15:00 UTC
        "fv": "4T1B11HK****12345",
        "td": "TX - CERT OF TITLE-SALVAGE",
        "egn": "2.5L I-4 203HP",
        "tims": "https://cs.copart.com/v1/AUTH_x/lpp/0926/abc_thb.jpg",
        "dynamicLotDetails": {
            "currentBid": 4150,
            "saleStatus": "MINIMUM_BID",
            "buyTodayBid": 12500,
        },
        "lotPlugAcv": 18000,
    }
    listing = copart_lot_to_listing(lot)
    assert listing is not None
    assert listing.id == "copart_81234567"
    assert listing.source == "copart"
    assert listing.usa_import is True
    assert listing.currency == "USD"
    assert listing.price == 4150
    assert listing.vin == "4T1B11HK****12345"
    assert listing.engine_volume_l == 2.5
    assert listing.source_data.get("current_bid") == 4150
    assert listing.source_data.get("acv") == 18000
    assert listing.source_data.get("price_is_acv") is False
    assert listing.source_data.get("sale_status") == "MINIMUM_BID"
    assert listing.source_data.get("buy_today_bid") == 12500
    assert listing.source_data.get("odometer_brand") == "ACTUAL"
    assert listing.source_data.get("title_code") == "TX - CERT OF TITLE-SALVAGE"
    assert listing.source_data.get("auction_datetime", "").startswith("2026-12-09")
    assert listing.mileage > 45000  # miles → km
    assert "copart.com/lot/81234567" in listing.url
    assert len(listing.images) == 1
    assert listing.images[0].endswith("_hrs.jpg")
    assert listing.description and "Передня" in listing.description
    assert "ACV" not in (listing.description or "")
    # lotdetails без dynamicLotDetails — беремо top-level bid.
    flat = {
        "ln": "90001122",
        "lcy": 2020,
        "mkn": "HONDA",
        "lm": "ACCORD",
        "hb": 2100,
        "orr": 10000,
        "lotPlugAcv": 12000,
    }
    flat_listing = copart_lot_to_listing(flat)
    assert flat_listing is not None
    assert flat_listing.id == "copart_90001122"
    assert flat_listing.price == 2100
    assert flat_listing.source_data.get("price_is_acv") is False


def test_iaai_lot_to_listing():
    lot = {
        "inventory_id": "12345678~SID",
        "year": "2021",
        "make": "HONDA",
        "model": "CIVIC",
        "name": "2021 Honda Civic",
        "odometer": 30000,
        "damage": "Side",
        "acv": 19900,
        "auction_datetime": "2026-12-09T07:34:00-06:00",
        "run_and_drive": True,
        "keys": "Yes",
        "photo": "https://vis.iaai.com/resizer?x=1",
        "url": "https://www.iaai.com/VehicleDetail/12345678~SID",
        "raw_snippet": (
            "2021 HONDA CIVIC Salvage Side Gasoline Automatic "
            "VIN: 1HGBH41JXMN109186 Run & Drive"
        ),
        "detail": {
            "high_bid": 4100,
            "primary_damage": "Side",
            "vin": "1HGBH41JXMN109186",
        },
    }
    listing = iaai_lot_to_listing(lot)
    assert listing is not None
    assert listing.source == "iaai"
    assert listing.usa_import is True
    assert listing.price == 4100
    assert listing.vin == "1HGBH41JXMN109186"
    assert listing.source_data.get("current_bid") == 4100
    assert listing.source_data.get("auction_datetime", "").startswith("2026-12-09")
    assert listing.source_data.get("run_and_drive") is True
    # Без ставки показуємо ACV як орієнтир.
    no_bid = dict(lot)
    no_bid["detail"] = {}
    listing2 = iaai_lot_to_listing(no_bid)
    assert listing2 is not None
    assert listing2.price == 19900
    assert listing2.source_data.get("price_is_acv") is True
    assert listing2.fuel == "Бензин"
