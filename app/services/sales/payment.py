"""Deterministic cryptocurrency payment responses.

Wallet addresses are loaded only from wallets.json. Customer text and model
output are never used as wallet data.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

from app.services.sales.quick_support import is_delivery_question


_CONFIG_PATH = Path(__file__).with_name("wallets.json")
with _CONFIG_PATH.open("r", encoding="utf-8") as _wallet_file:
    _WALLET_CONFIG = json.load(_wallet_file)

_WALLETS = _WALLET_CONFIG.get("currencies", [])
_REQUIRED_METHODS = {
    "BTC", "ETH", "USDT_TRC20", "USDT_ERC20", "USDT_BEP20",
    "BNB", "SOL", "XRP", "TRX",
}
_WALLETS_BY_KEY = {item["key"]: item for item in _WALLETS}
if set(_WALLETS_BY_KEY) != _REQUIRED_METHODS or any(
    not _WALLETS_BY_KEY[key].get("address", "").strip()
    for key in _REQUIRED_METHODS
):
    raise RuntimeError("wallets.json must contain every supported receiving address")

PAYMENT_ADDRESSES = {key: item["address"] for key, item in _WALLETS_BY_KEY.items()}
SUPPORTED_ASSETS = ("BTC", "ETH", "USDT", "BNB", "SOL", "XRP", "TRX")
SUPPORTED_ASSETS_FA = "BTC • ETH • USDT • BNB • SOL • XRP • TRX"
_SUPPORTED_LIST_FA = f"ارزهای پشتیبانی‌شده: {SUPPORTED_ASSETS_FA}"
_SUPPORTED_LIST_EN = "Supported currencies: BTC • ETH • USDT • BNB • SOL • XRP • TRX"
_SEPARATOR = "━━━━━━━━━━━━━━━"
_TELEGRAM_MESSAGE_LIMIT = 4096

_HEADER_FA = (
    "✅ ما پرداخت با این ارزهای دیجیتال را قبول می‌کنیم:\n"
    "BTC • ETH • USDT • BNB • SOL • XRP • TRX\n"
    "هر ارزی را که راحت‌تری انتخاب کن، آدرسش پایین است 👇"
)
_HEADER_EN = (
    "✅ We accept payment in these cryptocurrencies:\n"
    "BTC • ETH • USDT • BNB • SOL • XRP • TRX\n"
    "Choose whichever is convenient for you; its address is below 👇"
)
_WARNING_FA = (
    "⚠️ قبل از واریز، ارز و شبکه را دوباره بررسی کنید. "
    "بعد از پرداخت، رسید یا TXID را برای ما بفرستید."
)
_WARNING_EN = (
    "⚠️ Check the currency and network before sending. "
    "After payment, send us the receipt or TXID."
)


def _normalize(text: str) -> str:
    text = (text or "").replace("\u200c", " ").casefold()
    return " ".join(text.split())


def _contains_token(text: str, token: str) -> bool:
    token = token.casefold()
    if re.fullmatch(r"[a-z0-9]+", token):
        return re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", text) is not None
    return token in text


def _has_any(text: str, terms: tuple[str, ...] | list[str]) -> bool:
    return any(_contains_token(text, term) for term in terms)


def _requested_method(text: str) -> str | None:
    normalized = _normalize(text)

    # Network-qualified USDT must be checked before the native chain coin.
    if _has_any(normalized, ("usdt bep20", "usdt on bep20", "تتر bep20", "تتر bnb", "bep20", "bsc")):
        return "USDT_BEP20"
    if _has_any(normalized, ("usdt erc20", "usdt on erc20", "تتر erc20", "erc20")):
        return "USDT_ERC20"
    if _has_any(normalized, ("usdt trc20", "usdt on trc20", "usdt tron", "تتر trc20", "تتر ترون", "trc20")):
        return "USDT_TRC20"

    if _has_any(normalized, ("usdt", "tether", "تتر")):
        return "USDT"
    if _has_any(normalized, ("bitcoin", "btc", "بیت کوین", "بیتکوین", "بیت‌کوین")):
        return "BTC"
    if _has_any(normalized, ("ethereum", "eth", "اتریوم")):
        return "ETH"
    if _has_any(normalized, ("bnb", "بایننس کوین", "binance coin")):
        return "BNB"
    if _has_any(normalized, ("solana", "sol", "سولانا")):
        return "SOL"
    if _has_any(normalized, ("xrp", "ripple", "ریپل")):
        return "XRP"
    if _has_any(normalized, ("tron", "trx", "ترون")):
        return "TRX"
    return None


def get_requested_payment_method(text: str) -> str | None:
    """Return a configured currency/network key for checkout state tracking."""
    return _requested_method(text)


_UNSUPPORTED_CURRENCIES = (
    ("DOGE", ("dogecoin", "doge", "دوج کوین", "دوج‌کوین", "دوج")),
    ("LTC", ("litecoin", "ltc", "لایت کوین", "لایت‌کوین")),
    ("ADA", ("cardano", "ada", "کاردانو")),
    ("USDC", ("usdc", "usd coin")),
    ("TON", ("toncoin", "ton", "تون کوین", "تون‌کوین")),
    ("XMR", ("monero", "xmr", "مونرو")),
)
_PAYMENT_METHOD_QUESTION_TERMS = (
    "روش پرداخت", "روش‌های پرداخت", "روش های پرداخت", "نحوه پرداخت", "چطور پرداخت", "چطوری پرداخت",
    "چه ارزهایی قبول", "چه رمزارزهایی", "چه ارز دیجیتالی", "ارزهای پشتیبانی‌شده",
    "what payment methods", "payment method", "payment options", "what cryptocurrencies",
    "which cryptocurrencies", "what crypto", "which crypto", "what coins", "supported cryptocurrencies",
    "all payment methods", "all payment options",
)
_ADDRESS_REQUEST_PHRASES = (
    "آدرس کیف پول", "آدرس ولت", "آدرس پرداخت", "کیف پول بده", "آدرس رو بده", "آدرس را بده",
    "آدرس بفرست", "آدرس رو بفرست", "آدرس را بفرست", "send me the address", "give me the address",
    "send the address", "wallet address", "payment address", "send me my address",
)
_PURCHASE_INTENT_PHRASES = (
    "میخوام بخرم", "می‌خوام بخرم", "می خواهم بخرم", "میخوام خرید کنم", "می خوام خرید کنم",
    "میخوام سفارش بدم", "می خوام سفارش بدم", "می‌خوام سفارش بدم", "همین پلن رو میخوام",
    "همینو میخوام", "میخوام پرداخت کنم", "می خوام پرداخت کنم", "می‌خوام پرداخت کنم",
    "میخوام واریز کنم", "می خوام واریز کنم", "می‌خوام واریز کنم",
    "آماده پرداخت", "آماده‌ام پرداخت کنم", "قصد خرید دارم",
    "i want to buy", "i'd like to buy", "i would like to buy", "i want to purchase",
    "i'd like to purchase", "i want this plan", "i want the plan", "i want to order",
    "place my order", "i'll buy", "ill buy", "i will buy", "i want to pay", "i'd like to pay",
    "i would like to pay", "i will pay", "i'll pay", "ready to buy", "ready to pay",
    "i'm ready to pay", "im ready to pay", "let me pay",
)
_PAYMENT_ACTION_PHRASES = (
    "چطوری پول بدم", "چطور پول بدم", "چطوری پرداخت کنم", "چطور پرداخت کنم",
    "how can i pay", "how do i pay", "how to pay", "can i pay with", "pay with", "pay in",
    "payment address", "payment method",
)
_CURRENCY_PAYMENT_CONTEXT = (
    "پرداخت", "واریز", "بدم", "بده", "payment", "pay", "wallet", "address", "آدرس",
)
_PAYMENT_SELECTION_CUES = (
    "کدوم رمزارز", "کدام رمزارز", "کدوم ارز", "کدام ارز", "کدوم شبکه", "کدام شبکه",
    "which cryptocurrency", "which crypto", "which currency", "which network", "which usdt network",
)
_SHORT_AFFIRMATIONS = {
    "yes", "yep", "yeah", "sure", "ok", "okay", "right", "correct",
    "بله", "آره", "اره", "باشه", "حتما", "حتماً", "درسته", "اوکی",
}
_NON_PAYMENT_QUESTION_HINTS = (
    "قیمت", "هزینه", "تعرفه", "چنده", "چقدره", "تخفیف", "مشخصات", "چند هسته", "هسته", "رم",
    "قیمتش", "قیمت پلن", "price", "cost", "how much", "discount", "spec", "specs", "specification",
    "cpu", "ram", "ssd", "cores", "delivery", "activation", "activate", "how long", "when will",
)


def is_payment_selection_confirmation(
    text: str,
    history: list[dict] | None = None,
) -> bool:
    """Recognize a brief yes only when the assistant just asked for a payment choice."""
    normalized = _normalize(text)
    last_assistant = next(
        (message.get("content", "") for message in reversed(history or []) if message.get("role") == "assistant"),
        "",
    )
    return normalized in _SHORT_AFFIRMATIONS and _has_any(
        _normalize(last_assistant), _PAYMENT_SELECTION_CUES
    )


def payment_selection_clarification(language: str) -> str:
    """Safe recovery copy when AI cannot interpret a confirmation in checkout."""
    if language == "fa":
        return "حتماً؛ فقط بگو برای پرداخت کدام ارز و شبکه را انتخاب می‌کنی؟"
    return "Sure — which currency and network would you like to use?"


def _unsupported_currency(text: str) -> str | None:
    normalized = _normalize(text)
    for code, aliases in _UNSUPPORTED_CURRENCIES:
        if _has_any(normalized, aliases):
            return code
    return None


def _has_purchase_intent(text: str) -> bool:
    normalized = _normalize(text)
    if _has_any(normalized, _PURCHASE_INTENT_PHRASES):
        return True
    # "I want to send/pay" is only a purchase cue when the customer names a
    # supported currency; the bare Persian phrase can mean many other things.
    return bool(
        _requested_method(normalized)
        and _has_any(normalized, ("میخوام بدم", "می خوام بدم", "می خواهم بدم"))
    )


def is_purchase_intent(text: str) -> bool:
    """Return True only when the latest message clearly commits to buying or paying."""
    return _has_purchase_intent(text)


def _has_address_request(text: str) -> bool:
    normalized = _normalize(text)
    if _has_any(normalized, _ADDRESS_REQUEST_PHRASES):
        return True
    return bool(_requested_method(normalized) and _has_any(normalized, ("address", "آدرس")))


def _has_payment_method_question(text: str) -> bool:
    return _has_any(_normalize(text), _PAYMENT_METHOD_QUESTION_TERMS)


def _has_payment_intent(text: str, history: list[dict] | None = None) -> bool:
    normalized = _normalize(text)
    if re.search(r"(?:^|\s)/pay(?:@[a-z0-9_]+)?(?:$|\s)", normalized):
        return True
    if _has_address_request(normalized) or _has_payment_method_question(normalized):
        return True
    if _has_purchase_intent(normalized) or _has_any(normalized, _PAYMENT_ACTION_PHRASES):
        return True

    method = _requested_method(normalized)
    unsupported = _unsupported_currency(normalized)
    if method or unsupported:
        if _has_any(normalized, _CURRENCY_PAYMENT_CONTEXT):
            return True
        last_assistant = next(
            (m.get("content", "") for m in reversed(history or []) if m.get("role") == "assistant"),
            "",
        )
        if _has_any(_normalize(last_assistant), _PAYMENT_SELECTION_CUES):
            return True
    return False


def is_payment_only_request(text: str, history: list[dict] | None = None) -> bool:
    """True when payment is the only topic; mixed product questions stay on the answer path."""
    normalized = _normalize(text)
    if not _has_payment_intent(text, history):
        return False
    return not _has_any(normalized, _NON_PAYMENT_QUESTION_HINTS)


def _payment_options_reply(language: str) -> str:
    if language == "fa":
        return (
            "برای پرداخت BTC، ETH، USDT، BNB، SOL، XRP و TRX رو پشتیبانی می‌کنیم. "
            "کدوم ارز و شبکه برات مناسبه؟ بعدش فقط آدرس همون رو می‌فرستم."
        )
    return (
        "✅ We accept payment in these cryptocurrencies: BTC • ETH • USDT • BNB • SOL • XRP • TRX. "
        "Which currency and network would you like to use? I’ll send only that address."
    )


def _supported_currency_reply(method: str, language: str) -> str:
    labels = {
        "BTC": "Bitcoin (BTC)", "ETH": "Ethereum (ETH)", "USDT": "USDT",
        "USDT_TRC20": "USDT on TRC20", "USDT_ERC20": "USDT on ERC20",
        "USDT_BEP20": "USDT on BEP20", "BNB": "BNB", "SOL": "Solana (SOL)",
        "XRP": "XRP", "TRX": "TRON (TRX)",
    }
    label = labels.get(method, method)
    if language == "fa":
        return f"{label} رو پشتیبانی می‌کنیم؛ اگر خواستی پرداخت کنی، بگو تا فقط آدرس همین روش رو بفرستم."
    return f"{label} is supported. If you’d like to pay with it, say so and I’ll send only that address."


def _usdt_network_reply(language: str) -> str:
    if language == "fa":
        return "USDT روی شبکه‌های TRC20، ERC20 و BEP20 پشتیبانی می‌شه. کدوم شبکه رو می‌خوای؟ بعدش فقط آدرس همون شبکه رو می‌فرستم."
    return "USDT is supported on TRC20, ERC20, and BEP20. Which network would you like? I’ll send only that network’s address."


def _rows_for_method(method: str) -> list[dict]:
    if method == "USDT":
        return [_WALLETS_BY_KEY[key] for key in ("USDT_TRC20", "USDT_ERC20", "USDT_BEP20")]
    return [_WALLETS_BY_KEY[method]] if method in _WALLETS_BY_KEY else []


def _format_wallet(wallet: dict, language: str) -> str:
    currency = wallet["currency"]
    if language == "fa":
        network_label = "شبکه"
    else:
        network_label = "Network"
    address = html.escape(wallet["address"], quote=True)
    name = html.escape(wallet["name"], quote=True)
    network = html.escape(wallet["network"], quote=True)
    return f"<b>{wallet['emoji']} {name}</b>\n{network_label}: {network}\n<code>{address}</code>"


def _build_wallet_message(wallets: list[dict], language: str, include_intro: bool) -> str:
    header = _HEADER_FA if language == "fa" else _HEADER_EN
    warning = _WARNING_FA if language == "fa" else _WARNING_EN
    supported = _SUPPORTED_LIST_FA if language == "fa" else _SUPPORTED_LIST_EN
    blocks = [_format_wallet(wallet, language) for wallet in wallets]
    if include_intro:
        sections = [header, _SEPARATOR, f"\n{_SEPARATOR}\n".join(blocks), _SEPARATOR, warning]
    else:
        call_to_pay = "برای دیدن بقیه ارزها /pay را بزن" if language == "fa" else "Send /pay to see all supported currencies and addresses."
        sections = ["\n".join(blocks), _SEPARATOR, supported, call_to_pay, warning]
    return "\n\n".join(sections)


def _build_full_message(language: str = "fa") -> str:
    return _build_wallet_message(_WALLETS, language, include_intro=True)


PAYMENT_MESSAGE = _build_full_message("fa")
PAYMENT_MESSAGE_EN = _build_full_message("en")


def split_payment_message(message: str, limit: int = _TELEGRAM_MESSAGE_LIMIT) -> list[str]:
    """Split payment HTML only at line boundaries, below Telegram's limit."""
    chunks: list[str] = []
    current = ""
    for line in message.splitlines():
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit and current:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks or [""]


def get_payment_reply(
    text: str,
    language: str,
    purchase_readiness: str | None = None,
    history: list[dict] | None = None,
) -> str | None:
    """Return a fixed payment response only after an explicit payment step."""
    del purchase_readiness  # Classifier guesses never authorize wallet disclosure.
    if is_delivery_question(text) or not _has_payment_intent(text, history):
        return None

    language = "fa" if language == "fa" else "en"
    normalized = _normalize(text)
    if re.search(r"(?:^|\s)/pay(?:@[a-z0-9_]+)?(?:$|\s)", normalized):
        return PAYMENT_MESSAGE if language == "fa" else PAYMENT_MESSAGE_EN

    unsupported = _unsupported_currency(text)
    method = _requested_method(text)
    if unsupported:
        supported = _SUPPORTED_LIST_FA if language == "fa" else _SUPPORTED_LIST_EN
        if language == "fa":
            return f"این ارز را فعلاً نداریم. {supported}"
        return f"We don't support {unsupported} right now. {supported}"

    address_requested = _has_address_request(text)
    purchase_intent = _has_purchase_intent(text)
    selection_followup = False
    if method and history:
        last_assistant = next(
            (m.get("content", "") for m in reversed(history) if m.get("role") == "assistant"),
            "",
        )
        selection_followup = _has_any(_normalize(last_assistant), _PAYMENT_SELECTION_CUES)

    if method == "USDT" and (address_requested or purchase_intent or selection_followup):
        return _usdt_network_reply(language)
    if method and (address_requested or purchase_intent or selection_followup):
        return _build_wallet_message(_rows_for_method(method), language, include_intro=False)
    if address_requested or purchase_intent or _has_payment_method_question(text) or _has_any(normalized, _PAYMENT_ACTION_PHRASES):
        return _payment_options_reply(language)
    if method:
        return _supported_currency_reply(method, language)
    return None
