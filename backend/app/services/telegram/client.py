import asyncio
import html
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from app.core.config import settings
from app.core.timezone import as_kyiv, format_time_ago
from app.services.telegram.media_urls import (
    is_public_http_url,
    resolve_listing_image_url,
    telegram_media_local_path,
)

logger = logging.getLogger(__name__)

SOURCE_LABELS = {
    "auto_ria": "AUTO.RIA",
    "olx": "OLX",
    "telegram": "Telegram",
    "imperiya": "Імперія Авто",
    "copart": "Copart",
    "iaai": "IAAI",
}


def _published_caption_line(listing: dict) -> str | None:
    raw = listing.get("published_at")
    if not raw:
        return None
    if isinstance(raw, datetime):
        dt = raw
    else:
        try:
            dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            return None
    ago = format_time_ago(as_kyiv(dt))
    return f"🕐 Опубліковано {ago}" if ago else None


def _valid_photo_url(url: str | None) -> str | None:
    if not url or not isinstance(url, str):
        return None
    normalized = url.strip()
    if not is_public_http_url(normalized):
        return None
    lowered = normalized.lower()
    if "no_thumbnail" in lowered or "/app/static/" in lowered:
        return None
    return normalized


class TelegramRateLimit(RuntimeError):
    """Бот уперся в ліміт Telegram. Поточну пачку треба зупинити, а не палити решту авто."""

    def __init__(self, retry_after: float):
        self.retry_after = retry_after
        super().__init__(f"telegram rate limit, retry after {retry_after:.0f}s")


class TelegramPermanentError(RuntimeError):
    """Чат недоступний: користувач заблокував бота або чату більше немає."""

    def __init__(self, description: str):
        self.description = description
        super().__init__(description)


class TelegramTransientError(RuntimeError):
    """Мережа або Telegram тимчасово не відповіли. Авто лишається в черзі."""


_PERMANENT_CHAT_MARKERS = (
    "bot was blocked by the user",
    "user is deactivated",
    "chat not found",
    "peer_id_invalid",
    "bot can't initiate conversation",
    "bot was kicked",
    "have no rights to send",
    "group chat was upgraded to a supergroup",
)


def telegram_failure_is_permanent(description: str) -> bool:
    text = (description or "").lower()
    return any(marker in text for marker in _PERMANENT_CHAT_MARKERS)


def telegram_button_url(url: object) -> str | None:
    """Telegram відхиляє всю картку, якщо в кнопці невалідний URL."""
    if not isinstance(url, str):
        return None
    cleaned = url.strip()
    if cleaned.startswith("https://") or cleaned.startswith("http://"):
        return cleaned
    return None


class TelegramClient:
    def __init__(self, token: str | None = None):
        self.token = token or settings.TELEGRAM_BOT_TOKEN
        self.base = f"https://api.telegram.org/bot{self.token}"
        self.last_failure: str | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    async def _post_with_retry(self, client: httpx.AsyncClient, method: str, **kwargs: Any) -> httpx.Response:
        """Після 429 чекаємо retry_after. Якщо ліміт лишився — зупиняємо пачку."""
        res = await client.post(f"{self.base}/{method}", **kwargs)
        wait = 1.0
        for _ in range(2):
            if res.status_code != 429:
                return res
            try:
                wait = float(res.json().get("parameters", {}).get("retry_after", 1))
            except (TypeError, ValueError, json.JSONDecodeError):
                wait = 1.0
            wait = min(max(wait, 1.0), 40.0)
            logger.warning("Telegram 429 on %s, retry in %.1fs", method, wait)
            await asyncio.sleep(wait)
            res = await client.post(f"{self.base}/{method}", **kwargs)
        if res.status_code == 429:
            raise TelegramRateLimit(wait)
        return res

    def _note_http_failure(self, status: int, description: str) -> None:
        if telegram_failure_is_permanent(description):
            self.last_failure = "permanent"
            raise TelegramPermanentError(description)
        self.last_failure = "transient" if status >= 500 or status == 0 else "rejected"

    async def _call(self, method: str, payload: dict) -> dict | None:
        if not self.enabled:
            logger.warning("Telegram bot token not configured")
            self.last_failure = "transient"
            return None
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                res = await self._post_with_retry(client, method, json=payload)
        except httpx.HTTPError as exc:
            logger.warning("Telegram API %s network error: %s", method, exc)
            self.last_failure = "transient"
            return None
        from app.services.admin.api_usage import record_api_request

        await record_api_request("telegram_bot", method, success=res.status_code < 400)
        if res.status_code >= 400:
            description = res.text
            try:
                description = str(res.json().get("description") or res.text)
            except (TypeError, ValueError, json.JSONDecodeError):
                description = res.text
            logger.error("Telegram API %s: %s", method, description)
            self._note_http_failure(res.status_code, description)
            return None
        self.last_failure = None
        return res.json()

    async def _call_multipart(
        self,
        method: str,
        data: dict[str, Any],
        files: dict[str, tuple],
        *,
        timeout: float = 30.0,
    ) -> dict | None:
        if not self.enabled:
            logger.warning("Telegram bot token not configured")
            self.last_failure = "transient"
            return None
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                res = await self._post_with_retry(client, method, data=data, files=files)
        except httpx.HTTPError as exc:
            logger.warning("Telegram API %s network error: %s", method, exc)
            self.last_failure = "transient"
            return None
        from app.services.admin.api_usage import record_api_request

        await record_api_request("telegram_bot", method, success=res.status_code < 400)
        if res.status_code >= 400:
            description = res.text
            try:
                description = str(res.json().get("description") or res.text)
            except (TypeError, ValueError, json.JSONDecodeError):
                description = res.text
            logger.error("Telegram API %s (multipart): %s", method, description)
            self._note_http_failure(res.status_code, description)
            return None
        self.last_failure = None
        return res.json()

    async def send_message(
        self,
        chat_id: str | int,
        text: str,
        reply_markup: dict | None = None,
        parse_mode: str = "HTML",
    ) -> dict | None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text[:4096],
            "parse_mode": parse_mode,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return await self._call("sendMessage", payload)

    async def send_photo(
        self,
        chat_id: str | int,
        photo_url: str,
        caption: str,
        reply_markup: dict | None = None,
        parse_mode: str = "HTML",
    ) -> dict | None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "photo": photo_url,
            "caption": caption[:1024],
            "parse_mode": parse_mode,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        result = await self._call("sendPhoto", payload)
        if result and result.get("ok"):
            return result
        return None

    async def send_photo_file(
        self,
        chat_id: str | int,
        file_path: Path,
        caption: str,
        reply_markup: dict | None = None,
        parse_mode: str = "HTML",
    ) -> dict | None:
        data: dict[str, Any] = {
            "chat_id": str(chat_id),
            "caption": caption[:1024],
            "parse_mode": parse_mode,
        }
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)

        with file_path.open("rb") as handle:
            result = await self._call_multipart(
                "sendPhoto",
                data,
                {"photo": (file_path.name, handle, "image/jpeg")},
            )
        if result and result.get("ok"):
            return result
        return None

    async def send_document(
        self,
        chat_id: str | int,
        file_path: Path,
        *,
        caption: str = "",
        filename: str | None = None,
        parse_mode: str = "HTML",
    ) -> bool:
        if not file_path.is_file():
            logger.error("send_document: file not found %s", file_path)
            return False
        data: dict[str, Any] = {"chat_id": str(chat_id)}
        if caption:
            data["caption"] = caption[:1024]
            data["parse_mode"] = parse_mode
        name = filename or file_path.name
        size_mb = file_path.stat().st_size / (1024 * 1024)
        upload_timeout = max(120.0, min(900.0, 60.0 + size_mb * 8.0))
        with file_path.open("rb") as handle:
            result = await self._call_multipart(
                "sendDocument",
                data,
                {"document": (name, handle, "application/gzip")},
                timeout=upload_timeout,
            )
        return bool(result and result.get("ok"))

    async def send_listing_card(
        self,
        chat_id: str | int,
        listing: dict,
        search_name: str,
        *,
        search_id: str | None = None,
        listing_id: str | None = None,
        alert_line: str | None = None,
        alert_emoji: str = "📉",
        primary_button_text: str | None = None,
        primary_url: str | None = None,
        secondary_source_label: str | None = None,
    ) -> dict | None:
        source = listing.get("source", "")
        source_label = listing.get("source_label") or SOURCE_LABELS.get(source, source)
        is_auction = source in {"copart", "iaai"}
        if listing.get("display_price"):
            price_line = str(listing["display_price"])
        else:
            from app.services.currency import format_display_price

            price_line = format_display_price(
                listing.get("price"),
                listing.get("currency"),
                listing.get("preferred_currency") or "USD",
            )

        published_line = _published_caption_line(listing)
        title_emoji = alert_emoji if alert_line else "🚗"
        is_new_dealer_car = bool(listing_id and listing_id.startswith("new_auto_ria_"))
        title_text = str(listing.get("title", "Авто"))
        if is_new_dealer_car:
            title_text = f"🆕 НОВИЙ · {title_text}"

        lines = [
            f"{title_emoji} <b>{html.escape(title_text)}</b>",
        ]
        if alert_line:
            lines.append(html.escape(alert_line))
        lines.append("")

        year = listing.get("year")
        try:
            year_n = int(year) if year is not None else 0
        except (TypeError, ValueError):
            year_n = 0
        mileage = listing.get("mileage")
        try:
            mileage_n = int(mileage) if mileage is not None else 0
        except (TypeError, ValueError):
            mileage_n = 0

        meta_bits: list[str] = []
        if year_n > 0:
            meta_bits.append(f"📅 {year_n}")
        if mileage_n > 0:
            meta_bits.append(f"🛣 {mileage_n:,} км".replace(",", " "))
        if meta_bits:
            lines.append("  ·  ".join(meta_bits))

        fuel = str(listing.get("fuel") or "").strip()
        transmission = str(listing.get("transmission") or "").strip()
        drivetrain_bits: list[str] = []
        if fuel and fuel not in ("—", "-", "?"):
            drivetrain_bits.append(f"⛽ {html.escape(fuel)}")
        if transmission and transmission not in ("—", "-", "?"):
            drivetrain_bits.append(f"⚙️ {html.escape(transmission)}")
        if drivetrain_bits:
            lines.append("  ·  ".join(drivetrain_bits))

        region = str(listing.get("region") or "").strip()
        if region and region not in ("—", "-", "?"):
            lines.append(f"📍 {html.escape(region)}")

        if price_line:
            lines.append(f"💰 <b>{html.escape(price_line)}</b>")
        if source_label:
            lines.append(f"📡 {html.escape(source_label)}")
        if published_line:
            lines.append(published_line)
        lines.extend(["", f"🔍 <i>{html.escape(search_name)}</i>"])

        description = (listing.get("description") or "").strip()
        if description:
            short = description[:280] + ("…" if len(description) > 280 else "")
            lines.extend(["", html.escape(short)])

        caption = "\n".join(lines)

        app_listing_url = f"{settings.FRONTEND_URL.rstrip('/')}/app/listing/{listing_id}" if listing_id else listing.get("url")
        filters_url = (
            f"{settings.FRONTEND_URL.rstrip('/')}/app/results?search={search_id}"
            if search_id
            else f"{settings.FRONTEND_URL.rstrip('/')}/app/search"
        )

        auction_lot_url = telegram_button_url(primary_url or (listing.get("url") if is_auction else None))
        view_url = (
            auction_lot_url
            if (primary_url or is_auction)
            else (
                telegram_button_url(app_listing_url)
                or telegram_button_url(listing.get("url"))
                or telegram_button_url(settings.FRONTEND_URL)
            )
        )
        if not view_url:
            view_url = (
                telegram_button_url(app_listing_url)
                or telegram_button_url(listing.get("url"))
                or telegram_button_url(settings.FRONTEND_URL)
            )
        filters_button_url = telegram_button_url(filters_url)
        keyboard: list[list[dict[str, str]]] = []
        primary_text = primary_button_text or (
            "🔗 Відкрити торги" if is_auction else "🌐 Переглянути"
        )
        if view_url:
            keyboard.append([{"text": primary_text, "url": view_url}])
        second: list[dict[str, str]] = []
        if filters_button_url:
            second.append({"text": "⚙️ Налаштувати фільтри", "url": filters_button_url})
        if is_auction and listing_id:
            carbit_url = telegram_button_url(app_listing_url)
            if carbit_url:
                second.append({"text": secondary_source_label or "У Carbit", "url": carbit_url})
        # Замість «Джерело» — керування моніторингами прямо в боті.
        second.append({"text": "📋 Мої моніторинги", "callback_data": "mon:list"})
        if second:
            keyboard.append(second)
        if search_id:
            callback = f"mon:ask:{search_id}"
            if len(callback.encode("utf-8")) <= 64:
                keyboard.append(
                    [
                        {
                            "text": "⏸ Відключити моніторинг",
                            "callback_data": callback,
                        }
                    ]
                )
        markup = {"inline_keyboard": keyboard} if keyboard else None

        images = listing.get("images") or []
        raw_image = images[0] if images else listing.get("photo_url")
        local_path = telegram_media_local_path(str(raw_image) if raw_image else None)
        public_url = _valid_photo_url(resolve_listing_image_url(str(raw_image) if raw_image else None))

        from app.services.telegram.photo_prepare import (
            download_remote_photo_as_jpeg,
            telegram_rejects_remote_url,
        )

        prepared: Path | None = None
        try:
            # AVIF (Імперія тощо) — Telegram sendPhoto по URL відхиляє → JPEG multipart.
            if public_url and not telegram_rejects_remote_url(public_url):
                result = await self.send_photo(chat_id, public_url, caption, reply_markup=markup)
                if result:
                    return result
                logger.warning("Telegram sendPhoto by URL failed, trying file: %s", public_url)

            if local_path:
                result = await self.send_photo_file(chat_id, local_path, caption, reply_markup=markup)
                if result:
                    return result
                logger.warning("Telegram sendPhoto by file failed: %s", local_path)

            if public_url:
                prepared = await download_remote_photo_as_jpeg(public_url)
                if prepared:
                    result = await self.send_photo_file(
                        chat_id, prepared, caption, reply_markup=markup
                    )
                    if result:
                        return result
                    logger.warning("Telegram sendPhoto prepared JPEG failed: %s", public_url)

            result = await self.send_message(chat_id, caption, reply_markup=markup)
            if result or markup is None:
                return result
            logger.warning("Telegram sendMessage with buttons failed, retrying plain text")
            return await self.send_message(chat_id, caption)
        finally:
            if prepared is not None:
                try:
                    prepared.unlink(missing_ok=True)
                except Exception:
                    pass

    async def get_user_profile_photo_path(self, user_id: str | int) -> str | None:
        data = await self._call("getUserProfilePhotos", {"user_id": int(user_id), "limit": 1})
        if not data or not data.get("ok"):
            return None
        photos = data.get("result", {}).get("photos", [])
        if not photos:
            return None
        file_id = photos[0][-1]["file_id"]
        file_data = await self._call("getFile", {"file_id": file_id})
        if not file_data or not file_data.get("ok"):
            return None
        return file_data["result"]["file_path"]

    async def get_file_bytes(self, file_path: str) -> bytes | None:
        if not self.enabled:
            return None
        url = f"https://api.telegram.org/file/bot{self.token}/{file_path}"
        async with httpx.AsyncClient(timeout=15) as client:
            res = await client.get(url)
            if res.status_code >= 400:
                logger.error("Telegram file download failed: %s", res.text)
                return None
            return res.content


telegram_client = TelegramClient()
