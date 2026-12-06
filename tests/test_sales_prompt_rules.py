import unittest

from app.services.ai.prompts import get_system_prompt, get_objection_handler, get_followup_message


class SalesPromptRulesTests(unittest.TestCase):
    def test_prompt_is_english_only_and_truthful_about_ai_identity(self):
        prompt = get_system_prompt("fa", is_first_reply=False)
        self.assertIn("Reply in clear, natural English only", prompt)
        self.assertIn("never claim to be human", prompt)
        self.assertIn("do not greet again", prompt)

    def test_prompt_uses_only_current_catalog_prices_and_specs(self):
        prompt = get_system_prompt("en")
        self.assertIn("ENTRY LEVEL: $11/month currently", prompt)
        self.assertIn("POWER: $20/month currently", prompt)
        self.assertIn("ELITE: $31/month currently", prompt)
        self.assertIn("ULTRA: $35/month currently", prompt)
        self.assertIn("Cloud Starter: $10/month", prompt)
        self.assertNotIn("Starter: $3/mo", prompt)
        self.assertNotIn("Basic: $7/mo", prompt)

    def test_prompt_answers_direct_question_and_uses_history(self):
        prompt = get_system_prompt("en", direct_sales_question=True)
        self.assertIn("Answer the direct product/price/comparison question now", prompt)
        self.assertIn("Read the conversation context", prompt)
        self.assertIn("Never repeat an earlier answer", prompt)

    def test_payment_and_escalation_boundaries_are_explicit(self):
        prompt = get_system_prompt("en")
        self.assertIn("A price, plan, comparison, or specification question is not purchase consent", prompt)
        self.assertIn("Never invent, transcribe, or expose a wallet address", prompt)
        self.assertIn("unless trusted application state says so", prompt)
        self.assertIn("use the application's human-support handoff", prompt)

    def test_objection_and_followup_templates_are_english(self):
        self.assertIn("without pressure", get_objection_handler("price", "fa"))
        self.assertIn("checking whether you have any questions", get_followup_message("day_1", "fa"))


if __name__ == "__main__":
    unittest.main()
