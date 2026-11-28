"""Webhook setup shared by the Telegram bot services."""

import asyncio
import hashlib

from aiogram.exceptions import TelegramRetryAfter

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

# A token is keyed by a one-way fingerprint, never by its credential value.
_webhook_attempts: dict[str, tuple[str, bool]] = {}


def webhook_secret(purpose: str) -> str:
    """Return a Telegram-compatible secret token without logging any secret."""
    value = f"{settings.SECRET_KEY}:telegram-webhook:{purpose}"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _token_fingerprint(bot) -> str:
    return hashlib.sha256(str(bot.token).encode("utf-8")).hexdigest()


async def ensure_telegram_webhook(
    bot,
    *,
    url: str,
    owner_username: str | None,
    allowed_updates: list[str],
    secret_token: str | None = None,
) -> bool:
    """Verify or set a bot webhook once per token per process boot.

    Existing correct webhooks are left untouched. A retry-after response is
    honored once; a second response is surfaced to the caller.
    """
    fingerprint = _token_fingerprint(bot)
    previous = _webhook_attempts.get(fingerprint)
    if previous:
        previous_url, succeeded = previous
        if previous_url != url:
            logger.error(
                "telegram_webhook_conflict_skipped",
                bot_username=owner_username or "unknown",
                existing_url=previous_url,
                requested_url=url,
            )
            return False
        logger.info(
            "telegram_webhook_setup_skipped_already_handled",
            bot_username=owner_username or "unknown",
            url=url,
            succeeded=succeeded,
        )
        return succeeded

    # Claim the token before the first network call so another setup path in
    # this process can never race it into a second SetWebhook call.
    _webhook_attempts[fingerprint] = (url, False)
    info = await bot.get_webhook_info()
    if info.url == url:
        _webhook_attempts[fingerprint] = (url, True)
        logger.info(
            "telegram_webhook_verified",
            bot_username=owner_username or "unknown",
            url=url,
        )
        return True

    for attempt in range(2):
        try:
            await bot.set_webhook(
                url=url,
                secret_token=secret_token,
                drop_pending_updates=False,
                allowed_updates=allowed_updates,
            )
            _webhook_attempts[fingerprint] = (url, True)
            logger.info(
                "telegram_webhook_set",
                bot_username=owner_username or "unknown",
                url=url,
            )
            return True
        except TelegramRetryAfter as exc:
            if attempt:
                logger.error(
                    "telegram_webhook_retry_exhausted",
                    bot_username=owner_username or "unknown",
                    url=url,
                    retry_after=exc.retry_after,
                )
                raise
            wait_seconds = max(0, float(exc.retry_after))
            logger.warning(
                "telegram_webhook_flood_wait",
                bot_username=owner_username or "unknown",
                url=url,
                retry_after=wait_seconds,
            )
            await asyncio.sleep(wait_seconds)

    return False


def reset_webhook_boot_state() -> None:
    """Reset process-local state for isolated tests."""
    _webhook_attempts.clear()
