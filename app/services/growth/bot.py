import asyncio
import hashlib
import hmac
import os

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Update

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)
_bot: Bot | None = None
_dispatcher: Dispatcher | None = None
_username: str | None = None
_shared_token = False
_polling_task: asyncio.Task | None = None
_shared_with_public = False


def get_growth_bot() -> Bot | None:
    return _bot


def set_shared_runtime(bot: Bot, dispatcher: Dispatcher, username: str | None) -> None:
    global _bot, _dispatcher, _username, _polling_task, _shared_token, _shared_with_public
    _bot = bot
    _dispatcher = dispatcher
    _username = username
    _polling_task = None
    _shared_token = True
    _shared_with_public = True


def uses_shared_token() -> bool:
    return _shared_token


def get_growth_bot_username() -> str | None:
    return _username


def growth_bot_shares_public_token() -> bool:
    from app.services.challenges.public_bot import growth_bot_shares_public_token as shares

    return shares()


def is_shared_with_public() -> bool:
    return _shared_with_public


def _webhook_secret() -> str:
    # Telegram only accepts a restricted character set for secret_token. Derive
    # a stable, valid token from the existing application SECRET_KEY.
    return hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).hexdigest()


def verify_growth_webhook_secret(candidate: str | None) -> bool:
    return bool(candidate) and hmac.compare_digest(candidate, _webhook_secret())


async def setup_growth_bot() -> None:
    global _bot, _dispatcher, _username, _polling_task, _shared_with_public
    growth_token = os.environ.get("GROWTH_BOT_TOKEN", "").strip()
    if not growth_token:
        logger.warning("growth_bot_token_not_set")
        logger.info("bot_startup", bot="growth_bot", username=None, webhook_url=None, shared_token=False)
        return

    if growth_bot_shares_public_token():
        from app.services.challenges.public_bot import (
            get_public_bot,
            get_public_bot_username,
            get_public_dispatcher,
            include_growth_router_for_shared_token,
        )

        shared_bot = get_public_bot()
        shared_dispatcher = get_public_dispatcher()
        if not shared_bot or not shared_dispatcher:
            raise RuntimeError("The shared public bot must initialize before the Growth bot")
        include_growth_router_for_shared_token()
        _bot = shared_bot
        _dispatcher = shared_dispatcher
        _username = get_public_bot_username()
        _shared_with_public = True
        base = os.environ.get("WEBHOOK_BASE_URL") or os.environ.get("RENDER_EXTERNAL_URL")
        url = (
            base.rstrip("/") + "/tg-api/public-bot/webhook"
            if base else None
        )
        logger.info(
            "growth_bot_shared_public_dispatcher",
            bot_username=_username or "unknown",
            webhook_url=url,
            mode="webhook" if url else "polling",
        )
        return

    _bot = Bot(
        token=growth_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    _dispatcher = Dispatcher(storage=MemoryStorage())
    from app.services.growth.public_handlers import router
    _dispatcher.include_router(router)
    me = await _bot.get_me()
    _username = me.username
    base = os.environ.get("WEBHOOK_BASE_URL") or os.environ.get("RENDER_EXTERNAL_URL")
    if base:
        url = base.rstrip("/") + "/tg-api/growth-bot/webhook"
        from app.services.telegram_webhooks import ensure_telegram_webhook

        configured = await ensure_telegram_webhook(
            _bot,
            url=url,
            owner_username=_username,
            secret_token=_webhook_secret(),
            allowed_updates=["message", "chat_member"],
        )
        if not configured:
            raise RuntimeError("Growth bot webhook setup was skipped because its token is already assigned")
        logger.info("bot_startup", bot="growth_bot", username=_username, webhook_url=url, shared_token=False)
        return
    await _bot.delete_webhook(drop_pending_updates=False)
    _polling_task = asyncio.create_task(
        _bot.get_updates() if False else _dispatcher.start_polling(
            _bot, allowed_updates=["message", "chat_member"]
        )
    )
    logger.info("bot_startup", bot="growth_bot", username=_username, webhook_url=None, shared_token=False)


async def process_update(update_data: dict) -> None:
    if _shared_with_public or not _bot or not _dispatcher:
        return
    try:
        update = Update.model_validate(update_data)
        await _dispatcher.feed_update(_bot, update)
    except Exception as exc:
        logger.error("growth_bot_update_processing_failed", error=str(exc)[:240])


async def shutdown_growth_bot() -> None:
    global _polling_task, _bot, _dispatcher, _shared_with_public
    if _polling_task:
        _polling_task.cancel()
        try:
            await _polling_task
        except asyncio.CancelledError:
            pass
        _polling_task = None
    if _bot and not _shared_with_public:
        try:
            await _bot.session.close()
        except Exception as exc:
            logger.error("growth_bot_shutdown_failed", error=str(exc)[:160])
    _bot = None
    _dispatcher = None
    _shared_with_public = False
