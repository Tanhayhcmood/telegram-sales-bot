"""Low-cost, deterministic customer-message classification.

Reply generation remains the single model call for ordinary customer messages.
This classifier is used for lead analytics and must not spend a second model
request before every customer reply.
"""
from __future__ import annotations

import re


_INTENT_TERMS = {
    "complaint": ("complaint", "unhappy", "شكایت", "ناراضی", "مشکل دارم"),
    "support": ("not working", "doesn't work", "login", "password", "پشتیبانی", "کار نمی‌کند", "مشکل فنی"),
    "negotiation": ("discount", "cheaper", " تخفیف", "ارزون", "ارزان", "تخفیف"),
    "comparison": ("compare", "difference", "فرق", "تفاوت", "مقایسه"),
    "sales": ("buy", "purchase", "order", "می‌خرم", "میخوام بخرم", "سفارش"),
}

_USE_CASES = {
    "vps": ("vps", "سرور مجازی"),
    "cloud": ("cloud", "کلود", "ابری"),
    "dedicated": ("dedicated", "اختصاصی", "bare metal"),
}
_CONTEXT_TERMS = (
    "wordpress", "website", "site", "game", "gaming", "bot", "website", "سایت",
    "وبسایت", "گیم", "بازی", "بات", "ربات", "فروشگاه", "ترید", "دیتابیس",
)


def _digits(text: str) -> str:
    return (text or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))


def _default_classification() -> dict:
    return {
        "intent": "inquiry",
        "service_interest": "general",
        "budget_mentioned": False,
        "budget_min": None,
        "budget_max": None,
        "urgency": "low",
        "sentiment": "neutral",
        "purchase_readiness": "exploring",
        "tech_level": "unknown",
        "use_case": None,
        "team_size": None,
        "competitor_mentioned": None,
        "objection_type": "none",
        "language_detected": "en",
        "requires_human": False,
    }


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    return any(term in text for term in terms)


async def classify_message(text: str, language: str = "en") -> dict:
    """Extract conservative lead signals locally without an extra LLM call.

    This is not used to compose a customer reply; the reply model receives the
    customer's actual message and conversation history. Unknown facts stay
    unknown rather than being inferred from plan names or prices.
    """
    normalized = " ".join(_digits(text).casefold().replace("\u200c", " ").split())
    result = _default_classification()
    result["language_detected"] = language or "en"

    for intent, terms in _INTENT_TERMS.items():
        if _contains_any(normalized, terms):
            result["intent"] = intent
            break

    for service, terms in _USE_CASES.items():
        if _contains_any(normalized, terms):
            result["service_interest"] = service
            break

    money_matches = re.findall(r"(?:\$\s*)?(\d+(?:\.\d+)?)\s*(?:usd|dollars?|\$|دلار)", normalized)
    if money_matches:
        amounts = [float(value) for value in money_matches]
        result["budget_mentioned"] = True
        result["budget_min"] = min(amounts)
        result["budget_max"] = max(amounts)

    if _contains_any(normalized, _CONTEXT_TERMS):
        result["use_case"] = normalized[:160]
    if re.search(r"\b(expert|advanced|experienced)\b|حرفه.?ای|متخصص", normalized):
        result["tech_level"] = "expert"
    elif re.search(r"\b(beginner|new to|starting)\b|تازه.?کار|مبتدی", normalized):
        result["tech_level"] = "beginner"

    if _contains_any(normalized, ("buy", "purchase", "ready to pay", "می‌خرم", "میخوام بخرم", "سفارش بدم")):
        result["purchase_readiness"] = "ready_to_buy"
    elif _contains_any(normalized, ("considering", "thinking about", "شاید", "بررسی می‌کنم")):
        result["purchase_readiness"] = "considering"

    if _contains_any(normalized, ("too expensive", "can't afford", "گران", "گرونه", "قیمت بالاست", "ارزون‌تر")):
        result["objection_type"] = "price"
    elif _contains_any(normalized, ("trust", "scam", "اعتماد", "کلاهبرداری")):
        result["objection_type"] = "trust"
    elif _contains_any(normalized, ("when", "urgent", "فوری", "عجله")):
        result["urgency"] = "high"

    return result
