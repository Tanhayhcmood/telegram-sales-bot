import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.telegram_webhooks import (
    ensure_telegram_webhook,
    reset_webhook_boot_state,
)


class FakeBot:
    def __init__(self, token="test-token", current_url=""):
        self.token = token
        self.current_url = current_url
        self.set_calls = []
        self.fail_first_set = False

    async def get_webhook_info(self):
        return SimpleNamespace(url=self.current_url)

    async def set_webhook(self, **kwargs):
        self.set_calls.append(kwargs)
        if self.fail_first_set and len(self.set_calls) == 1:
            raise FakeRetryAfter()
        self.current_url = kwargs["url"]
        return True


class FakeRetryAfter(Exception):
    retry_after = 3


class TelegramWebhookTests(unittest.TestCase):
    def setUp(self):
        reset_webhook_boot_state()

    def test_existing_correct_webhook_is_not_reset(self):
        bot = FakeBot(current_url="https://example.test/tg-api/public-bot/webhook")

        result = asyncio.run(
            ensure_telegram_webhook(
                bot,
                url=bot.current_url,
                owner_username="sample_bot",
                allowed_updates=["message"],
            )
        )

        self.assertTrue(result)
        self.assertEqual([], bot.set_calls)

    def test_same_token_is_never_assigned_twice_to_different_routes(self):
        bot = FakeBot()

        first = asyncio.run(
            ensure_telegram_webhook(
                bot,
                url="https://example.test/first",
                owner_username="sample_bot",
                allowed_updates=["message"],
            )
        )
        second = asyncio.run(
            ensure_telegram_webhook(
                bot,
                url="https://example.test/second",
                owner_username="sample_bot",
                allowed_updates=["message"],
            )
        )

        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(1, len(bot.set_calls))

    def test_retry_after_waits_then_retries_once(self):
        bot = FakeBot()
        bot.fail_first_set = True

        with (
            patch("app.services.telegram_webhooks.TelegramRetryAfter", FakeRetryAfter),
            patch("app.services.telegram_webhooks.asyncio.sleep", new_callable=unittest.mock.AsyncMock) as sleep,
        ):
            result = asyncio.run(
                ensure_telegram_webhook(
                    bot,
                    url="https://example.test/webhook",
                    owner_username="sample_bot",
                    allowed_updates=["message"],
                )
            )

        self.assertTrue(result)
        self.assertEqual(2, len(bot.set_calls))
        sleep.assert_awaited_once_with(3.0)


if __name__ == "__main__":
    unittest.main()
