from app.models.models import SearchQuery
from app.schemas.schemas import SearchFilters
from app.services.notifications.monitor_welcome import (
    build_monitor_connected_message,
    format_monitor_filters_lines,
)


def test_format_ua_monitor_filters():
    lines = format_monitor_filters_lines(
        SearchFilters(
            brand="Toyota",
            model="Camry",
            year_from=2018,
            year_to=2022,
            price_from=400_000,
            price_to=900_000,
            currency="UAH",
            region="м. Київ",
            sources=["auto_ria", "olx"],
        )
    )
    assert "Toyota Camry" in lines
    assert any("2018–2022" in x for x in lines)
    assert any("AUTO.RIA" in x for x in lines)


def test_monitor_connected_message_mentions_promise():
    sq = SearchQuery(id="s1", user_id="u1", name="Toyota · Київ", filters={})
    text = build_monitor_connected_message(
        sq,
        SearchFilters(brand="Toyota", model="Camry", region="м. Київ"),
    )
    assert "Моніторинг підключено" in text
    assert "нові авто" in text
    assert "Toyota Camry" in text


def test_usa_monitor_connected_message():
    sq = SearchQuery(id="s1", user_id="u1", name="🇺🇸 Honda", filters={})
    text = build_monitor_connected_message(
        sq,
        SearchFilters(
            category="usa",
            brand="Honda",
            auctions=["copart", "iaai"],
            auction_timing="upcoming",
            notify_bidding_start=True,
        ),
    )
    assert "нові лоти" in text
    assert "почнуться торги" in text
    assert "COPART" in text
