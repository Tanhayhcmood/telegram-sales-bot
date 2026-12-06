import unittest

from app.services.sales.direct_questions import (
    get_direct_sales_reply,
    get_discount_reply,
    get_free_server_reply,
    has_customer_context_hint,
)
from app.services.sales.recommender import get_all_plans_summary


class DirectSalesQuestionsTests(unittest.TestCase):
    HISTORY_AFTER_ENTRY = [
        {"role": "user", "content": "I need a light personal VPS"},
        {"role": "assistant", "content": "ENTRY LEVEL is a good starting option."},
    ]

    def test_exact_plan_price_uses_published_catalog(self):
        reply = get_direct_sales_reply("What is the price of ULTRA?", [], "en")
        self.assertIn("$35/month", reply)
        self.assertIn("$38/month", reply)
        self.assertNotIn("$100/month", reply)

    def test_all_vps_prices_match_recommender_catalog(self):
        summary = get_all_plans_summary()["vps"]
        self.assertEqual(
            [(plan["name"], plan["price"]) for plan in summary],
            [("ENTRY LEVEL", 11), ("POWER", 20), ("ELITE", 31), ("ULTRA", 35)],
        )
        for name, price in (("ENTRY LEVEL", 11), ("POWER", 20), ("ELITE", 31), ("ULTRA", 35)):
            reply = get_direct_sales_reply(f"How much is {name}?", [], "en")
            self.assertIn(f"${price}/month", reply)

    def test_next_tier_uses_conversation_context(self):
        reply = get_direct_sales_reply("What is the next tier?", self.HISTORY_AFTER_ENTRY, "en")
        self.assertIn("POWER", reply)
        self.assertIn("$20/month", reply)

    def test_budget_and_use_case_are_not_mistaken_for_unknown_questions(self):
        reply = get_direct_sales_reply("I need a VPS for a website", [], "en")
        self.assertIn("ENTRY LEVEL", reply)
        self.assertIn("$11/month", reply)
        self.assertTrue(has_customer_context_hint("Run a bot for 50 users"))

    def test_discount_answer_is_catalog_backed_and_plan_specific(self):
        reply = get_discount_reply("How much do I save on POWER?", [], "en")
        self.assertIn("$28/month", reply)
        self.assertIn("$20/month", reply)
        self.assertIn("$8 per month", reply)

    def test_free_private_server_request_explains_policy_and_accurate_catalog(self):
        reply = get_free_server_reply("Do you offer a free private VPS?", "en")
        self.assertIn("We do not provide private VPS servers for free", reply)
        self.assertIn("$11/month", reply)
        self.assertIn("$35/month", reply)

    def test_non_catalog_question_is_left_to_conversation_model(self):
        self.assertIsNone(get_direct_sales_reply("Can I run a custom Linux kernel?", [], "en"))


if __name__ == "__main__":
    unittest.main()
