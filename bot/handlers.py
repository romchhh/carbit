import logging
from html import escape

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from backend_api import (
    cancel_subscription,
    deactivate_monitor,
    get_monitor_info,
    get_subscription_status,
    get_system_status,
    init_telegram_login,
    init_telegram_register,
    link_telegram_account,
    list_monitors,
)
from config import settings

logger = logging.getLogger(__name__)
router = Router()

_SOURCE_LABELS = {
    "auto_ria": "AUTO.RIA",
    "olx": "OLX",
    "telegram": "Telegram",
    "imperiya": "Імперія",
    "udrive": "uDrive",
    "car_market": "Car Market",
    "lubeavto": "Любе Авто",
    "reono": "REONO",
    "copart": "Copart",
    "iaai": "IAAI",
}


def _user_meta(message: Message) -> tuple[str, str | None]:
    user = message.from_user
    if not user:
        raise ValueError("Missing sender")
    return str(user.id), user.username


def _format_date(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        return iso[:10]
    except Exception:
        return iso


@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject) -> None:
    if command.args and command.args.startswith("connect_"):
        token = command.args.removeprefix("connect_")
        telegram_id, username = _user_meta(message)
        await _handle_connect(message, token, telegram_id, username)
        return

    if command.args == "login":
        telegram_id, username = _user_meta(message)
        await _handle_login(message, telegram_id, username)
        return

    if command.args == "register":
        telegram_id, username = _user_meta(message)
        await _handle_register(message, telegram_id, username)
        return

    telegram_id, username = _user_meta(message)
    await _handle_register(message, telegram_id, username)


def _is_monitor_admin(telegram_id: str) -> bool:
    return telegram_id in settings.monitor_admin_ids()


@router.message(Command("status"))
async def cmd_admin_status(message: Message) -> None:
    telegram_id, _ = _user_meta(message)
    if not _is_monitor_admin(telegram_id):
        await message.answer("⛔️ Команда доступна лише адміністраторам.")
        return

    result = await get_system_status()
    if not result:
        await message.answer("⚠️ Не вдалося отримати статус систем. Спробуйте пізніше.")
        return
    await message.answer(result.get("text") or "Статус недоступний")


@router.message(Command("subscription", "pidpiska"))
async def cmd_subscription(message: Message) -> None:
    telegram_id, _ = _user_meta(message)
    result = await get_subscription_status(telegram_id)
    if not result:
        await message.answer("⚠️ Не вдалося отримати статус. Спробуйте пізніше.")
        return
    if result.get("error") == "not_registered":
        await message.answer(
            "Акаунт не прив’язаний. Натисніть /start або підключіть Telegram у кабінеті.",
        )
        return
    if result.get("error") == "account_deactivated":
        await message.answer("⚠️ Акаунт деактивовано.")
        return

    plan_name = result.get("plan_name", "—")
    expires = _format_date(result.get("plan_expires_at"))
    if result.get("recurring_active"):
        recurring = "так"
    elif result.get("past_due"):
        recurring = "борг (оплата не пройшла)"
    else:
        recurring = "ні"
    trial = "\n🎁 Trial активний" if result.get("is_trial_active") else ""
    failed = int(result.get("failed_charges") or 0)
    failed_line = f"\n⚠️ Невдалих списань підряд: <b>{failed}</b>" if failed else ""
    billing_url = result.get("billing_url") or f"{settings.FRONTEND_URL}/app/billing"

    markup = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="💳 Керувати підпискою", url=billing_url)]],
    )
    await message.answer(
        f"📋 <b>Підписка Carbit</b>\n\n"
        f"Тариф: <b>{plan_name}</b>\n"
        f"Ліміт моніторингів: <b>{result.get('searches_limit', '—')}</b>\n"
        f"Діє до: <b>{expires}</b>\n"
        f"Автоплатіж: <b>{recurring}</b>"
        f"{trial}{failed_line}\n\n"
        f"Скасувати автоплатіж: /cancel",
        reply_markup=markup,
    )


@router.message(Command("cancel", "unsubscribe", "skasuvaty"))
async def cmd_cancel(message: Message) -> None:
    telegram_id, _ = _user_meta(message)
    result = await cancel_subscription(telegram_id)
    if not result:
        await message.answer("⚠️ Не вдалося скасувати. Спробуйте пізніше або через кабінет.")
        return
    if result.get("error") == "not_registered":
        await message.answer("Акаунт не прив’язаний. Натисніть /start.")
        return
    if result.get("error") == "account_deactivated":
        await message.answer("⚠️ Акаунт деактивовано.")
        return

    billing_url = result.get("billing_url") or f"{settings.FRONTEND_URL}/app/billing"
    markup = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Відкрити кабінет", url=billing_url)]],
    )
    text = result.get("message") or "Готово."
    expires = _format_date(result.get("plan_expires_at"))
    if result.get("already_free"):
        await message.answer(f"ℹ️ {text}", reply_markup=markup)
        return
    extra = f"\nПлатний доступ до: <b>{expires}</b>" if result.get("plan_expires_at") else ""
    await message.answer(f"✅ {text}{extra}", reply_markup=markup)


def _telegram_id_from_callback(callback: CallbackQuery) -> str:
    if not callback.from_user:
        raise ValueError("Missing sender")
    return str(callback.from_user.id)


def _search_id_from_callback(data: str, prefix: str) -> str | None:
    if not data.startswith(prefix):
        return None
    search_id = data[len(prefix) :].strip()
    return search_id or None


def _format_sources(sources: list | None) -> str:
    if not sources:
        return "усі джерела"
    labels = [_SOURCE_LABELS.get(str(s), str(s)) for s in sources[:8]]
    return ", ".join(labels)


def _monitors_list_markup(monitors: list[dict]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for item in monitors[:30]:
        sid = str(item.get("id") or "")
        if not sid:
            continue
        name = str(item.get("search_name") or "Моніторинг")
        prefix = "✅ " if item.get("is_active") else "⏸ "
        label = f"{prefix}{name}"
        if len(label) > 64:
            label = label[:61] + "…"
        rows.append(
            [InlineKeyboardButton(text=label, callback_data=f"mon:v:{sid}")]
        )
    rows.append(
        [InlineKeyboardButton(text="↩️ Закрити", callback_data="mon:close")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _monitor_detail_text(info: dict) -> str:
    name = escape(str(info.get("search_name") or "Моніторинг"))
    active = bool(info.get("is_active"))
    status = "✅ Увімкнено" if active else "⏸ Вимкнено"
    summary = escape(str(info.get("summary") or "—"))
    sources = _format_sources(info.get("sources") if isinstance(info.get("sources"), list) else None)
    new_count = int(info.get("new_count") or 0)
    total_count = int(info.get("total_count") or 0)
    return (
        f"📋 <b>{name}</b>\n"
        f"{status}\n\n"
        f"<b>Фільтри</b>\n{summary}\n\n"
        f"<b>Джерела</b>\n{escape(sources)}\n\n"
        f"Знайдено: <b>{total_count}</b> · нових у стрічці: <b>{new_count}</b>"
    )


def _monitor_detail_markup(search_id: str, *, is_active: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if is_active:
        rows.append(
            [
                InlineKeyboardButton(
                    text="⏸ Вимкнути моніторинг",
                    callback_data=f"mon:ask:{search_id}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="↩️ Назад", callback_data="mon:list")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _safe_edit_or_answer(
    callback: CallbackQuery,
    text: str,
    markup: InlineKeyboardMarkup,
) -> None:
    """Редагуємо текст, якщо це текстове повідомлення; інакше шлемо нове (фото-картка)."""
    try:
        await callback.message.edit_text(text, reply_markup=markup)
    except Exception:
        await callback.message.answer(text, reply_markup=markup)


@router.callback_query(F.data == "mon:list")
async def monitors_list(callback: CallbackQuery) -> None:
    telegram_id = _telegram_id_from_callback(callback)
    data = await list_monitors(telegram_id)
    if not data:
        await callback.answer("Не вдалося завантажити моніторинги", show_alert=True)
        return
    if data.get("error") in ("not_registered", "account_deactivated"):
        await callback.answer("Спочатку підключіть Telegram у кабінеті", show_alert=True)
        return

    monitors = list(data.get("monitors") or [])
    active = int(data.get("active_count") or 0)
    if not monitors:
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Відкрити кабінет",
                        url=data.get("dashboard_url")
                        or f"{settings.FRONTEND_URL.rstrip('/')}/app/monitors",
                    )
                ],
                [InlineKeyboardButton(text="↩️ Закрити", callback_data="mon:close")],
            ]
        )
        await _safe_edit_or_answer(
            callback,
            "📋 <b>Мої моніторинги</b>\n\nПоки немає збережених моніторингів.",
            markup,
        )
        await callback.answer()
        return

    text = (
        f"📋 <b>Мої моніторинги</b>\n\n"
        f"Активних: <b>{active}</b> з {len(monitors)}\n"
        f"Оберіть моніторинг:"
    )
    await _safe_edit_or_answer(callback, text, _monitors_list_markup(monitors))
    await callback.answer()


@router.callback_query(F.data == "mon:close")
async def monitors_close(callback: CallbackQuery) -> None:
    try:
        await callback.message.edit_text("Закрито.")
    except Exception:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("mon:v:"))
async def monitor_view(callback: CallbackQuery) -> None:
    search_id = _search_id_from_callback(callback.data or "", "mon:v:")
    if not search_id:
        await callback.answer("Невірне посилання", show_alert=True)
        return

    telegram_id = _telegram_id_from_callback(callback)
    info = await get_monitor_info(telegram_id, search_id)
    if not info:
        await callback.answer("Не вдалося відкрити моніторинг", show_alert=True)
        return
    if info.get("error") == "not_found":
        await callback.answer("Моніторинг не знайдено", show_alert=True)
        return
    if info.get("error") in ("not_registered", "account_deactivated"):
        await callback.answer("Спочатку підключіть Telegram у кабінеті", show_alert=True)
        return

    is_active = bool(info.get("is_active", True))
    await _safe_edit_or_answer(
        callback,
        _monitor_detail_text(info),
        _monitor_detail_markup(search_id, is_active=is_active),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("mon:ask:"))
async def monitor_disable_ask(callback: CallbackQuery) -> None:
    search_id = _search_id_from_callback(callback.data or "", "mon:ask:")
    if not search_id:
        await callback.answer("Невірне посилання", show_alert=True)
        return

    telegram_id = _telegram_id_from_callback(callback)
    info = await get_monitor_info(telegram_id, search_id)
    if not info:
        await callback.answer("Не вдалося перевірити моніторинг", show_alert=True)
        return
    if info.get("error") == "not_found":
        await callback.answer("Моніторинг не знайдено", show_alert=True)
        return
    if info.get("error") in ("not_registered", "account_deactivated"):
        await callback.answer("Спочатку підключіть Telegram у кабінеті", show_alert=True)
        return

    name = escape(str(info.get("search_name") or "моніторинг"))
    if not info.get("is_active", True):
        await callback.answer("Моніторинг уже вимкнено", show_alert=True)
        return

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Так, вимкнути",
                    callback_data=f"mon:yes:{search_id}",
                )
            ],
            [InlineKeyboardButton(text="↩️ Назад", callback_data=f"mon:v:{search_id}")],
        ]
    )
    await _safe_edit_or_answer(
        callback,
        f"⏸ <b>Вимкнути моніторинг?</b>\n\n"
        f"«{name}» — нові авто більше не надходитимуть у Telegram.\n"
        f"У кабінеті його можна знову увімкнути.",
        markup,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("mon:yes:"))
async def monitor_disable_confirm(callback: CallbackQuery) -> None:
    search_id = _search_id_from_callback(callback.data or "", "mon:yes:")
    if not search_id:
        await callback.answer("Невірне посилання", show_alert=True)
        return

    telegram_id = _telegram_id_from_callback(callback)
    result = await deactivate_monitor(telegram_id, search_id)
    if not result:
        await callback.answer("Помилка сервера", show_alert=True)
        return
    if result.get("error") == "not_found":
        await callback.answer("Моніторинг не знайдено", show_alert=True)
        return
    if result.get("error") in ("not_registered", "account_deactivated"):
        await callback.answer("Акаунт недоступний", show_alert=True)
        return

    message = result.get("message") or "Моніторинг вимкнено."
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📋 Мої моніторинги", callback_data="mon:list")],
            [InlineKeyboardButton(text="↩️ Закрити", callback_data="mon:close")],
        ]
    )
    await _safe_edit_or_answer(callback, f"✅ {escape(str(message))}", markup)
    await callback.answer("Моніторинг вимкнено")


@router.callback_query(F.data.startswith("mon:no:"))
async def monitor_disable_cancel(callback: CallbackQuery) -> None:
    # Старі картки ще можуть мати mon:no — повертаємо до списку.
    search_id = _search_id_from_callback(callback.data or "", "mon:no:")
    if search_id:
        callback.data = f"mon:v:{search_id}"
        await monitor_view(callback)
        return
    await monitors_list(callback)


@router.message()
async def fallback(message: Message) -> None:
    await message.answer(
        "Команди Carbit:\n"
        "/start — увійти / зареєструватись\n"
        "/subscription — статус підписки\n"
        "/cancel — скасувати автоплатіж",
    )


async def _handle_connect(
    message: Message,
    token: str,
    telegram_id: str,
    username: str | None,
) -> None:
    result = await link_telegram_account(token, telegram_id, username, str(message.chat.id))
    if not result:
        await message.answer(
            "⚠️ Не вдалося підключити. Посилання прострочене або вже використане.\n"
            "Згенеруйте нове в кабінеті → Акаунт → Telegram.",
        )
        return

    if result.get("error"):
        errors = {
            "token_expired": "⚠️ Посилання прострочене. Згенеруйте нове в кабінеті.",
            "telegram_taken": "⚠️ Цей Telegram вже прив'язаний до іншого акаунту.",
            "user_not_found": "⚠️ Акаунт не знайдено.",
        }
        await message.answer(errors.get(result["error"], "⚠️ Помилка підключення."))
        return

    await message.answer(
        f"✅ <b>Telegram підключено!</b>\n\n"
        f"Акаунт: {result.get('user_name', '')}\n"
        f"Тепер нові авто з ваших запитів надходитимуть сюди.\n\n"
        f"Команди: /subscription · /cancel\n"
        f"Кабінет → {settings.FRONTEND_URL}/app/dashboard",
    )


async def _handle_login(message: Message, telegram_id: str, username: str | None) -> None:
    result = await init_telegram_login(telegram_id, username, str(message.chat.id))
    if not result:
        await message.answer("⚠️ Не вдалося підключитись до сервера. Спробуйте пізніше.")
        return

    if result.get("error") == "not_registered":
        await _handle_register(message, telegram_id, username)
        return

    if result.get("error") == "account_deactivated":
        await message.answer("⚠️ Акаунт деактивовано. Зверніться до підтримки.")
        return

    login_url = result.get("login_url", "")
    markup = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🔐 Увійти в кабінет", url=login_url)]],
    )
    await message.answer(
        f"Привіт, <b>{result.get('user_name', '')}</b>!\n\n"
        "Натисніть кнопку нижче, щоб увійти в Carbit.\n"
        "Підписка: /subscription · скасувати: /cancel",
        reply_markup=markup,
    )


async def _handle_register(message: Message, telegram_id: str, username: str | None) -> None:
    user = message.from_user
    display_name = (
        (user.full_name if user and user.full_name else None)
        or (f"@{username}" if username else None)
        or "Користувач"
    )
    result = await init_telegram_register(
        telegram_id, username, str(message.chat.id), display_name
    )
    if not result:
        await message.answer("⚠️ Не вдалося підключитись до сервера. Спробуйте пізніше.")
        return

    if result.get("error") == "account_deactivated":
        await message.answer("⚠️ Акаунт деактивовано. Зверніться до підтримки.")
        return

    if result.get("already_registered"):
        login_url = result.get("login_url", "")
        markup = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="🔐 Увійти в кабінет", url=login_url)]],
        )
        await message.answer(
            f"Привіт, <b>{result.get('user_name', display_name)}</b>!\n\n"
            "У вас уже є акаунт. Натисніть кнопку, щоб увійти в кабінет.\n"
            "Підписка: /subscription · скасувати: /cancel",
            reply_markup=markup,
        )
        return

    register_url = result.get("register_url", "")
    markup = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🚀 Відкрити кабінет", url=register_url)]],
    )
    await message.answer(
        f"👋 <b>Реєстрація в Carbit</b>\n\n"
        f"Привіт, <b>{result.get('user_name', display_name)}</b>!\n\n"
        "Натисніть кнопку нижче, щоб відкрити кабінет і завершити реєстрацію.",
        reply_markup=markup,
    )
