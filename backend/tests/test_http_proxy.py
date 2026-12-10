from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from app.services.search import http_proxy


@pytest.fixture(autouse=True)
def _reset_proxy_caches() -> None:
    http_proxy._list_cache.clear()
    http_proxy._rotating_cache.clear()
    http_proxy._sticky_cache.clear()
    http_proxy._last_sticky_url.clear()
    http_proxy._dead_until.clear()
    http_proxy._usage_cache = None


def test_redact_proxy_url_hides_credentials():
    assert http_proxy.redact_proxy_url("http://user:secret@p.webshare.io:80") == "http://***@p.webshare.io:80"
    assert http_proxy.redact_proxy_url("") == ""


def test_httpx_proxy_kwargs():
    assert http_proxy.httpx_proxy_kwargs(None) == {}
    assert http_proxy.httpx_proxy_kwargs("http://u:p@host:80") == {"proxy": "http://u:p@host:80"}


def test_explicit_search_proxy_wins():
    async def run():
        with (
            patch.object(http_proxy.settings, "SEARCH_PROXY_URL", "http://a:b@proxy.test:8080"),
            patch.object(http_proxy.settings, "WEBSHARE_API_KEY", "token"),
        ):
            url = await http_proxy.resolve_search_proxy_url()
        assert url == "http://a:b@proxy.test:8080"

    asyncio.run(run())


def test_webshare_uses_direct_proxy_list():
    async def run():
        payload = {
            "results": [
                {
                    "valid": True,
                    "proxy_address": "82.23.209.165",
                    "port": 6006,
                    "username": "demo",
                    "password": "secret",
                    "country_code": "UA",
                },
                {
                    "valid": True,
                    "proxy_address": "46.203.159.167",
                    "port": 6768,
                    "username": "demo",
                    "password": "secret",
                    "country_code": "UA",
                },
            ]
        }
        with (
            patch.object(http_proxy.settings, "SEARCH_PROXY_URL", ""),
            patch.object(http_proxy.settings, "OLX_PROXY_URL", ""),
            patch.object(http_proxy.settings, "WEBSHARE_API_KEY", "token"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_COUNTRY", "UA"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_MODE", "direct"),
            patch.object(http_proxy, "_webshare_json", new=AsyncMock(return_value=payload)),
        ):
            url = await http_proxy.resolve_search_proxy_url(sticky=True)
        assert "@p.webshare.io" not in url
        assert url.startswith("http://demo:secret@")
        assert url.split("@")[1] in {"82.23.209.165:6006", "46.203.159.167:6768"}

    asyncio.run(run())


def test_webshare_sticky_uses_rotating_session():
    async def run():
        with (
            patch.object(http_proxy.settings, "SEARCH_PROXY_URL", ""),
            patch.object(http_proxy.settings, "OLX_PROXY_URL", ""),
            patch.object(http_proxy.settings, "WEBSHARE_API_KEY", "token"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_COUNTRY", "UA"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_MODE", "rotate"),
            patch.object(
                http_proxy,
                "_webshare_json",
                new=AsyncMock(return_value={"username": "demo", "password": "secret"}),
            ),
        ):
            url = await http_proxy.resolve_search_proxy_url(sticky=True)
        assert url.startswith("http://demo-ua-")
        assert url.endswith("@p.webshare.io:80")
        assert "-rotate@" not in url
        assert "secret" in url

    asyncio.run(run())


def test_webshare_direct_list_fallback_when_config_missing():
    async def run():
        payload = {
            "results": [
                {
                    "valid": True,
                    "proxy_address": "82.26.221.27",
                    "port": 5368,
                    "username": "demo",
                    "password": "secret",
                }
            ]
        }
        with (
            patch.object(http_proxy.settings, "SEARCH_PROXY_URL", ""),
            patch.object(http_proxy.settings, "OLX_PROXY_URL", ""),
            patch.object(http_proxy.settings, "WEBSHARE_API_KEY", "token"),
            patch.object(http_proxy, "_webshare_rotating_url", new=AsyncMock(return_value=None)),
            patch.object(http_proxy, "_webshare_json", new=AsyncMock(return_value=payload)),
        ):
            url = await http_proxy.resolve_search_proxy_url(sticky=True)
        assert url == "http://demo:secret@82.26.221.27:5368"

    asyncio.run(run())


def test_webshare_rotating_url_uses_country():
    async def run():
        with (
            patch.object(http_proxy.settings, "SEARCH_PROXY_URL", ""),
            patch.object(http_proxy.settings, "OLX_PROXY_URL", ""),
            patch.object(http_proxy.settings, "WEBSHARE_API_KEY", "token"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_COUNTRY", "UA"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_MODE", "rotate"),
            patch.object(
                http_proxy,
                "_webshare_direct_urls",
                new=AsyncMock(return_value=[]),
            ),
            patch.object(
                http_proxy,
                "_webshare_json",
                new=AsyncMock(return_value={"username": "demo", "password": "secret"}),
            ),
        ):
            url = await http_proxy.resolve_search_proxy_url(sticky=False)
        assert url == "http://demo-ua-rotate:secret@p.webshare.io:80"

    asyncio.run(run())


def test_invalidate_sticky_picks_another_list_ip():
    async def run():
        payload = {
            "results": [
                {
                    "valid": True,
                    "proxy_address": "82.23.209.165",
                    "port": 6006,
                    "username": "demo",
                    "password": "secret",
                    "country_code": "UA",
                },
                {
                    "valid": True,
                    "proxy_address": "46.203.159.167",
                    "port": 6768,
                    "username": "demo",
                    "password": "secret",
                    "country_code": "UA",
                },
            ]
        }
        with (
            patch.object(http_proxy.settings, "SEARCH_PROXY_URL", ""),
            patch.object(http_proxy.settings, "OLX_PROXY_URL", ""),
            patch.object(http_proxy.settings, "WEBSHARE_API_KEY", "token"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_COUNTRY", "UA"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_MODE", "direct"),
            patch.object(http_proxy, "_webshare_json", new=AsyncMock(return_value=payload)),
        ):
            first = await http_proxy.resolve_search_proxy_url(sticky=True)
            http_proxy.invalidate_sticky_proxy()
            second = await http_proxy.resolve_search_proxy_url(sticky=True)
        assert first != second
        assert {first.split("@")[1], second.split("@")[1]} == {
            "82.23.209.165:6006",
            "46.203.159.167:6768",
        }


def test_dead_proxy_stays_in_cooldown():
    async def run():
        payload = {
            "results": [
                {
                    "valid": True,
                    "proxy_address": "82.23.209.165",
                    "port": 6006,
                    "username": "demo",
                    "password": "secret",
                    "country_code": "UA",
                },
                {
                    "valid": True,
                    "proxy_address": "46.203.159.167",
                    "port": 6768,
                    "username": "demo",
                    "password": "secret",
                    "country_code": "UA",
                },
            ]
        }
        with (
            patch.object(http_proxy.settings, "SEARCH_PROXY_URL", ""),
            patch.object(http_proxy.settings, "OLX_PROXY_URL", ""),
            patch.object(http_proxy.settings, "WEBSHARE_API_KEY", "token"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_COUNTRY", "UA"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_MODE", "direct"),
            patch.object(http_proxy, "_webshare_json", new=AsyncMock(return_value=payload)),
        ):
            first = await http_proxy.resolve_search_proxy_url(sticky=True)
            http_proxy.invalidate_sticky_proxy()
            second = await http_proxy.resolve_search_proxy_url(sticky=True)
            third = await http_proxy.resolve_search_proxy_url(sticky=True)
        assert first != second
        assert third == second
        assert first in http_proxy._dead_until

    asyncio.run(run())


def test_invalidate_reuses_cached_list():
    async def run():
        fetches = {"n": 0}
        payload = {
            "results": [
                {
                    "valid": True,
                    "proxy_address": "10.0.0.1",
                    "port": 8080,
                    "username": "demo",
                    "password": "secret",
                    "country_code": "UA",
                },
                {
                    "valid": True,
                    "proxy_address": "10.0.0.2",
                    "port": 8080,
                    "username": "demo",
                    "password": "secret",
                    "country_code": "UA",
                },
            ]
        }

        async def fake_json(*_args, **_kwargs):
            fetches["n"] += 1
            return payload

        with (
            patch.object(http_proxy.settings, "SEARCH_PROXY_URL", ""),
            patch.object(http_proxy.settings, "OLX_PROXY_URL", ""),
            patch.object(http_proxy.settings, "WEBSHARE_API_KEY", "token"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_COUNTRY", "UA"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_MODE", "direct"),
            patch.object(http_proxy, "_webshare_json", new=fake_json),
            patch.object(http_proxy, "_webshare_rotating_url", new=AsyncMock(return_value=None)),
        ):
            first = await http_proxy.resolve_search_proxy_url(sticky=True)
            after_first = fetches["n"]
            http_proxy.invalidate_sticky_proxy()
            second = await http_proxy.resolve_search_proxy_url(sticky=True)
        assert first != second
        assert after_first >= 1
        # Список не скидаємо — ротація sticky без повторного Webshare API.
        assert fetches["n"] == after_first

    asyncio.run(run())


def test_auction_proxy_defaults_to_webshare_country():
    async def run():
        payload = {
            "results": [
                {
                    "valid": True,
                    "proxy_address": "5.6.7.8",
                    "port": 8000,
                    "username": "demo",
                    "password": "secret",
                    "country_code": "UA",
                },
            ]
        }
        with (
            patch.object(http_proxy.settings, "SEARCH_PROXY_URL", ""),
            patch.object(http_proxy.settings, "OLX_PROXY_URL", ""),
            patch.object(http_proxy.settings, "AUCTION_PROXY_URL", ""),
            patch.object(http_proxy.settings, "WEBSHARE_API_KEY", "token"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_COUNTRY", "UA"),
            patch.object(http_proxy.settings, "AUCTION_PROXY_COUNTRY", ""),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_MODE", "direct"),
            patch.object(http_proxy, "_webshare_json", new=AsyncMock(return_value=payload)),
        ):
            url = await http_proxy.resolve_auction_proxy_url(sticky=True)
        assert url == "http://demo:secret@5.6.7.8:8000"

    asyncio.run(run())


def test_auction_proxy_slots_keep_separate_sticky():
    async def run():
        payload = {
            "results": [
                {
                    "valid": True,
                    "proxy_address": "1.1.1.1",
                    "port": 1000,
                    "username": "demo",
                    "password": "secret",
                    "country_code": "UA",
                },
                {
                    "valid": True,
                    "proxy_address": "2.2.2.2",
                    "port": 2000,
                    "username": "demo",
                    "password": "secret",
                    "country_code": "UA",
                },
            ]
        }
        with (
            patch.object(http_proxy.settings, "SEARCH_PROXY_URL", ""),
            patch.object(http_proxy.settings, "OLX_PROXY_URL", ""),
            patch.object(http_proxy.settings, "AUCTION_PROXY_URL", ""),
            patch.object(http_proxy.settings, "WEBSHARE_API_KEY", "token"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_COUNTRY", "UA"),
            patch.object(http_proxy.settings, "AUCTION_PROXY_COUNTRY", "UA"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_MODE", "direct"),
            patch.object(http_proxy, "_webshare_json", new=AsyncMock(return_value=payload)),
        ):
            a = await http_proxy.resolve_auction_proxy_url(sticky=True, slot="copart")
            b = await http_proxy.resolve_auction_proxy_url(sticky=True, slot="iaai")
            http_proxy.invalidate_sticky_proxy(country="ua", slot="iaai")
            a2 = await http_proxy.resolve_auction_proxy_url(sticky=True, slot="copart")
        assert a == a2
        assert "ua:copart" in http_proxy._sticky_cache
        assert "ua:iaai" not in http_proxy._sticky_cache

    asyncio.run(run())


def test_invalidate_sticky_creates_new_session():
    async def run():
        with (
            patch.object(http_proxy.settings, "SEARCH_PROXY_URL", ""),
            patch.object(http_proxy.settings, "OLX_PROXY_URL", ""),
            patch.object(http_proxy.settings, "WEBSHARE_API_KEY", "token"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_COUNTRY", "UA"),
            patch.object(http_proxy.settings, "WEBSHARE_PROXY_MODE", "rotate"),
            patch.object(
                http_proxy,
                "_webshare_json",
                new=AsyncMock(return_value={"username": "demo", "password": "secret"}),
            ),
        ):
            first = await http_proxy.resolve_search_proxy_url(sticky=True)
            http_proxy.invalidate_sticky_proxy()
            second = await http_proxy.resolve_search_proxy_url(sticky=True)
        assert first != second
        assert first.startswith("http://demo-ua-")
        assert second.startswith("http://demo-ua-")

    asyncio.run(run())


def test_proxy_tunnel_failure_detects_curl_56():
    assert http_proxy.is_proxy_tunnel_failure(
        "Failed to perform, curl: (56) CONNECT tunnel failed, response 502"
    )
    assert http_proxy.is_proxy_tunnel_failure("проксі HTTP 502")
    assert not http_proxy.is_proxy_tunnel_failure("OLX JSON parse error")


def test_humanize_proxy_error_hides_curl():
    text = http_proxy.humanize_proxy_error(
        "Failed to perform, curl: (56) CONNECT tunnel failed, response 502"
    )
    assert "CONNECT" in text
    assert "curl: (56)" not in text
    assert http_proxy.html_response_blocked(403, "ok")
    assert http_proxy.html_response_blocked(200, "<html>cf-challenge</html>")
    assert not http_proxy.html_response_blocked(200, "<html>Zeekr 001 Київ</html>")


def test_sum_actual_bandwidth_skips_projected():
    used = http_proxy._sum_actual_bandwidth(
        [
            {"is_projected": False, "bandwidth_total": 1000},
            {"is_projected": True, "bandwidth_total": 999999},
            {"is_projected": False, "bandwidth_total": 500},
        ]
    )
    assert used == 1500


def test_active_bandwidth_limit_prefers_active_plan():
    gb = http_proxy._active_bandwidth_limit_gb(
        {
            "results": [
                {"status": "cancelled", "bandwidth_limit": 1},
                {"status": "active", "bandwidth_limit": 3},
            ]
        }
    )
    assert gb == 3.0
