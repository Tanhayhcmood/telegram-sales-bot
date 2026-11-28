from telethon import events
from sqlalchemy import select
from app.db.session import AsyncSessionLocal
from app.models.customer import Customer
from app.models.conversation import Conversation, Message
from app.services.ai.engine import generate_reply, extract_facts_from_conversation
from app.services.ai.language import detect_language
from app.services.ai.prompts import get_system_prompt, get_objection_handler, get_objection_label
from app.services.ai.response_validation import validate_reply
from app.services.ai.memory import (
    get_recent_messages,
    build_context_prompt,
    upsert_memory,
    upsert_memory_bulk,
)
from app.services.ai.classifier import classify_message
from app.services.anti_spam.detector import should_block
from app.services.sales.lead_manager import get_or_create_lead
from app.services.sales.direct_questions import (
    get_discount_reply,
    get_direct_sales_reply,
    get_free_server_reply,
    has_customer_context_hint,
)
from app.services.sales.payment import (
    get_payment_reply,
    is_payment_selection_confirmation,
    is_payment_only_request,
    is_purchase_intent,
    payment_selection_clarification,
    split_payment_message,
)
from app.services.sales.quick_support import get_quick_support_reply
from app.services.sales.order_flow import (
    append_support_reference,
    extract_plan,
    get_or_create_support_code,
    get_checkout_context_prompt,
    get_order_state,
    get_order_status_reply,
    get_payment_next_step,
    get_receipt_received_reply,
    has_transaction_reference,
    is_order_status_request,
    is_payment_problem_message,
    is_payment_receipt_message,
    get_payment_problem_reply,
    payment_method_for_message,
    update_order_state,
)
from app.services.sales.followup import mark_followup_done, schedule_followup
from app.services.userbot.reply_timing import (
    mark_message_read,
    new_reply_deadline,
    wait_for_reply_deadline,
)
from app.services.monitoring.metrics_collector import increment_daily_stat
from app.cache.redis_client import cache_get, cache_set
from app.services.userbot.challenge_dm_guard import should_silence_challenge_dm
from app.services.userbot.outbound_guard import (
    ai_paused_reply,
    ai_throttled_reply,
    claim_customer_message,
    claim_ai_reply_slot,
    complete_customer_message,
    filter_ai_outbound,
    is_free_server_request,
    is_prompt_injection,
    is_support_request,
    notify_admins_once,
    outbound_reason,
    record_suspicious_attempt,
    release_customer_message,
    sanitize_history,
    sanitize_model_context,
    safe_fallback,
    send_customer_message,
    support_handoff,
    guard_enabled,
)
from app.services.sales.delivery import (
    HANDOFF as DELIVERY_HANDOFF,
    PAYMENT_NOT_CONFIRMED_EN,
    PAYMENT_NOT_CONFIRMED_FA,
    deliver_paid_order,
    is_delivery_request,
)
from app.cache.keys import CacheKeys
from app.core.config import settings
from app.core.logging import get_logger
from datetime import datetime, timezone
import asyncio
from difflib import SequenceMatcher
import re
import uuid
import random

logger = get_logger(__name__)


async def _send_customer_text(event, user_id: int, text: str, *, ai_generated: bool = False, order_id: str | None = None, **kwargs):
    await send_customer_message(
        event.respond,
        user_id,
        text,
        ai_generated=ai_generated,
        order_id=order_id,
        **kwargs,
    )


async def _send_fixed_reply(
    session,
    conv_id,
    event,
    user_id: int,
    text: str,
    deadline: float,
    order_id: str | None = None,
    support_code: str | None = None,
    language: str = "en",
    announce_support_code: bool = False,
):
    if announce_support_code:
        text = append_support_reference(text, support_code, language)
    await save_message(session, conv_id, None, "outbound", text, ai_generated=False)
    await session.commit()
    try:
        await wait_for_reply_deadline(deadline)
        await _send_customer_text(event, user_id, text, order_id=order_id, parse_mode=None)
        await increment_daily_stat("messages_sent")
    except Exception as error:
        logger.error("send_fixed_reply_failed", user_id=user_id, error=type(error).__name__)

# Telegram can deliver a fast follow-up while the previous message is still
# waiting for the model. Serializing one customer's messages prevents stale
# history from producing an out-of-order or repeated answer.
_conversation_locks: dict[tuple[str, int], asyncio.Lock] = {}

TYPING_DELAYS = {
    "short": (0.15, 0.35),
    "medium": (0.25, 0.65),
    "long": (0.35, 0.9),
}

GREETING_TRIGGERS = {
    "hi", "hello", "hey", "سلام", "درود", "مرحبا", "مرحباً",
    "merhaba", "привет", "bonjour", "hola", "hallo", "ciao", "salut",
    "olá", "ola", "你好", "こんにちは", "안녕하세요", "नमस्ते",
}

GREETING_REPLIES = {
    "fa": "سلام! سرور رو برای چی می‌خوای؛ گیم، بات یا سایت؟",
    "ar": "مرحباً! لأي استخدام تحتاج الخادم؛ لعبة أم بوت أم موقع؟",
    "tr": "Merhaba! Sunucuyu ne için kullanacaksın: oyun, bot veya site mi?",
    "ru": "Привет! Для чего нужен сервер: для игры, бота или сайта?",
    "de": "Hallo! Wofür brauchst du den Server: für ein Spiel, einen Bot oder eine Website?",
    "fr": "Salut ! Tu veux le serveur pour quoi : un jeu, un bot ou un site ?",
    "es": "¡Hola! ¿Para qué necesitas el servidor: un juego, un bot o una web?",
    "it": "Ciao! Ti serve il server per un gioco, un bot o un sito?",
    "pt": "Olá! Você precisa do servidor para um jogo, um bot ou um site?",
    "nl": "Hoi! Waar heb je de server voor nodig: een game, bot of website?",
    "pl": "Cześć! Do czego potrzebujesz serwera: gry, bota czy strony internetowej?",
    "uk": "Привіт! Для чого тобі потрібен сервер: для гри, бота чи сайту?",
    "id": "Hai! Untuk apa kamu membutuhkan server: game, bot, atau situs web?",
    "vi": "Chào bạn! Bạn cần máy chủ cho game, bot hay website?",
    "ja": "こんにちは！サーバーはゲーム、ボット、ウェブサイトのどれに使いますか？",
    "ko": "안녕하세요! 서버를 게임, 봇, 웹사이트 중 어디에 사용하시나요?",
    "zh-cn": "你好！你需要服务器来运行游戏、机器人还是网站？",
    "zh-tw": "你好！你需要伺服器來運行遊戲、機器人還是網站？",
    "hi": "नमस्ते! आपको सर्वर गेम, बॉट या वेबसाइट के लिए चाहिए?",
    "en": "Hi! What do you need the server for: a game, a bot, or a website?",
}

FALLBACK_MESSAGES = {
    "fa": "الان نتونستم پاسخ دقیق آماده کنم؛ لطفاً کمی بعد دوباره پیام بده.",
    "ar": "شكراً لرسالتك 🙏 سيرد عليك أحد زملائي قريباً.",
    "tr": "Mesajınız için teşekkürler 🙏 Ekibimizden biri kısa sürede size dönecek.",
    "ru": "Спасибо за ваше сообщение 🙏 Один из наших сотрудников свяжется с вами в ближайшее время.",
    "de": "Danke für Ihre Nachricht 🙏 Ein Teammitglied wird sich bald bei Ihnen melden.",
    "fr": "Merci pour votre message 🙏 Un membre de notre équipe vous répondra bientôt.",
    "es": "Gracias por su mensaje 🙏 Un miembro de nuestro equipo le responderá pronto.",
    "it": "Grazie per il messaggio 🙏 Ti risponderò a breve.",
    "pt": "Obrigado pela mensagem 🙏 Já te respondo.",
    "nl": "Bedankt voor je bericht 🙏 Ik kom zo bij je terug.",
    "pl": "Dziękuję za wiadomość 🙏 Wkrótce odpowiem.",
    "uk": "Дякую за повідомлення 🙏 Я скоро відповім.",
    "id": "Terima kasih atas pesannya 🙏 Saya akan segera membalas.",
    "vi": "Cảm ơn bạn đã nhắn 🙏 Mình sẽ trả lời bạn sớm.",
    "ja": "メッセージありがとう 🙏 すぐに返信します。",
    "ko": "메시지 고마워요 🙏 곧 답변드릴게요.",
    "zh-cn": "谢谢你的消息 🙏 我很快回复你。",
    "zh-tw": "謝謝你的訊息 🙏 我很快回覆你。",
    "hi": "मैसेज के लिए धन्यवाद 🙏 मैं जल्द ही जवाब दूंगी।",
    "en": (
        "I got your message. What are you planning to run on the server?",
        "Got it. Is the server for a website, bot, or game?",
        "Understood. Tell me the main use case and I’ll point you to the right option.",
    ),
}


def _fallback_reply(language: str, user_id: int, text: str) -> str:
    """Keep a provider outage from producing the same canned sentence forever."""
    options = FALLBACK_MESSAGES.get(language, FALLBACK_MESSAGES["en"])
    if isinstance(options, str):
        return options
    seed = sum(ord(char) for char in text) + int(user_id)
    return options[seed % len(options)]


async def _notify_payment_receipt(
    event,
    sender,
    order_state: dict,
    caption: str,
    has_media: bool,
    support_code: str | None = None,
) -> None:
    """Forward a submitted receipt to configured operators without exposing secrets."""
    order_id = order_state.get("order_id", "unknown")
    note = (
        "🧾 Payment receipt submitted\n"
        f"Order: `{order_id}`\n"
        f"Support: `{support_code or 'unassigned'}`\n"
        f"Customer: `{sender.id}`"
    )
    if caption.strip():
        note += f"\nCaption: {caption[:800]}"

    for admin_id in settings.admin_ids:
        try:
            await event.client.send_message(admin_id, note, parse_mode="md")
            if has_media:
                await event.message.forward_to(admin_id)
        except Exception as error:
            logger.warning(
                "payment_receipt_admin_notification_failed",
                admin_id=admin_id,
                order_id=order_id,
                error=str(error),
            )


_GREETING_PREFIXES = (
    "سلام", "درود", "مرحبا", "مرحباً", "اهلا", "أهلا", "أهلاً",
    "hi", "hello", "hey", "hola", "bonjour", "salut", "hallo",
    "merhaba", "привет", "здравствуйте", "ciao", "olá", "ola",
    "你好", "こんにちは", "안녕하세요", "नमस्ते",
)


def _remove_repeated_greeting(reply: str, is_first_reply: bool) -> str:
    """Guarantee that a follow-up never starts with another greeting."""
    if is_first_reply or not reply:
        return reply

    alternatives = "|".join(re.escape(prefix) for prefix in _GREETING_PREFIXES)
    cleaned = re.sub(
        rf"^\s*(?:{alternatives})(?=\s|[!؟?.,:؛،\-]|$)[!؟?.,:؛،\-\s]*",
        "",
        reply,
        count=1,
        flags=re.IGNORECASE,
    ).strip()
    return cleaned or reply


def _repeat_tokens(text: str) -> list[str]:
    return re.findall(r"\w+", (text or "").casefold(), flags=re.UNICODE)


def _has_repeated_content(reply: str, previous_replies: list[str]) -> bool:
    """Detect copied responses without treating normal product terms as repeats."""
    current = _repeat_tokens(reply)
    if len(current) < 8:
        return False

    current_ngrams = {
        tuple(current[index:index + 5])
        for index in range(len(current) - 4)
    }

    for previous in previous_replies[-3:]:
        earlier = _repeat_tokens(previous)
        if len(earlier) < 8:
            continue

        similarity = SequenceMatcher(None, current, earlier).ratio()
        if similarity >= 0.72:
            return True

        earlier_ngrams = {
            tuple(earlier[index:index + 5])
            for index in range(len(earlier) - 4)
        }
        shared_ngrams = len(current_ngrams & earlier_ngrams)
        if (
            shared_ngrams >= 4
            and shared_ngrams / max(len(current_ngrams), 1) >= 0.18
        ):
            return True

    return False


def _count_opening_discovery_questions(previous_replies: list[str]) -> int:
    """Count discovery turns since the last plan recommendation."""
    plan_markers = ("ENTRY LEVEL", "POWER", "ELITE", "ULTRA")
    count = 0
    for reply in reversed(previous_replies):
        normalized = reply.casefold()
        if any(marker.casefold() in normalized for marker in plan_markers):
            break
        if "?" in reply or "؟" in reply:
            count += 1
    return count


def _build_model_messages(
    history: list[dict],
    current_text: str,
    limit: int,
) -> list[dict]:
    """Build a bounded, ordered chat-completions payload for one conversation."""
    previous = history[-(limit - 1):] if limit > 1 else []
    return previous + [{"role": "user", "content": current_text}]


async def handle_private_message(event, account_id: str):
    reply_deadline = new_reply_deadline()
    try:
        await mark_message_read(event)
    except Exception as error:
        logger.warning("telegram_read_ack_failed", error=str(error))

    sender = await event.get_sender()
    if not sender or sender.bot:
        return

    user_id = sender.id
    text = event.message.text or ""
    has_media = bool(getattr(event.message, "media", None))

    if not text.strip() and not has_media:
        return

    message_id = getattr(event.message, "id", None)
    lock_key = (account_id, user_id)
    lock = _conversation_locks.setdefault(lock_key, asyncio.Lock())
    async with lock:
        if message_id is not None and not await claim_customer_message(
            account_id,
            user_id,
            message_id,
        ):
            logger.info(
                "duplicate_customer_update_ignored",
                user_id=user_id,
                account_id=account_id,
                telegram_message_id=message_id,
            )
            return
        completed = False
        try:
            await _handle_private_message(
                event,
                account_id,
                sender,
                user_id,
                text,
                reply_deadline=reply_deadline,
                has_media=has_media,
            )
            completed = True
        finally:
            if message_id is not None:
                if completed:
                    await complete_customer_message(account_id, user_id, message_id)
                else:
                    await release_customer_message(account_id, user_id, message_id)


async def _handle_private_message(
    event,
    account_id: str,
    sender,
    user_id: int,
    text: str,
    reply_deadline: float,
    has_media: bool = False,
):
    if await should_silence_challenge_dm(event, sender, user_id, text):
        return

    inbound_content = text.strip() or "[media attachment]"
    blocked, reason = await should_block(user_id, inbound_content)
    if blocked:
        logger.warning("message_blocked", user_id=user_id, reason=reason)
        return

    await increment_daily_stat("messages_received")

    text_lower = text.lower().strip()
    reply_length = "short" if len(inbound_content) < 50 else ("medium" if len(inbound_content) < 200 else "long")

    async with AsyncSessionLocal() as session:
        customer = await get_or_create_customer(session, sender, account_id)
        await session.flush()

        # Every customer message chooses the response language. This lets the
        # conversation follow a real language switch instead of staying locked
        # to the opening message.
        conv = await get_or_create_conversation(
            session,
            customer,
            account_id,
            customer.language_code or "en",
        )
        await session.flush()

        previous_messages = await get_recent_messages(session, conv.id, limit=1)
        is_new_conversation = not previous_messages
        previous_lang = conv.language or customer.language_code or "en"
        language = await detect_language(text, fallback_language=previous_lang)
        conv.language = language
        customer.language_code = language
        if language != previous_lang:
            logger.info(
                "conversation_language_switched",
                user_id=user_id,
                from_lang=previous_lang,
                to_lang=language,
            )

        # Read the persisted history before adding the current message. This
        # makes the payload sent to the model explicit: prior user/assistant
        # turns followed by the new user turn, with no accidental omission of
        # the latest message when several rows share a timestamp.
        history_before_current = await get_recent_messages(
            session,
            conv.id,
            limit=10,
        )
        support_code, support_code_created = get_or_create_support_code(conv)
        announce_support_code = support_code_created or not any(
            message.get("role") == "assistant" for message in history_before_current
        )
        await save_message(session, conv.id, event.message.id, "inbound", inbound_content)
        await session.flush()
        order_state = get_order_state(customer)
        order_id = order_state.get("order_id")

        async def send_first_reply(reply_text: str) -> None:
            await _send_fixed_reply(
                session,
                conv.id,
                event,
                user_id,
                reply_text,
                reply_deadline,
                order_id,
                support_code=support_code,
                language=language,
                announce_support_code=announce_support_code,
            )

        receipt_event = is_payment_receipt_message(text, has_media=has_media, stage=order_state.get("stage"))
        forwarded = bool(getattr(event.message, "fwd_from", None))

        # Forwarded text, prompt injection, and encoded payloads are untrusted.
        if forwarded or (is_prompt_injection(text) and not receipt_event):
            await record_suspicious_attempt(
                user_id, text, "forwarded_or_prompt_injection", order_id, support_code=support_code
            )
            await send_first_reply(safe_fallback(language))
            return
        if receipt_event and is_prompt_injection(text):
            await record_suspicious_attempt(
                user_id, text, "untrusted_receipt_caption", order_id, support_code=support_code
            )

        # Free/trial/test/giveaway/discounted server requests use fixed copy; they
        # never reach the model or cause provisioning.
        if not receipt_event and is_free_server_request(text):
            free_reply = get_free_server_reply(text, language) or support_handoff(language)
            await send_first_reply(free_reply)
            return

        # Delivery requests can only reach the separate paid-order module.
        if not receipt_event and is_delivery_request(text):
            if not order_id:
                payment_reply = PAYMENT_NOT_CONFIRMED_FA if language == "fa" else PAYMENT_NOT_CONFIRMED_EN
                await send_first_reply(payment_reply)
                return
            delivery_result = await deliver_paid_order(str(order_id), user_id, event.respond, language)
            if delivery_result == "delivered":
                await session.commit()
                return
            await send_first_reply(delivery_result)
            return

        if not receipt_event and is_support_request(text):
            await notify_admins_once(
                user_id, text, "support_handoff", order_id, support_code=support_code
            )
            await send_first_reply(support_handoff(language))
            return

        if not receipt_event and outbound_reason(text):
            await record_suspicious_attempt(
                user_id, text, "sensitive_or_secret_input", order_id, support_code=support_code
            )
            await send_first_reply(safe_fallback(language))
            return

        # Screenshots are never OCR'd or passed to the model. Payment receipts
        # are handled by the existing human-verification path below.
        if has_media and not receipt_event:
            await notify_admins_once(
                user_id, text or "[image/media attachment]", "untrusted_media_handoff", order_id,
                support_code=support_code,
            )
            await send_first_reply(support_handoff(language))
            return

        # ── Greeting fast-path ─────────────────────────────────────────────
        # Pure greeting (single word/phrase): skip AI to save tokens and reply
        # instantly. We only do this when the conversation is brand new (≤1 msg).
        if not has_media and is_new_conversation and text_lower.strip() in GREETING_TRIGGERS:
            msg_count_check = int(await cache_get(f"conv_msg_count:{conv.id}") or 0)
            if msg_count_check == 0:
                greeting_reply = GREETING_REPLIES.get(language)
                if greeting_reply:
                    if announce_support_code:
                        greeting_reply = append_support_reference(greeting_reply, support_code, language)
                    await save_message(session, conv.id, None, "outbound", greeting_reply, ai_generated=False)
                    await session.commit()
                    try:
                        await wait_for_reply_deadline(reply_deadline)
                        await _send_customer_text(event, user_id, greeting_reply, parse_mode="md")
                        await increment_daily_stat("messages_sent")
                        logger.info("greeting_fast_reply", user_id=user_id, language=language)
                    except Exception as e:
                        logger.error("send_greeting_failed", user_id=user_id, error=str(e))
                    return
                # For a locale without a canned greeting, fall through to the
                # model. This preserves the inbound message and its language.
        # ──────────────────────────────────────────────────────────────────

        # A receipt is a real checkout event, not a normal AI question. Record
        # it, acknowledge it precisely, and alert an operator for verification.
        if is_payment_receipt_message(
            text,
            has_media=has_media,
            stage=order_state.get("stage"),
        ):
            order_state = update_order_state(
                customer,
                "payment_submitted",
                plan=order_state.get("plan") or extract_plan(text, history_before_current),
                receipt_message_id=str(event.message.id),
                receipt_has_transaction_reference=has_transaction_reference(text),
                support_code=support_code,
            )
            order_id = order_state.get("order_id") or order_id
            await mark_followup_done(session, customer.id)
            receipt_reply = get_receipt_received_reply(
                language,
                order_state,
                has_transaction_reference(text),
            )
            if announce_support_code:
                receipt_reply = append_support_reference(receipt_reply, support_code, language)
            await save_message(
                session,
                conv.id,
                None,
                "outbound",
                receipt_reply,
                ai_generated=False,
            )
            await session.commit()
            await _notify_payment_receipt(
                event,
                sender,
                order_state,
                text,
                has_media,
                support_code=support_code,
            )
            try:
                await wait_for_reply_deadline(reply_deadline)
                await _send_customer_text(event, user_id, receipt_reply, order_id=order_id, parse_mode="md")
                await increment_daily_stat("messages_sent")
                logger.info(
                    "payment_receipt_received",
                    user_id=user_id,
                    order_id=order_state.get("order_id"),
                    has_media=has_media,
                )
            except Exception as error:
                logger.error("send_receipt_ack_failed", user_id=user_id, error=str(error))
            return

        history = sanitize_history(history_before_current)
        messages = _build_model_messages(
            history,
            text,
            10,
        )
        quick_support_reply = get_quick_support_reply(text, language)
        order_status_reply = (
            get_order_status_reply(language, order_state)
            if is_order_status_request(text)
            else None
        )
        payment_problem_reply = (
            get_payment_problem_reply(language, order_state)
            if is_payment_problem_message(text)
            else None
        )
        # Payment requests are deterministic: never route them through the model.
        # Support/status/receipt questions retain priority over the wallet list.
        payment_reply = (
            None
            if quick_support_reply or order_status_reply or payment_problem_reply
            else get_payment_reply(text, language, None, history)
        )
        payment_selection_confirmation = is_payment_selection_confirmation(text, history)
        payment_only = bool(
            payment_reply and is_payment_only_request(text, history)
        ) or payment_selection_confirmation
        payment_address_sent = bool(payment_reply and "<code>" in payment_reply)
        direct_reply = (
            None if quick_support_reply else (
                order_status_reply
                or payment_problem_reply
                or get_direct_sales_reply(text, history_before_current, language)
            )
        )
        discount_reply = None if quick_support_reply else get_discount_reply(text, history, language)
        payment_method = payment_method_for_message(text)
        selected_plan = order_state.get("plan") or extract_plan(text, history)
        if payment_address_sent and payment_method:
            order_state = update_order_state(
                customer,
                "payment_pending",
                plan=selected_plan,
                payment_method=payment_method,
                support_code=support_code,
            )
        elif payment_reply and is_purchase_intent(text):
            order_state = update_order_state(
                customer,
                "payment_method_selection",
                plan=selected_plan,
                support_code=support_code,
            )
        elif payment_selection_confirmation:
            order_state = update_order_state(
                customer,
                "payment_method_selection",
                plan=selected_plan,
                support_code=support_code,
            )
        order_id = order_state.get("order_id") or order_id
        payment_addendum = payment_reply if payment_reply and not payment_only else None
        if payment_reply and payment_only:
            direct_reply = payment_reply
        elif discount_reply and direct_reply:
            direct_reply = f"{direct_reply}\n\n{discount_reply}"
        elif discount_reply:
            direct_reply = discount_reply
        if quick_support_reply:
            direct_reply = quick_support_reply
        elif not payment_reply and direct_reply and selected_plan and order_state.get("stage") in {
            None,
            "",
            "discovery",
            "plan_recommended",
        }:
            order_state = update_order_state(
                customer,
                "plan_recommended",
                plan=selected_plan,
                support_code=support_code,
            )

        order_id = order_state.get("order_id") or order_id

        if payment_address_sent and payment_method:
            await schedule_followup(session, customer.id, stage="day_1")

        # Deterministic answers stay available; pause or throttle model calls.
        if not direct_reply and not await guard_enabled():
            logger.warning("customer_ai_reply_paused", user_id=user_id, language=language)
            await notify_admins_once(
                user_id, text, "guard_paused", order_id, support_code=support_code
            )
            await send_first_reply(ai_paused_reply(language))
            return
        if not direct_reply and not await claim_ai_reply_slot(user_id):
            logger.info("customer_ai_reply_throttled", user_id=user_id, language=language)
            await _send_fixed_reply(
                session, conv.id, event, user_id, ai_throttled_reply(language),
                reply_deadline, order_id,
            )
            return

        # Use only notes that existed before this message's AI classification.
        # The classifier's guesses are useful for lead tracking, but must not
        # become "facts" that steer its own answer.
        context_prompt = sanitize_model_context(
            await build_context_prompt(session, customer, conv.id)
        )

        # Deterministic answers should not wait for a second AI request. The
        # classifier still runs for normal messages, but a slow provider cannot
        # delay a known payment/support answer.
        if direct_reply:
            classification = {
                "intent": "support" if quick_support_reply else "sales",
                "urgency": "low",
                "use_case": None,
                "tech_level": "unknown",
                "budget_max": None,
                "budget_min": None,
                "team_size": None,
                "competitor_mentioned": None,
                "objection_type": "none",
                "purchase_readiness": "ready_to_buy" if is_purchase_intent(text) or payment_address_sent else "exploring",
            }
        else:
            try:
                classification = await asyncio.wait_for(
                    classify_message(text, language),
                    timeout=settings.AI_CLASSIFIER_TIMEOUT_SECONDS,
                )
            except Exception as classifier_error:
                logger.warning(
                    "classification_timed_out_or_failed",
                    user_id=user_id,
                    error=str(classifier_error),
                )
                classification = {
                    "intent": "inquiry",
                    "urgency": "low",
                    "use_case": None,
                    "tech_level": "unknown",
                    "budget_max": None,
                    "budget_min": None,
                    "team_size": None,
                    "competitor_mentioned": None,
                    "objection_type": "none",
                    "purchase_readiness": "exploring",
                }

        if classification.get("intent") in ("sales", "inquiry", "negotiation", "comparison"):
            await get_or_create_lead(session, customer, uuid.UUID(account_id), classification)

        if classification.get("urgency") == "critical":
            await upsert_memory(session, customer.id, "urgency_flag", "critical", confidence=1.0)

        if classification.get("use_case"):
            await upsert_memory(session, customer.id, "use_case", classification["use_case"], confidence=0.95)

        if classification.get("tech_level") and classification["tech_level"] != "unknown":
            await upsert_memory(session, customer.id, "tech_level", classification["tech_level"], confidence=0.9)

        if classification.get("budget_max") is not None:
            await upsert_memory(
                session,
                customer.id,
                "budget_max",
                str(classification["budget_max"]),
                confidence=0.9,
            )
        if classification.get("budget_min") is not None:
            await upsert_memory(
                session,
                customer.id,
                "budget_min",
                str(classification["budget_min"]),
                confidence=0.9,
            )
        if classification.get("team_size"):
            await upsert_memory(
                session,
                customer.id,
                "team_size",
                str(classification["team_size"]),
                confidence=0.9,
            )

        if classification.get("competitor_mentioned"):
            await upsert_memory(session, customer.id, "competitor", classification["competitor_mentioned"], confidence=1.0)

        discovery_completed = any(
            message.get("role") == "user"
            and has_customer_context_hint(str(message.get("content") or ""))
            for message in history_before_current
        )

        objection_hint = ""
        if classification.get("objection_type") and classification["objection_type"] != "none":
            handler = get_objection_handler(classification["objection_type"], language)
            if handler:
                label = get_objection_label(language)
                objection_hint = f"\n\n{label}: {handler}"

        is_first_reply = not any(message.get("role") == "assistant" for message in history)

        previous_replies = [
            message["content"]
            for message in history
            if message.get("role") == "assistant" and message.get("content")
        ]
        discovery_question_count = _count_opening_discovery_questions(previous_replies)
        suggested_plans_key = f"sales:suggested_plans:{account_id}:{user_id}"
        suggested_plans_raw = await cache_get(suggested_plans_key) or ""
        suggested_plans = [
            item.strip() for item in str(suggested_plans_raw).splitlines() if item.strip()
        ]
        system_prompt = get_system_prompt(
            language,
            is_first_reply=is_first_reply,
            discovery_question_count=discovery_question_count,
            discovery_completed=discovery_completed,
            direct_sales_question=direct_reply is not None,
            customer_provided_context=(
                discovery_completed
                or has_customer_context_hint(text)
                or bool(direct_reply)
            ),
            previously_suggested_plans=suggested_plans,
        )
        checkout_prompt = get_checkout_context_prompt(order_state, language)
        full_system = f"{system_prompt}\n\n{context_prompt}\n\n{checkout_prompt}{objection_hint}"

        delay_range = TYPING_DELAYS[reply_length]
        typing_delay = 0 if direct_reply else random.uniform(*delay_range)

        tokens = 0
        reply_is_ai = False
        try:
            async with event.client.action(event.chat_id, "typing"):
                await asyncio.sleep(typing_delay)
                if direct_reply:
                    reply = direct_reply
                    tokens = 0
                else:
                    reply, tokens = await asyncio.wait_for(
                        generate_reply(messages, full_system),
                        timeout=settings.AI_RESPONSE_TIMEOUT_SECONDS,
                    )
                    reply_is_ai = True

                reply = _remove_repeated_greeting(reply, is_first_reply)
                if not direct_reply and _has_repeated_content(reply, previous_replies):
                    logger.info(
                        "repetitive_reply_detected",
                        user_id=user_id,
                        previous_reply_count=len(previous_replies),
                    )
                    anti_repeat_system = (
                        f"{full_system}\n\n"
                        "URGENT: Your draft repeats an earlier assistant reply. "
                        "Discard it and write a completely fresh, shorter reply. "
                        "Do not greet, restate previous questions, repeat plan specs, "
                        "or repeat the previous closing. Reply only to the latest customer message."
                    )
                    try:
                        fresh_reply, fresh_tokens = await asyncio.wait_for(
                            generate_reply(
                                messages,
                                anti_repeat_system,
                                temperature=0.55,
                            ),
                            timeout=settings.AI_RESPONSE_TIMEOUT_SECONDS,
                        )
                        reply = _remove_repeated_greeting(fresh_reply, is_first_reply)
                        reply_is_ai = True
                        tokens += fresh_tokens
                    except Exception as retry_err:
                        # Keep the first usable answer if the quality retry
                        # hits a transient provider error.
                        logger.warning(
                            "anti_repeat_retry_failed",
                            user_id=user_id,
                            error=str(retry_err),
                        )
        except Exception as ai_err:
            logger.error("ai_failed_using_fallback", user_id=user_id, error=str(ai_err))
            reply = (
                payment_selection_clarification(language)
                if payment_selection_confirmation
                else _fallback_reply(language, user_id, text)
            )
            reply_is_ai = False

        if not payment_reply or payment_addendum:
            if not validate_reply(reply, language, payment_allowed=False):
                logger.warning(
                    "reply_validation_failed",
                    user_id=user_id,
                    language=language,
                    payment_allowed=False,
                )
                reply = (
                    payment_selection_clarification(language)
                    if payment_selection_confirmation
                    else _fallback_reply(language, user_id, text)
                )
                reply_is_ai = False

        if reply_is_ai:
            reply = await filter_ai_outbound(
                user_id,
                reply,
                order_id,
                language=language,
                support_code=support_code,
            )

        if announce_support_code:
            if payment_reply and reply == payment_reply and not payment_addendum:
                reply = append_support_reference(reply, support_code, language)
                payment_reply = reply
            else:
                reply = append_support_reference(reply, support_code, language)

        if payment_addendum:
            reply = f"{reply.rstrip()}\n\n{payment_addendum}"

        suggested_plan = extract_plan(reply, [])
        if suggested_plan:
            suggested_plan = str(suggested_plan).strip()
            if suggested_plan and suggested_plan.casefold() not in {
                item.casefold() for item in suggested_plans
            }:
                suggested_plans.append(suggested_plan)
                await cache_set(
                    suggested_plans_key,
                    "\n".join(suggested_plans),
                    ttl=settings.CONVERSATION_ACTIVE_TTL,
                )

        await save_message(
            session, conv.id, None, "outbound", reply,
            ai_generated=reply_is_ai, tokens=tokens,
        )

        msg_count_key = f"conv_msg_count:{conv.id}"
        msg_count = int(await cache_get(msg_count_key) or 0) + 1
        await cache_set(msg_count_key, msg_count, ttl=86400)

        if tokens > 0 and msg_count % 10 == 0 and msg_count >= 10:
            asyncio.create_task(
                _extract_and_store_facts(
                    customer.id,
                    messages + [{"role": "assistant", "content": reply}],
                )
            )

        await session.commit()

    try:
        await wait_for_reply_deadline(reply_deadline)
        if payment_addendum:
            separator = f"\n\n{payment_addendum}"
            customer_reply = reply[:-len(separator)].rstrip() if reply.endswith(separator) else reply
            if customer_reply:
                await _send_customer_text(event, user_id, customer_reply, ai_generated=reply_is_ai, order_id=order_id, parse_mode="md")
            for payment_part in split_payment_message(payment_addendum):
                await _send_customer_text(event, user_id, payment_part, order_id=order_id, parse_mode="html")
        elif payment_reply and reply == payment_reply:
            for payment_part in split_payment_message(payment_reply):
                await _send_customer_text(event, user_id, payment_part, order_id=order_id, parse_mode="html")
        else:
            await _send_customer_text(event, user_id, reply, ai_generated=reply_is_ai, order_id=order_id, parse_mode="md")
        await increment_daily_stat("messages_sent")
        logger.info(
            "reply_sent",
            user_id=user_id,
            language=language,
            tokens=tokens,
            intent=classification.get("intent"),
        )
    except Exception as e:
        logger.error("send_reply_failed", user_id=user_id, error=type(e).__name__)


async def _extract_and_store_facts(customer_id: uuid.UUID, messages: list[dict]):
    try:
        async with AsyncSessionLocal() as new_session:
            facts = await extract_facts_from_conversation(messages)
            if facts:
                filterable = {
                    k: v for k, v in facts.items()
                    if v and v not in ("null", "unknown", [])
                }
                await upsert_memory_bulk(new_session, customer_id, filterable)
                await new_session.commit()
                logger.info(
                    "facts_extracted_and_stored",
                    customer_id=str(customer_id),
                    count=len(filterable),
                )
    except Exception as e:
        logger.warning("fact_extraction_bg_failed", error=str(e))


async def get_or_create_customer(session, sender, account_id: str) -> Customer:
    result = await session.execute(
        select(Customer).where(Customer.telegram_id == sender.id)
    )
    customer = result.scalar_one_or_none()

    if not customer:
        customer = Customer(
            telegram_id=sender.id,
            username=getattr(sender, "username", None),
            display_name=(
                f"{getattr(sender, 'first_name', '') or ''} "
                f"{getattr(sender, 'last_name', '') or ''}"
            ).strip() or None,
            language_code="en",
        )
        session.add(customer)
        await increment_daily_stat("new_customers")
        logger.info("customer_created", telegram_id=sender.id)
    else:
        if getattr(sender, "username", None):
            customer.username = sender.username
        if getattr(sender, "first_name", None) or getattr(sender, "last_name", None):
            new_name = (
                f"{getattr(sender, 'first_name', '') or ''} "
                f"{getattr(sender, 'last_name', '') or ''}"
            ).strip()
            if new_name:
                customer.display_name = new_name

    return customer


async def get_or_create_conversation(
    session, customer: Customer, account_id: str, language: str = "en"
) -> Conversation:
    cache_key = CacheKeys.conversation_active(account_id, customer.telegram_id)
    cached_id = await cache_get(cache_key)
    account_uuid = uuid.UUID(account_id)

    if cached_id:
        try:
            cached_uuid = uuid.UUID(str(cached_id))
        except (TypeError, ValueError):
            logger.warning("invalid_active_conversation_cache", telegram_id=customer.telegram_id)
            cached_uuid = None

        result = None
        if cached_uuid:
            result = await session.execute(
                select(Conversation).where(
                    Conversation.id == cached_uuid,
                    Conversation.customer_id == customer.id,
                    Conversation.account_id == account_uuid,
                    Conversation.status == "active",
                )
            )
        conv = result.scalar_one_or_none() if result is not None else None
        if conv:
            # Refresh the lookup key on every message so an active chat does
            # not silently become a new conversation after the original TTL.
            await cache_set(
                cache_key,
                str(conv.id),
                ttl=settings.CONVERSATION_ACTIVE_TTL,
            )
            return conv

    # Redis is a cache, not the source of truth. Recover the latest active
    # conversation from PostgreSQL after a cache expiry, restart, or failover.
    result = await session.execute(
        select(Conversation)
        .where(
            Conversation.customer_id == customer.id,
            Conversation.account_id == account_uuid,
            Conversation.status == "active",
        )
        .order_by(Conversation.started_at.desc())
        .limit(1)
    )
    conv = result.scalar_one_or_none()
    if conv:
        await cache_set(
            cache_key,
            str(conv.id),
            ttl=settings.CONVERSATION_ACTIVE_TTL,
        )
        logger.info(
            "active_conversation_restored_from_database",
            telegram_id=customer.telegram_id,
            conversation_id=str(conv.id),
        )
        return conv

    conv = Conversation(
        customer_id=customer.id,
        account_id=account_uuid,
        status="active",
        language=language,
        started_at=datetime.now(timezone.utc),
    )
    session.add(conv)
    await session.flush()
    await cache_set(
        cache_key,
        str(conv.id),
        ttl=settings.CONVERSATION_ACTIVE_TTL,
    )
    return conv


async def save_message(
    session,
    conv_id,
    tg_msg_id,
    direction: str,
    content: str,
    ai_generated: bool = False,
    tokens: int = 0,
):
    session.add(Message(
        conversation_id=conv_id,
        telegram_msg_id=tg_msg_id,
        direction=direction,
        content=content,
        ai_generated=ai_generated,
        tokens_used=tokens,
        sent_at=datetime.now(timezone.utc),
    ))
