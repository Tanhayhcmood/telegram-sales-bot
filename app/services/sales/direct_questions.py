"""English direct sales answers backed only by the published plan catalog.

This router handles exact product facts locally (without an LLM call). Other
questions remain eligible for the conversation model, which uses the customer's
history and answers in context.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

PLAN_ORDER = ("ENTRY LEVEL", "POWER", "ELITE", "ULTRA")

# Keep the prices/specifications aligned with app/services/sales/recommender.py.
PLANS = {
    "ENTRY LEVEL": {
        "price": 11, "regular": 16, "cpu": 4, "ram": 8, "disk": "120 GB SSD",
        "bandwidth": "1 Gbps", "best_for": "light projects, testing, and small bots",
    },
    "POWER": {
        "price": 20, "regular": 28, "cpu": 6, "ram": 16, "disk": "250 GB SSD",
        "bandwidth": "2 Gbps", "best_for": "websites, several bots, and medium game servers",
    },
    "ELITE": {
        "price": 31, "regular": 45, "cpu": 8, "ram": 32, "disk": "500 GB SSD",
        "bandwidth": "2 Gbps", "best_for": "busy public game servers and heavier projects",
    },
    "ULTRA": {
        "price": 35, "regular": 38, "cpu": 12, "ram": 64, "disk": "1 TB SSD",
        "bandwidth": "5 Gbps", "best_for": "professional and high-traffic workloads",
    },
}

_PLAN_ALIASES = {
    "ENTRY LEVEL": ("entry level", "entry"),
    "POWER": ("power",),
    "ELITE": ("elite",),
    "ULTRA": ("ultra",),
}


def _normalize(text: str) -> str:
    return " ".join((text or "").casefold().replace("\u200c", " ").split())


def _contains_any(text: str, terms: Iterable[str]) -> bool:
    return any(term in text for term in terms)


def _plans_in_text(text: str) -> list[str]:
    normalized = _normalize(text)
    found = []
    for plan, aliases in _PLAN_ALIASES.items():
        positions = [normalized.find(alias) for alias in aliases if normalized.find(alias) >= 0]
        if positions:
            found.append((min(positions), plan))
    return [plan for _, plan in sorted(found)]


def _current_plan(history: list[dict] | None) -> str | None:
    for message in reversed(history or []):
        if message.get("role") == "assistant":
            plans = _plans_in_text(message.get("content", ""))
            if plans:
                return plans[0]
    return None


def _is_free_server_request(text: str) -> bool:
    from app.services.userbot.outbound_guard import is_free_server_request
    return is_free_server_request(text)


def _catalog_line(name: str) -> str:
    plan = PLANS[name]
    return (
        f"• {name} — ${plan['price']}/month; {plan['cpu']} vCPU, {plan['ram']} GB RAM, "
        f"{plan['disk']}, {plan['bandwidth']}"
    )


def get_free_server_reply(text: str, language: str = "en") -> str | None:
    """Clarify the free-private-server policy and give accurate paid VPS options."""
    if not _is_free_server_request(text):
        return None
    catalog = "\n".join(_catalog_line(plan) for plan in PLAN_ORDER)
    return (
        "Free server giveaways, if available, are announced in our channel. We do not provide "
        "private VPS servers for free. Our paid VPS plans start at $11/month:\n"
        f"{catalog}\nTell me your workload and I can narrow this down to the best fit."
    )


def has_customer_context_hint(text: str) -> bool:
    normalized = _normalize(text)
    return bool(
        _contains_any(normalized, (
            "game", "gaming", "server", "website", "wordpress", "bot", "shop", "store",
            "database", "api", "cloud", "dedicated", "testing", "personal", "project",
            "players", "users", "vps", "hosting",
        ))
        or re.search(r"\b\d+\s*(?:gb|tb|ram|cpu|cores?|vcpu|players?|users?)\b", normalized)
    )


def _wants_specs(text: str) -> bool:
    normalized = _normalize(text)
    return _contains_any(normalized, (
        "spec", "specs", "specification", "configuration", "config", "cpu", "vcpu",
        "ram", "storage", "disk", "bandwidth", "gbps", "full details",
    ))


def _question_kind(text: str) -> str | None:
    normalized = _normalize(text)
    if _contains_any(normalized, ("next plan", "next tier", "higher plan", "upgrade", "more powerful")):
        return "next"
    if _contains_any(normalized, ("cheaper", "lower plan", "less expensive", "lowest price", "cheapest")):
        return "cheaper"
    if _contains_any(normalized, ("compare", "comparison", "difference", "different from")):
        return "compare"
    if _contains_any(normalized, ("discount", "save", "savings", "how much off")):
        return "discount"
    if _contains_any(normalized, ("price", "pricing", "cost", "how much", "monthly fee")):
        return "price"
    if _contains_any(normalized, ("what are the specs", "specs of", "specification", "configuration")):
        return "specs"
    return None


def _format_plan(plan_name: str, include_specs: bool = True) -> str:
    plan = PLANS[plan_name]
    if include_specs:
        return (
            f"{plan_name} is ${plan['price']}/month ({plan['regular']} regular). "
            f"It includes {plan['cpu']} vCPU, {plan['ram']} GB RAM, {plan['disk']}, and {plan['bandwidth']}. "
            f"It is best for {plan['best_for']} ."
        ).replace("best for ", "best for ").replace(" .", ".")
    return f"{plan_name} is ${plan['price']}/month."


def get_direct_sales_reply(
    text: str,
    history: list[dict] | None,
    language: str = "en",
) -> str | None:
    """Answer explicit VPS plan, price and comparison questions in English."""
    if _is_free_server_request(text):
        return get_free_server_reply(text, "en")

    normalized = _normalize(text)
    kind = _question_kind(text)
    mentioned = _plans_in_text(text)
    current = mentioned[0] if mentioned else _current_plan(history)

    if kind is None:
        if not current and has_customer_context_hint(text):
            if _contains_any(normalized, ("cloud", "auto-scaling", "microservices")):
                return "For cloud hosting, Cloud Starter is $10/month (2 vCPU, 4 GB RAM, 100 GB SSD, 10 TB). What workload and expected traffic should I size it for?"
            if _contains_any(normalized, ("dedicated", "bare metal", "machine learning", "large database")):
                return "Dedicated servers start at $60/month. What workload and minimum CPU/RAM requirements do you have so I can identify the right tier?"
            return (
                "For a VPS, ENTRY LEVEL starts at $11/month and is suited to lighter workloads. "
                "POWER at $20/month fits websites, several bots, or medium game servers. "
                "What are you planning to run, and roughly how many users or players do you expect?"
            )
        return None

    if not current:
        current = mentioned[0] if mentioned else "ENTRY LEVEL"
    index = PLAN_ORDER.index(current)

    if kind == "next":
        if index == len(PLAN_ORDER) - 1:
            return "ULTRA is our highest listed VPS tier at $35/month. If you need more than 12 vCPU, 64 GB RAM, or 1 TB SSD, tell me the exact requirement and I’ll check whether a custom option is available."
        target = PLAN_ORDER[index + 1]
        return f"The next tier is {_format_plan(target)} Would you like the full specs or help checking whether it fits your workload?"

    if kind == "cheaper":
        if index == 0:
            return "ENTRY LEVEL is our lowest listed VPS plan at $11/month, with 4 vCPU, 8 GB RAM, and 120 GB SSD."
        target = PLAN_ORDER[index - 1]
        return f"A lower-cost option is {_format_plan(target)}"

    if kind == "discount":
        plan = PLANS[current]
        savings = plan["regular"] - plan["price"]
        return f"{current} is currently ${plan['price']}/month, down from ${plan['regular']}/month — a saving of ${savings} per month."

    if kind == "price":
        if mentioned:
            plan = PLANS[current]
            answer = f"{current} is ${plan['price']}/month (regularly ${plan['regular']}/month)."
            if _wants_specs(text):
                answer += f" It includes {plan['cpu']} vCPU, {plan['ram']} GB RAM, {plan['disk']}, and {plan['bandwidth']}."
            return answer
        return (
            "Our VPS plans are ENTRY LEVEL at $11/month, POWER at $20/month, "
            "ELITE at $31/month, and ULTRA at $35/month. Which plan or workload would you like details about?"
        )

    if kind == "specs":
        if mentioned:
            plan = PLANS[current]
            return f"{current}: {plan['cpu']} vCPU, {plan['ram']} GB RAM, {plan['disk']}, {plan['bandwidth']}, ${plan['price']}/month."
        return "Which VPS tier do you mean — ENTRY LEVEL, POWER, ELITE, or ULTRA? I can give you its exact specs."

    if kind == "compare":
        if len(mentioned) >= 2:
            left, right = mentioned[:2]
        elif index > 0:
            left, right = PLAN_ORDER[index - 1], current
        else:
            left, right = current, PLAN_ORDER[1]
        return f"{_format_plan(left)} { _format_plan(right)}"

    return None


def get_discount_reply(text: str, history: list[dict], language: str = "en") -> str | None:
    if not _contains_any(_normalize(text), ("discount", "save", "savings", "how much off")):
        return None
    plans = _plans_in_text(text)
    plan_name = plans[0] if plans else _current_plan(history)
    if not plan_name:
        return "Current VPS prices are ENTRY LEVEL $11/month, POWER $20/month, ELITE $31/month, and ULTRA $35/month. Which tier are you asking about?"
    plan = PLANS[plan_name]
    savings = plan["regular"] - plan["price"]
    return f"{plan_name} is currently ${plan['price']}/month, down from ${plan['regular']}/month — you save ${savings} per month."
