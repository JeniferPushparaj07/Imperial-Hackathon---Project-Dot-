"""Person B: the agent's brain (Claude).

extract_order(text, menu)  -> dict  {"intent", "items":[{"name","qty"}], "notes"}
write_reply(order, pricing, customer) -> str
"""
import re
from functools import lru_cache
from typing import Literal

import anthropic
from pydantic import BaseModel

MODEL = "claude-opus-5-5"
STATUS_ACTIONS = {
    "accept": "accept", "ok": "accept", "yes": "accept", "ready": "ready",
    "done": "done", "collected": "done", "reject": "reject",
}
_STATUS_WORDS = "|".join(STATUS_ACTIONS)
_STATUS_COMMAND = re.compile(
    rf"(?:please\s+)?({_STATUS_WORDS})(?:\s+(?:order\s+)?#?(\d+))?(?:\s+(.*))?",
    re.IGNORECASE | re.DOTALL,
)
_ORDER_REFERENCE = re.compile(r"(?:\border\s+#?|#)(\d+)\b(?![.,]\d)", re.IGNORECASE)


@lru_cache
def _get_client():
    return anthropic.Anthropic()


class Item(BaseModel):
    name: str  # must be an exact name from the menu
    qty: int


class Order(BaseModel):
    intent: Literal["order", "question", "greeting", "other"]
    items: list[Item]
    notes: str  # anything not on the menu, wishes, delivery details


class OwnerCommand(BaseModel):
    action: Literal["accept", "ready", "done", "reject", "orders", "summary", "edit_order", "unclear"]
    order_id: int | None = None
    reason: str | None = None


def _direct_status(text: str) -> OwnerCommand | None:
    match = _STATUS_COMMAND.fullmatch(text.rstrip(".?!"))
    if match:
        verb, order_id, tail = match.groups()
        action = STATUS_ACTIONS[verb.lower()]
        if order_id and int(order_id) > 0 and (action == "reject" or (tail or "").lower() in ("", "please")):
            reason = _STATUS_COMMAND.fullmatch(text).group(3) if action == "reject" and tail else None
            return OwnerCommand(action=action, order_id=int(order_id), reason=reason)
        if not order_id and not tail:
            return OwnerCommand(action=action)
    return None


def looks_like_owner_status(text: str) -> bool:
    text = text.strip()
    direct = _direct_status(text)
    return bool((direct and direct.order_id is not None) or (
        _ORDER_REFERENCE.search(text) and re.search(rf"\b(?:{_STATUS_WORDS})\b", text, re.IGNORECASE)
    ))


def parse_owner_command(text: str) -> dict:
    text = text.strip()
    query = text.lower().replace("’", "'").rstrip("?! .")
    if query in ("orders", "what's open"):
        return OwnerCommand(action="orders").model_dump()
    if query in ("summary", "how's today"):
        return OwnerCommand(action="summary").model_dump()
    if direct := _direct_status(text):
        return direct.model_dump()
    if re.search(
        r"\b(?:change|edit|update|modify|add|remove|adjust|swap|replace)\b.*"
        r"\b(?:prices?|total|items?|contents?|quantit(?:y|ies)|orders?)\b",
        query,
    ):
        return OwnerCommand(action="edit_order").model_dump()
    if not text:
        return OwnerCommand(action="unclear").model_dump()
    try:
        resp = _get_client().messages.parse(
            model=MODEL,
            max_tokens=300,
            output_config={"effort": "low"},
            system=(
                "Classify one shop owner's order command. Only use an order ID explicitly mentioned "
                "as 'order N' or '#N'. Ignore numbers about times, prices or quantities. Never infer "
                "an ID or rejection reason. For multiple commands or unclear intent use 'unclear'. "
                "Requests to modify prices or contents are 'edit_order', never a status change."
            ),
            messages=[{"role": "user", "content": text}],
            output_format=OwnerCommand,
        )
    except anthropic.AnthropicError:
        return OwnerCommand(action="unclear").model_dump()
    command = resp.parsed_output
    if resp.stop_reason == "refusal" or command is None:
        return OwnerCommand(action="unclear").model_dump()
    if command.action in STATUS_ACTIONS.values():
        refs = {int(ref) for ref in _ORDER_REFERENCE.findall(text)}
        if command.order_id is None or command.order_id <= 0 or refs != {command.order_id}:
            command.order_id = None
        if command.reason and command.reason.casefold() not in text.casefold():
            command.reason = None
    return command.model_dump()


def _menu_text(menu: list[dict]) -> str:
    return "\n".join(f"- {m['name']}: £{m['price']} per {m.get('unit', 'item')}" for m in menu)


def extract_order(text: str, menu: list[dict]) -> dict:
    """Turn a messy chat / voice-note transcript into a clean order."""
    resp = _get_client().messages.parse(
        model=MODEL,
        max_tokens=2000,
        output_config={"effort": "low"},
        system=(
            "You extract orders for a small local shop. Today's menu:\n"
            f"{_menu_text(menu)}\n\n"
            "Rules: ignore filler words and noise from voice transcripts. "
            "Map each requested product to the exact menu name. "
            "If something is not on the menu, do NOT invent it: put it in notes. "
            "intent=greeting for hi/hello with no request, question for questions without an order."
        ),
        messages=[{"role": "user", "content": text}],
        output_format=Order,
    )
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        return {"intent": "other", "items": [], "notes": text}
    return resp.parsed_output.model_dump()


def write_reply(order: dict, pricing: dict, customer: dict) -> str:
    """Short, cute, personalised reply with the price and the discount."""
    resp = _get_client().messages.create(
        model=MODEL,
        max_tokens=1000,
        output_config={"effort": "low"},
        system=(
            "You reply to shop customers on WhatsApp. Max 2 short sentences plus one emoji. "
            "Warm and cute, never pushy. State the total in £. "
            "If discount_pct > 0, mention it naturally with the customer's tier "
            "(regular = loyal thanks, rare = we missed you, new = welcome gift). "
            "End by asking them to pick a click & collect time below."
        ),
        messages=[{
            "role": "user",
            "content": f"Customer: {customer}\nOrder: {order}\nPricing: {pricing}",
        }],
    )
    return "".join(b.text for b in resp.content if b.type == "text").strip()


if __name__ == "__main__":
    demo_menu = [{"name": "Red roses bouquet", "price": 25, "unit": "bouquet"},
                 {"name": "Peonies bouquet", "price": 40, "unit": "bouquet"}]
    o = extract_order("ehh hi, I need, uh, two bouquets of roses for tomorrow and a card", demo_menu)
    print(o)
    print(write_reply(o, {"total": 45.0, "discount_pct": 10, "tier": "regular"}, {"name": "Sam"}))
