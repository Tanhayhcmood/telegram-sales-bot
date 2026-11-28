import asyncio
import unittest
from unittest.mock import patch

from app.services.growth.publishing import (
    _edit_caption_if_changed,
    _render_matches,
)


class FakeMessageIsNotModified(Exception):
    pass


class FakeBot:
    def __init__(self):
        self.edit_calls = 0

    async def edit_message_caption(self, **kwargs):
        self.edit_calls += 1
        raise FakeMessageIsNotModified("Bad Request: message is not modified")


class GrowthPublishingEditTests(unittest.TestCase):
    def test_caption_and_markup_snapshot_must_both_match(self):
        markup = {"inline_keyboard": []}

        self.assertTrue(_render_matches("same", markup, "same", markup))
        self.assertFalse(_render_matches("changed", markup, "same", markup))
        self.assertFalse(_render_matches("same", None, "same", markup))

    def test_identical_caption_and_markup_skip_telegram_edit(self):
        bot = FakeBot()

        asyncio.run(
            _edit_caption_if_changed(
                bot,
                channel_id="@channel",
                message_id=42,
                caption="same caption",
                markup=None,
                previous_caption="same caption",
                previous_markup=None,
            )
        )

        self.assertEqual(0, bot.edit_calls)

    def test_telegram_message_not_modified_is_treated_as_noop(self):
        bot = FakeBot()

        with patch(
            "app.services.growth.publishing.TelegramBadRequest",
            FakeMessageIsNotModified,
        ):
            asyncio.run(
                _edit_caption_if_changed(
                    bot,
                    channel_id="@channel",
                    message_id=42,
                    caption="new caption",
                    markup=None,
                    previous_caption="old caption",
                    previous_markup=None,
                )
            )

        self.assertEqual(1, bot.edit_calls)


if __name__ == "__main__":
    unittest.main()
