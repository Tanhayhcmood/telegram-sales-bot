import re


# Customer-facing support has been explicitly configured for English only.
SUPPORTED_LANGUAGES = {"en": "English"}
DEFAULT_LANGUAGE = "en"


def normalize_language_code(code: str | None) -> str:
    """Use English for all incoming customer messages and stored locales."""
    return DEFAULT_LANGUAGE


async def detect_language(text: str, fallback_language: str | None = None) -> str:
    """Return the configured customer-response language (English)."""
    return DEFAULT_LANGUAGE


def get_language_name(code: str) -> str:
    return "English"
