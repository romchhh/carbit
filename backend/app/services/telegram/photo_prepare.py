"""Підготовка фото для Telegram Bot API (JPEG/PNG/WEBP; не AVIF)."""

from __future__ import annotations

import io
import logging
import tempfile
from pathlib import Path

import httpx
from PIL import Image

logger = logging.getLogger(__name__)

_AVIF_REGISTERED = False


def _ensure_avif_opener() -> bool:
    global _AVIF_REGISTERED
    if _AVIF_REGISTERED:
        return True
    try:
        from pillow_heif import register_avif_opener

        register_avif_opener()
        _AVIF_REGISTERED = True
        return True
    except Exception:
        logger.warning("pillow-heif AVIF opener unavailable", exc_info=True)
        return False


def telegram_rejects_remote_url(url: str | None) -> bool:
    """Telegram sendPhoto по URL не приймає AVIF/HEIC — лише JPEG/PNG/GIF/WEBP."""
    if not url:
        return True
    path = url.split("?", 1)[0].lower()
    return path.endswith((".avif", ".heic", ".heif"))


def _looks_like_avif(raw: bytes) -> bool:
    head = raw[:64]
    return b"ftypavif" in head or b"ftypavis" in head or b"ftypmif1" in head


def bytes_to_jpeg_tempfile(raw: bytes) -> Path | None:
    try:
        if _looks_like_avif(raw):
            _ensure_avif_opener()
        img = Image.open(io.BytesIO(raw))
        img.load()
        if img.mode != "RGB":
            img = img.convert("RGB")
        tmp = tempfile.NamedTemporaryFile(prefix="tg_photo_", suffix=".jpg", delete=False)
        try:
            img.save(tmp, format="JPEG", quality=85, optimize=True)
            tmp.flush()
        finally:
            tmp.close()
        return Path(tmp.name)
    except Exception:
        # Повтор з AVIF-opener, якщо перший open впав на невідомому контейнері.
        if not _AVIF_REGISTERED and _ensure_avif_opener():
            try:
                img = Image.open(io.BytesIO(raw))
                img.load()
                if img.mode != "RGB":
                    img = img.convert("RGB")
                tmp = tempfile.NamedTemporaryFile(prefix="tg_photo_", suffix=".jpg", delete=False)
                try:
                    img.save(tmp, format="JPEG", quality=85, optimize=True)
                    tmp.flush()
                finally:
                    tmp.close()
                return Path(tmp.name)
            except Exception:
                logger.warning("Failed to convert image bytes to JPEG", exc_info=True)
                return None
        logger.warning("Failed to convert image bytes to JPEG", exc_info=True)
        return None


async def download_remote_photo_as_jpeg(url: str, *, timeout: float = 20.0) -> Path | None:
    """Завантажує remote URL і повертає тимчасовий JPEG для sendPhoto multipart."""
    if not url or not url.startswith(("http://", "https://")):
        return None
    if telegram_rejects_remote_url(url):
        _ensure_avif_opener()
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        "Referer": "https://imperiya-auto.com.ua/",
    }
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers=headers) as client:
            response = await client.get(url)
            if response.status_code >= 400:
                logger.warning("Remote photo HTTP %s for %s", response.status_code, url)
                return None
            content_type = (response.headers.get("content-type") or "").lower()
            if content_type and "image" not in content_type and "octet-stream" not in content_type:
                logger.warning("Remote photo unexpected type %s for %s", content_type, url)
                return None
            return bytes_to_jpeg_tempfile(response.content)
    except Exception:
        logger.warning("Remote photo download failed for %s", url, exc_info=True)
        return None
