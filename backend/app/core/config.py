import os
from pathlib import Path

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[3]
ENV_FILE = ROOT_DIR / ".env"
DEFAULT_SQLITE_PATH = ROOT_DIR / "database" / "autoradar.db"


def resolve_database_url(url: str) -> str:
    prefix = "sqlite+aiosqlite:///"
    if not url.startswith("sqlite"):
        return url

    if url.startswith(prefix):
        raw_path = url[len(prefix) :]
        db_path = Path(raw_path) if raw_path.startswith("/") else ROOT_DIR / raw_path
    else:
        db_path = DEFAULT_SQLITE_PATH

    db_path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite+aiosqlite:///{db_path.resolve()}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE) if ENV_FILE.exists() else None,
        extra="ignore",
    )

    # App
    APP_NAME: str = "Carbit API"
    DEBUG: bool = False
    SECRET_KEY: str = "change-me-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 30  # 30 days

    # Database (Docker: PostgreSQL; локально можна SQLite у database/autoradar.db)
    DATABASE_URL: str = "sqlite+aiosqlite:///database/autoradar.db"
    # Шлях до legacy SQLite для одноразового імпорту при переході на PostgreSQL
    SQLITE_MIGRATE_SOURCE: str = "database/autoradar.db"
    SQLITE_MIGRATE_ENABLED: bool = True
    SQLITE_MIGRATE_FORCE: bool = False

    # KV store (локально: SQLite у database/kv.db, без окремого Redis)
    REDIS_URL: str = "sqlite://database/kv.db"

    # OAuth / Telegram
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URI: str = ""
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_BOT_USERNAME: str = ""
    TELEGRAM_BOT_URL: str = ""
    TELEGRAM_ADMIN_CHAT_ID: str = "585621771"
    # CB-група: логи помилок / системні алерти (не особисті чати адмінів)
    TELEGRAM_ERROR_CHAT_ID: str = "-1005869251653"
    # Моніторинг: хто може /status у боті + доставка бекапів (через кому)
    MONITOR_ADMIN_IDS: str = "1734355788,7119952932"
    MONITOR_CHECK_INTERVAL_SECONDS: int = 120
    MONITOR_DAILY_REPORT_HOUR: int = 22
    # Docker: http://frontend:3000
    FRONTEND_INTERNAL_URL: str = ""

    # OpenAI (голосовий пошук)
    OPENAI_API_KEY: str = ""

    # TurboSMS (підтвердження телефону)
    TURBOSMS_TOKEN: str = ""
    TURBOSMS_SENDER: str = "Carbit"

    # External APIs (reserved for future scrapers)
    AUTO_RIA_API_KEY: str = ""
    # Пакет AUTO.RIA (developers.ria.com/payment): free | 20k | 100k | 500k | 1m | max
    # За замовчуванням — 100k (див. quota_limits.py). Env лише для override.
    AUTO_RIA_QUOTA_PACKAGE: str = "100k"
    # Явні ліміти — лише якщо AUTO_RIA_QUOTA_PACKAGE порожній і потрібен кастом (рідко).
    AUTO_RIA_MONTHLY_QUOTA: int = 0
    AUTO_RIA_HOURLY_QUOTA: int = 0
    # Сповіщати, коли залишилось ≤ N% (через кому), напр. 20,10
    AUTO_RIA_QUOTA_WARN_REMAINING: str = "20,10"
    IMPERIYA_API_KEY: str = ""
    OLX_CLIENT_ID: str = ""
    OLX_CLIENT_SECRET: str = ""
    # curl_cffi impersonate (chrome136) — обходить CloudFront 403 для httpx/system curl
    OLX_IMPERSONATE: str = "chrome136"
    OLX_PROXY_URL: str = ""
    # Webshare (https://dashboard.webshare.io/) — HTML-пошук OLX і AUTO.RIA
    WEBSHARE_API_KEY: str = ""
    WEBSHARE_PROXY_COUNTRY: str = "UA"
    # direct = Proxy List (IP:port), rotate = p.webshare.io rotating endpoint
    WEBSHARE_PROXY_MODE: str = "direct"
    SEARCH_PROXY_URL: str = ""
    # Залишок трафіку Webshare, %: сповіщення в Telegram
    WEBSHARE_BANDWIDTH_WARN_REMAINING: str = "50,20,5"
    # Copart / IAAI: окремий проксі або Webshare (за замовчуванням ті самі UA-ноди)
    AUCTION_PROXY_URL: str = ""
    # Порожньо = WEBSHARE_PROXY_COUNTRY (зазвичай UA). Copart/IAAI з UA IP ок.
    AUCTION_PROXY_COUNTRY: str = ""

    # База ДАІ (baza-gai.com.ua) — VIN / номери
    BAZA_GAI_API_KEY: str = ""
    BAZA_GAI_BASE_URL: str = "https://baza-gai.com.ua"
    # Аукціонна історія VIN через autohelperbot (Playwright)
    VIN_AUCTION_CHECK_ENABLED: bool = True
    VIN_AUCTION_TIMEOUT_SECONDS: float = 45.0

    # CORS
    ALLOWED_ORIGINS: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "https://carbit.info",
        "https://www.carbit.info",
        "https://carbit.telebots.site",
    ]

    # Email (Resend)
    RESEND_API_KEY: str = ""
    EMAIL_FROM: str = "Carbit <info@13vplus.com>"
    FRONTEND_URL: str = "http://localhost:3000"
    PUBLIC_API_BASE: str = ""

    # LiqPay (sandbox_: тестові ключі; бойові — після активації компанії)
    LIQPAY_PUBLIC_KEY: str = ""
    LIQPAY_PRIVATE_KEY: str = ""

    # Admin
    ADMIN_USERNAME: str = "admin"
    ADMIN_PASSWORD: str = "admin123"

    # Internal service-to-service auth (bot → backend)
    INTERNAL_API_SECRET: str = "change-me-internal"

    # Telegram channel parser (Telethon user client)
    TELETHON_API_ID: int = 0
    TELETHON_API_HASH: str = ""
    TELETHON_NUMBER: str = ""
    TELETHON_SESSION_NAME: str = "carbit_parser"
    TELEGRAM_MEDIA_DIR: str = "media"
    TELEGRAM_ENABLED: bool = True
    TELEGRAM_MAX_PHOTOS: int = 1
    TELEGRAM_MEDIA_MAX_WIDTH: int = 1280
    TELEGRAM_MEDIA_JPEG_QUALITY: int = 82

    # Скільки тримаємо оголошення: старші видаляються з БД разом із фото.
    LISTING_MAX_AGE_DAYS: int = 120

    # Резервні копії БД (локально + Telegram адмінам)
    DB_BACKUP_ENABLED: bool = True
    DB_BACKUP_HOUR_KYIV: int = 4
    DB_BACKUP_RETENTION_DAYS: int = 7
    DB_BACKUP_DIR: str = "database/backups"
    # Telegram Bot API: документ до 50 MB — шлемо частинами з запасом
    DB_BACKUP_TELEGRAM_MAX_MB: int = 48
    DB_BACKUP_INCLUDE_KV: bool = True

    # Observability
    SENTRY_DSN: str = ""

    # GeoIP для аналітики відвідувань (опційно: шлях до GeoLite2-Country.mmdb)
    GEOIP_COUNTRY_DB: str = ""

    # Meta Conversions API (Purchase після оплати підписки)
    META_PIXEL_ID: str = "1619297012895746"
    META_CONVERSIONS_ACCESS_TOKEN: str = ""

    @field_validator("AUTO_RIA_QUOTA_PACKAGE", mode="before")
    @classmethod
    def normalize_auto_ria_quota_package(cls, value: object) -> str:
        from app.services.auto_ria.quota_limits import DEFAULT_AUTO_RIA_QUOTA_PACKAGE

        if value is None:
            return DEFAULT_AUTO_RIA_QUOTA_PACKAGE
        text = str(value).strip().lower()
        return text or DEFAULT_AUTO_RIA_QUOTA_PACKAGE

    @field_validator("LIQPAY_PUBLIC_KEY", "LIQPAY_PRIVATE_KEY", mode="before")
    @classmethod
    def strip_liqpay_keys(cls, value: object) -> str:
        if value is None:
            return ""
        text = str(value).strip().strip('"').strip("'")
        return text

    @field_validator("DB_BACKUP_ENABLED", "DB_BACKUP_INCLUDE_KV", mode="before")
    @classmethod
    def parse_backup_bool(cls, value: object) -> bool:
        if isinstance(value, bool):
            return value
        if value is None:
            return False
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    @field_validator("SQLITE_MIGRATE_ENABLED", "SQLITE_MIGRATE_FORCE", mode="before")
    @classmethod
    def parse_bool_flag(cls, value: object) -> bool:
        if isinstance(value, bool):
            return value
        if value is None:
            return False
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    @model_validator(mode="after")
    def resolve_paths(self) -> "Settings":
        if not self.TURBOSMS_TOKEN:
            legacy = os.getenv("turbo_sms_token", "").strip()
            if legacy:
                self.TURBOSMS_TOKEN = legacy
        self.DATABASE_URL = resolve_database_url(self.DATABASE_URL)
        media_path = Path(self.TELEGRAM_MEDIA_DIR)
        if not media_path.is_absolute():
            media_path = ROOT_DIR / media_path
        media_path.mkdir(parents=True, exist_ok=True)
        self.TELEGRAM_MEDIA_DIR = str(media_path.resolve())
        if not self.PUBLIC_API_BASE:
            # Не використовуємо внутрішній Docker URL (http://backend:...) для LiqPay callback.
            backend = os.getenv("BACKEND_URL", "").strip().rstrip("/")
            if backend and "://" in backend and "backend:" not in backend and "localhost" not in backend:
                self.PUBLIC_API_BASE = backend
            else:
                self.PUBLIC_API_BASE = f"{self.FRONTEND_URL.rstrip('/')}/api/v1"
        backup_dir = Path(self.DB_BACKUP_DIR)
        if not backup_dir.is_absolute():
            backup_dir = ROOT_DIR / backup_dir
        backup_dir.mkdir(parents=True, exist_ok=True)
        self.DB_BACKUP_DIR = str(backup_dir.resolve())
        return self


settings = Settings()

# Заявки з кредитного калькулятора (БІЗБАНК + внутрішні копії). Не з .env — лише код.
CREDIT_LEAD_EMAILS: tuple[str, ...] = (
    "Урдей Іван Остапович <Ivan.Urdei@bisbank.com.ua>",
    "tobo99bis24@bisbank.com.ua",
    "zond.agency@gmail.com",
)

# Версія згоди на обробку персональних даних / БКІ (порядок на /personal-data).
PERSONAL_DATA_CONSENT_VERSION = "bisbank-2026-11-19"


def _parse_chat_ids(raw: str) -> list[str]:
    ids = [part.strip() for part in raw.replace(";", ",").split(",") if part.strip()]
    seen: set[str] = set()
    out: list[str] = []
    for chat_id in ids:
        if chat_id not in seen:
            seen.add(chat_id)
            out.append(chat_id)
    return out


def monitor_admin_chat_ids() -> list[str]:
    raw = (settings.MONITOR_ADMIN_IDS or settings.TELEGRAM_ADMIN_CHAT_ID or "").strip()
    return _parse_chat_ids(raw)


def error_log_chat_ids() -> list[str]:
    """Куди слати логи помилок / системні алерти (CB-група)."""
    raw = (settings.TELEGRAM_ERROR_CHAT_ID or "").strip()
    if raw:
        return _parse_chat_ids(raw)
    return monitor_admin_chat_ids()
