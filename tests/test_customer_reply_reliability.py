import sys
import unittest
from types import ModuleType
from unittest.mock import AsyncMock, patch

from app.services.userbot.outbound_guard import (
    claim_ai_reply_slot,
    claim_customer_message,
    complete_customer_message,
    release_customer_message,
)


class _MemoryRedis:
    def __init__(self):
        self.values = {}
        self.expirations = {}

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.values:
            return None
        self.values[key] = value
        if ex is not None:
            self.expirations[key] = ex
        return True

    async def incr(self, key):
        self.values[key] = int(self.values.get(key, 0)) + 1
        return self.values[key]

    async def expire(self, key, seconds):
        self.expirations[key] = seconds
        return key in self.values

    async def delete(self, key):
        self.values.pop(key, None)
        self.expirations.pop(key, None)
        return 1


class CustomerReplyReliabilityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.redis = _MemoryRedis()
        redis_module = ModuleType("app.cache.redis_client")
        redis_module.get_redis = AsyncMock(return_value=self.redis)
        self.redis_patch = patch.dict(
            sys.modules,
            {"app.cache.redis_client": redis_module},
        )
        self.redis_patch.start()
        self.addCleanup(self.redis_patch.stop)

    async def test_duplicate_telegram_update_is_claimed_only_once(self):
        first = await claim_customer_message("account-a", 123, 456)
        duplicate = await claim_customer_message("account-a", 123, 456)
        distinct_message = await claim_customer_message("account-a", 123, 457)

        self.assertTrue(first)
        self.assertFalse(duplicate)
        self.assertTrue(distinct_message)
        self.assertEqual(
            self.redis.expirations["security:customer-message:account-a:123:456"],
            5 * 60,
        )

    async def test_rapid_distinct_customer_messages_are_not_dropped_by_cooldown(self):
        first = await claim_ai_reply_slot(123)
        second = await claim_ai_reply_slot(123)

        self.assertTrue(first)
        self.assertTrue(second)

    async def test_successful_processing_keeps_update_deduplicated(self):
        await claim_customer_message("account-a", 123, 456)
        await complete_customer_message("account-a", 123, 456)

        self.assertEqual(
            self.redis.expirations["security:customer-message:account-a:123:456"],
            24 * 60 * 60,
        )
        self.assertFalse(await claim_customer_message("account-a", 123, 456))

    async def test_failed_processing_releases_update_for_retry(self):
        await claim_customer_message("account-a", 123, 456)
        await release_customer_message("account-a", 123, 456)

        self.assertTrue(await claim_customer_message("account-a", 123, 456))

    async def test_hourly_ai_reply_cap_remains_in_place(self):
        results = [await claim_ai_reply_slot(123) for _ in range(31)]

        self.assertEqual(sum(results), 30)
        self.assertFalse(results[-1])


if __name__ == "__main__":
    unittest.main()
