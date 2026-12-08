from app.services.auto_ria_beta.mapper import car_to_listing
from app.services.auto_ria_beta.parser import ScrapedCar, parse_listing_details


LISTING_HTML = """
<script type="application/ld+json">
{"@context":"http://schema.org/","@type":"Vehicle","name":"BYD Song Plus 2024",
 "brand":{"@type":"Brand","name":"BYD"},"model":"Song Plus",
 "vehicleIdentificationNumber":"LGXCE4CB3R0672315","productionDate":"2024",
 "color":"Білий","fuelType":"Електро","vehicleTransmission":"Автомат",
 "description":"Не бувала в ДТП.","bodyType":"Позашляховик / Кросовер",
 "numberOfDoors":4,"mileageFromOdometer":{"@type":"QuantitativeValue","value":52000},
 "offers":{"@type":"Offer","priceCurrency":"USD","price":25950}}
</script>
{"id":"badgesPlateNumber","isHide":false,"elements":[{"type":"Text","content":"AB 7875 YA"}]}
{"id":"badgesVin","isHide":false,"elements":[{"type":"Text","content":"LGXCE4CB3R0672315"}]}
{"id":"badgesOrderFrom","isHide":false,"elements":[{"type":"Text","content":"Пригнано з Китаю"}]}
{"id":"descEngineEngine","isHide":false,"elements":[{"content":"Електро"}]}
{"id":"descTransmissionTransmission","isHide":false,"elements":[{"content":"Автомат"}]}
{"id":"descDriveTypeDriveType","isHide":false,"elements":[{"content":"Передній"}]}
{"id":"descColorColor","isHide":false,"elements":[{"content":"Білий"}]}
{"id":"descCharacteristicsValue","isHide":false,"elements":[{"content":"Позашляховик / Кросовер  •  4 дверей  •  5 місць"}]}
{"id":"descSecurityValue","isHide":false,"elements":[{"content":"ABS  •  ESP"}]}
{"id":"descDescription","isHide":false,"elements":[{"content":"Не бувала в ДТП."}]}
{"id":"sellerInfoUserName","isHide":false,"elements":[{"content":"Олена"}]}
{"id":"sellerInfoDia","isHide":false,"elements":[{"content":"Власник авто. Підтверджено через Дію"}]}
{"id":"verifyingsVertitle","isHide":false,"elements":[{"content":"Перевірено AUTO.RIA по VIN-коду"}]}
{"id":"verifyingsProvenDamageName0","isHide":false,"elements":[{"content":"ДТП"}]}
{"id":"verifyingsProvenDamageText00","isHide":false,"elements":[{"content":"Немає офіційно зареєстрованих"}]}
{"id":"verifyingsNaisName0","isHide":false,"elements":[{"content":"Тип обтяження"}]}
{"id":"verifyingsNaisText00","isHide":false,"elements":[{"content":"не виявлено"}]}
{"id":"elDescAccumCapacityValue","isHide":false,"elements":[{"content":"87 кВт-год"}]}
"""

USA_HTML = """
{"id":"badgesOrderFrom","isHide":false,"elements":[{"content":"Пригнано з США"}]}
{"id":"badgesDamaged","isHide":false,"elements":[{"content":"Був у ДТП"}]}
{"id":"badgesVin","isHide":false,"elements":[{"content":"1N4AL3AP8JC123456"}]}
{"id":"badgesPlateNumber","isHide":false,"elements":[{"content":"KA 0007 XB"}]}
"""


def test_parse_listing_details_extracts_vin_plate_and_flags():
    car = ScrapedCar(car_id=40307001, url="https://auto.ria.com/uk/auto_byd_song-plus_40307001.html")
    details = parse_listing_details(LISTING_HTML, car)

    assert car.vin == "LGXCE4CB3R0672315"
    assert car.plate == "AB 7875 YA"
    assert car.year == 2024
    assert car.fuel == "Електро"
    assert car.transmission == "Автомат"
    assert car.drive == "Передній"
    assert car.color == "Білий"
    assert car.seller_name == "Олена"
    assert car.mileage_km == 52000
    assert car.price_usd == 25950
    assert details["import_origin"] == "Пригнано з Китаю"
    assert details["usa_import"] is False
    assert details["had_accident"] is False
    assert details["vin_check"]["accidents_registered"] == "Немає офіційно зареєстрованих"
    assert details["electric"]["battery_capacity"] == "87 кВт-год"
    assert details["options"]["Безпека"] == ["ABS", "ESP"]


def test_parse_usa_and_accident_badges():
    car = ScrapedCar(car_id=1, url="https://auto.ria.com/uk/auto_nissan_altima_1.html")
    details = parse_listing_details(USA_HTML, car)
    assert details["usa_import"] is True
    assert details["had_accident"] is True
    assert car.vin == "1N4AL3AP8JC123456"
    assert "KA" in (car.plate or "")


def test_car_to_listing_maps_identity_and_flags():
    car = ScrapedCar(car_id=40307001, url="https://auto.ria.com/uk/auto_byd_song-plus_40307001.html")
    parse_listing_details(LISTING_HTML, car)
    listing = car_to_listing(car, brand_hint="BYD")

    assert listing.vin == "LGXCE4CB3R0672315"
    assert listing.plate == "AB 7875 YA"
    assert listing.vin_checked is True
    assert listing.vin_check_url == "https://auto.ria.com/vin-check/auto/40307001/"
    assert listing.seller_name == "Олена"
    assert listing.usa_import is False
    assert listing.had_accident is False
    assert listing.source_data["VIN"] == "LGXCE4CB3R0672315"
    assert listing.source_data["plateNumber"] == "AB 7875 YA"
    assert listing.source_data["ria_page_badges"]["usa_import"] is False


def test_search_card_parses_fuel_volume_drive_and_badges():
    html = (
        '<html><body>'
        '<a href="/uk/auto_bmw_x5_123456.html">'
        "BMW X5 2020 25 000 $ • 1 000 000 грн 80 тис. км Бензин, 3 л. Автомат Передній "
        "Позашляховик / Кросовер Київ Перевірений VIN Був у ДТП Пригнано з США"
        "</a>"
        '<div>1 пропозиція</div>'
        "</body></html>"
    )
    from app.services.auto_ria_beta.parser import parse_search_page

    cars, _ = parse_search_page(html)
    assert cars
    car = cars[0]
    listing = car_to_listing(car, brand_hint="BMW")
    assert "3" in (car.fuel or "")
    assert listing.engine_volume_l == 3.0
    assert listing.source_data["autoData"]["driveName"] == "Передній"
    assert listing.source_data["subCategoryName"].startswith("Позашляховик")
    assert listing.vin_checked is True
    assert listing.had_accident is True
    assert listing.usa_import is True
    assert listing.vin is None
    assert car.city == "Київ"
    assert listing.region == "Київ"


def test_search_page_parses_embedded_publish_time():
    html = (
        "<html><body>"
        '{"id":"Auto39830536","component":{"publishTime":"Сьогодні о 12:01"}}'
        '{"id":"NewAuto2071226","component":{"publishTime":"Місяць тому"}}'
        '<a href="/uk/auto_zeekr_001_39830536.html">Zeekr 001 2025 55 000 $ Київ</a>'
        '<a href="/uk/newauto/auto-zeekr-007-gt-2071226.html">'
        "Zeekr 007 GT 2026 45 555 $ Київ"
        "</a>"
        "</body></html>"
    )
    from app.services.auto_ria_beta.parser import parse_search_page

    cars, _ = parse_search_page(html)
    used = next(car for car in cars if not car.is_new)
    new_car = next(car for car in cars if car.is_new)
    assert used.posted == "Сьогодні о 12:01"
    assert new_car.posted == "Місяць тому"
    used_listing = car_to_listing(used, brand_hint="Zeekr")
    new_listing = car_to_listing(new_car, brand_hint="Zeekr")
    assert used_listing.published_at.year >= 2025
    assert new_listing.published_at.year >= 2025
    assert (used_listing.found_at - new_listing.published_at).days >= 25


def test_search_page_parses_newauto_dealer_cards():
    html = (
        '<html><body>'
        '<script>{"id":"sortButtonContentCount","isHide":false,"elements":[{"type":"Text","content":"205 пропозицій"}]}</script>'
        '<a href="/uk/newauto/auto-zeekr-007-gt-2071226.html">'
        "В наявності Офіційний дилер ТОП 11 Новий Zeekr 007 GT 2026 "
        "45 555 $ · 2 031 297 грн Без пробігу 825 км Електро Київ"
        "</a>"
        '<a href="/uk/auto_zeekr_001_39830536.html">'
        "Zeekr 001 2025 55 000 $ · 2 464 000 грн 1 тис. км Електро Київ"
        "</a>"
        "</body></html>"
    )
    from app.services.auto_ria_beta.parser import parse_search_page

    cars, total = parse_search_page(html)
    assert total == 205
    assert len(cars) == 2
    new_car = next(car for car in cars if car.is_new)
    used_car = next(car for car in cars if not car.is_new)
    assert new_car.car_id == 2071226
    assert new_car.is_dealer is True
    assert new_car.year == 2026
    assert new_car.mileage_km == 825
    listing = car_to_listing(new_car, brand_hint="Zeekr")
    assert listing.id == "new_auto_ria_2071226"
    assert listing.source == "auto_ria"
    assert listing.is_new is True
    assert new_car.city == "Київ"
    assert used_car.city == "Київ"
    assert used_car.car_id == 39830536
    used_listing = car_to_listing(used_car, brand_hint="Zeekr")
    assert used_listing.id == "auto_ria_39830536"


def test_search_card_city_from_photo_alt_locative():
    html = (
        '<html><body>'
        '<a href="/uk/auto_bmw_x5_111.html">'
        '<img alt="Позашляховик / Кросовер BMW X5 2015 в Львові" src="https://cdn.example/x.jpg">'
        "BMW X5 2015 20 000 $ • 800 000 грн"
        "</a>"
        "</body></html>"
    )
    from app.services.auto_ria_beta.parser import parse_search_page

    cars, _ = parse_search_page(html)
    assert cars[0].city == "Львів"


def test_listings_from_cars_collapses_identical_newauto_stock():
    from app.schemas.schemas import SearchFilters
    from app.services.auto_ria_beta.mapper import listings_from_cars

    shared_photo = (
        "https://cdn.riastatic.com/photosnewr/auto/new_auto_storage/"
        "zeekr-7x__4281893-620x465.jpg"
    )
    other_photo = (
        "https://cdn.riastatic.com/photosnewr/auto/new_auto_storage/"
        "zeekr-7x__4281999-620x465.jpg"
    )
    cars = [
        ScrapedCar(
            car_id=2073874,
            url="https://auto.ria.com/uk/newauto/auto-zeekr-7x-2073874.html",
            brand="Zeekr",
            model="7X",
            year=2026,
            price_usd=54465,
            mileage_km=543,
            is_new=True,
            photo_url=shared_photo,
            photos=[shared_photo],
        ),
        ScrapedCar(
            car_id=2084883,
            url="https://auto.ria.com/uk/newauto/auto-zeekr-7x-2084883.html",
            brand="Zeekr",
            model="7X",
            year=2026,
            price_usd=54465,
            mileage_km=543,
            is_new=True,
            photo_url=shared_photo,
            photos=[shared_photo],
        ),
        ScrapedCar(
            car_id=2084920,
            url="https://auto.ria.com/uk/newauto/auto-zeekr-7x-2084920.html",
            brand="Zeekr",
            model="7X",
            year=2026,
            price_usd=61100,
            mileage_km=715,
            is_new=True,
            photo_url=other_photo,
            photos=[other_photo],
        ),
    ]
    listings = listings_from_cars(cars, SearchFilters(), sort_by="price_asc")
    assert len(listings) == 2
    assert {item.id for item in listings} == {
        "new_auto_ria_2073874",
        "new_auto_ria_2084920",
    }


def test_search_card_prefers_embedded_date_over_future_card_text():
    from datetime import timedelta

    from app.core.timezone import now_kyiv
    from app.services.auto_ria_beta.parser import ScrapedCar, _apply_search_posted_dates

    future = (now_kyiv() + timedelta(days=30)).strftime("%d.%m.%Y")
    car = ScrapedCar(car_id=1, url="https://auto.ria.com/uk/auto_test_1.html", posted=future)
    _apply_search_posted_dates([car], {1: "18 годин тому"})
    assert car.posted == "18 годин тому"


def test_search_card_prefers_clock_publish_time_over_day_bucket():
    from app.services.auto_ria_beta.parser import ScrapedCar, _apply_search_posted_dates, _prefer_posted

    assert _prefer_posted("сьогодні", "Сьогодні о 14:30") == "Сьогодні о 14:30"
    car = ScrapedCar(
        car_id=2,
        url="https://auto.ria.com/uk/auto_test_2.html",
        posted="сьогодні",
    )
    _apply_search_posted_dates([car], {2: "Сьогодні о 12:01"})
    assert car.posted == "Сьогодні о 12:01"


def test_listing_details_extracts_publish_time_from_embedded_json():
    html = (
        "<html><body>"
        '{"autoId":40351832,"publishTime":"Сьогодні о 14:30","addDate":"2026-03-21 14:30:00"}'
        "<span>BYD Song Ultra Ev 2026</span>"
        "</body></html>"
    )
    car = ScrapedCar(
        car_id=40351832,
        url="https://auto.ria.com/uk/auto_byd_song-ultra-ev_40351832.html",
        brand="BYD",
        model="Song Ultra Ev",
        year=2026,
        is_dealer=True,
    )
    parse_listing_details(html, car)
    listing = car_to_listing(car, brand_hint="BYD")
    assert listing.published_at.year >= 2026


def test_search_card_price_ignores_numeric_model_and_year():
    from bs4 import BeautifulSoup

    from app.services.auto_ria_beta.parser import _extract_card_prices, _parse_search_card

    text = "Avatr 12 2025 45 000 $ • 1 980 000 грн"
    assert _extract_card_prices(text) == (45_000, 1_980_000)

    html = (
        '<a href="/uk/auto_avatr_12_2025_12345.html">'
        "Avatr 12 2025 45 000 $ • 1 980 000 грн 10 тис. км Електро"
        "</a>"
    )
    car = _parse_search_card(BeautifulSoup(html, "html.parser").find("a"))
    assert car is not None
    assert car.price_usd == 45_000
    assert car.price_uah == 1_980_000


def test_extract_photos_scopes_to_gallery_and_dedups_sizes():
    from app.services.auto_ria_beta.parser import _extract_photos

    html = """
    <section id="mainPhotoGallery">
      <img src="https://cdn.riastatic.com/photosnewr/auto/new_auto_storage/byd-sea-lion-06__4295664-186x103x70.jpg">
      <img src="https://cdn.riastatic.com/photosnewr/auto/new_auto_storage/byd-sea-lion-06__4295664-1920x1080x90.webp">
      <img src="https://cdn.riastatic.com/photosnewr/auto/new_auto_storage/byd-sea-lion-06__4295665-620x415x70.jpg">
    </section>
    <img src="https://cdn.riastatic.com/photosnewr/auto/new_auto_storage/toyota-rav4__1111111-1920x1080x90.webp">
    <img src="https://cdn.riastatic.com/docs/newauto/common_photos/badge.png">
    """
    from bs4 import BeautifulSoup

    photos = _extract_photos(html, BeautifulSoup(html, "html.parser"))
    assert len(photos) == 2
    assert photos[0].endswith("4295664-1920x1080x90.webp")
    assert photos[1].endswith("4295665-620x415x70.jpg")


def test_extract_photos_dedups_legacy_suffix_sizes():
    from app.services.auto_ria_beta.parser import _extract_photos

    html = """
    <div id="photoSlider">
      <img src="https://cdn0.riastatic.com/photosnew/auto/photo/byd_song-plus__654661870cx.jpg">
      <img src="https://cdn0.riastatic.com/photosnew/auto/photo/byd_song-plus__654661870bx.webp">
      <img src="https://cdn0.riastatic.com/photosnew/auto/photo/byd_song-plus__654661870hd.jpg">
      <img src="https://cdn0.riastatic.com/photosnew/auto/photo/byd_song-plus__654661871fx.jpg">
    </div>
    """
    from bs4 import BeautifulSoup

    photos = _extract_photos(html, BeautifulSoup(html, "html.parser"))
    assert len(photos) == 2
    assert photos[0].endswith("654661870hd.jpg")
    assert photos[1].endswith("654661871fx.jpg")


def test_parse_total_count_ignores_empty_space_match():
    from app.services.auto_ria_beta.parser import parse_total_count

    html = "<html><body> пропозицій <script>{\"id\":\"sortButtonContentCount\",\"elements\":[{\"content\":\"512 пропозицій\"}]}</script></body></html>"
    assert parse_total_count(html) == 512
    assert parse_total_count("<p>   пропозицій</p>") == 0


def test_search_card_uses_add_date_when_publish_time_missing():
    from app.services.auto_ria_beta.parser import parse_search_page

    html = """
    <a href="/uk/auto_zeekr_001_40655791.html">Zeekr 001 2024 41 875 $ 20 тис. км Київ</a>
    {"id":"Auto40655791","addDate":"19 листопада"}
    """
    cars, _total = parse_search_page(html)
    assert len(cars) == 1
    assert cars[0].car_id == 40655791
    assert cars[0].posted == "19 листопада"


def test_search_card_vin_present_is_not_treated_as_vin():
    listing = car_to_listing(
        ScrapedCar(
            car_id=1,
            url="https://auto.ria.com/uk/auto_bmw_x5_1.html",
            brand="BMW",
            vin="present",
            details={"vin_checked": True, "usa_import": True, "had_accident": True},
        )
    )
    assert listing.vin is None
    assert listing.vin_checked is True
    assert listing.usa_import is True
    assert listing.had_accident is True
