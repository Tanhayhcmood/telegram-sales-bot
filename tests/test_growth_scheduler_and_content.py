import unittest
from datetime import datetime, timedelta, timezone

from app.services.growth.content import (
    ANGLES,
    _is_english,
    make_challenge_signature,
    select_challenge_angle,
)
from app.services.growth.publishing import _schedule_due


class GrowthScheduleAndContentTests(unittest.TestCase):
    def test_cycle_becomes_due_nine_hours_after_the_saved_start(self):
        started_at = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
        next_round_at = started_at + timedelta(hours=9)

        self.assertFalse(_schedule_due(next_round_at, next_round_at - timedelta(seconds=1)))
        self.assertTrue(_schedule_due(next_round_at, next_round_at))
        self.assertTrue(_schedule_due(next_round_at, next_round_at + timedelta(days=1)))

    def test_recent_angle_signature_is_excluded_before_generation(self):
        first_angle = ANGLES["share_post"][0]
        recent_signature = make_challenge_signature(
            "share_post", first_angle,
            "Share a Linux storage tip with a relevant sysadmin group.",
        )

        selected = select_challenge_angle("share_post", [recent_signature])

        self.assertNotEqual(first_angle, selected)
        self.assertIn(selected, ANGLES["share_post"])

    def test_content_signature_is_short_and_records_the_angle(self):
        signature = make_challenge_signature(
            "invite_friends",
            "a one-to-one recommendation to someone setting up a VPS",
            "Invite a colleague to try a secure remote server for a small project.",
        )

        self.assertLessEqual(len(signature), 240)
        self.assertTrue(signature.startswith("invite_friends|"))

    def test_english_validation_rejects_non_latin_copy(self):
        self.assertTrue(_is_english("A practical server tip for your team, shared in a relevant group."))
        self.assertFalse(_is_english("یک متن فارسی برای آزمون"))
        self.assertFalse(_is_english("Текст на русском языке"))


if __name__ == "__main__":
    unittest.main()
