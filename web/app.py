import logging
import os
import re
from html import escape
from pathlib import Path
from typing import Literal

import anthropic
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from .orders import MARKER, Business, InvalidOrder, list_orders, parse_reply, price_order, save_order

HERE = Path(__file__).resolve().parent
BUSINESS = Business.model_validate_json((HERE / "business.json").read_text())
PROMPT = (HERE / "order_prompt.txt").read_text()
MODEL = os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5")
ORDERS_DB = Path(os.getenv("ORDERS_DB", "~/.dot-data/orders.db")).expanduser()
MAX_CHAT_MESSAGES = 401
app = FastAPI()
log = logging.getLogger(__name__)


def system_prompt() -> str:
    fields = {
        "[BUSINESS NAME]": BUSINESS.name,
        "[TYPE OF BUSINESS, e.g. bakery]": BUSINESS.type,
        "[ITEM 1] - £[PRICE]\n[ITEM 2] - £[PRICE]\n[ITEM 3] - £[PRICE]": "\n".join(
            f"{item.name} - £{item.price:.2f}" for item in BUSINESS.menu
        ),
        "[HOURS]": BUSINESS.hours,
        "[e.g. Pickup only / Delivery within 3 miles]": "; ".join(BUSINESS.fulfillment.values()),
    }
    prompt = PROMPT
    for placeholder, value in fields.items():
        prompt = prompt.replace(placeholder, value)
    return prompt + (
        "\nBrowser demo context: set customer_contact to \"web-demo\" without asking for it. "
        "In the JSON use exact menu names and the literal English value \"pickup\" or \"delivery\" "
        "for pickup_or_delivery, even when the conversation is in another language. "
        "Only emit ORDER_CONFIRMED when the customer agrees to the order summary.\n"
        "Hard limit: every customer-facing reply is at most 3 short sentences."
    )


def customer_facing_text(reply: str) -> str:
    return MARKER.split(reply, maxsplit=1)[0].strip()


def sentence_count(reply: str) -> int:
    return sum(bool(part.strip()) for part in re.split(r"[.!?]+(?=\s|$)", customer_facing_text(reply)))


def request_reply(client: anthropic.Anthropic, messages: list[dict[str, str]], prompt: str) -> str:
    response = client.messages.create(model=MODEL, max_tokens=1200, system=prompt, messages=messages)
    reply = "".join(block.text for block in response.content if block.type == "text").strip()
    if not reply or response.stop_reason == "max_tokens":
        raise HTTPException(502, "The assistant couldn’t finish its reply. Please try again.")
    return reply


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class Chat(BaseModel):
    messages: list[Turn] = Field(min_length=1)


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(HERE / "index.html")


@app.get("/api/business")
def business_details():
    return {**BUSINESS.model_dump(mode="json"), "ai_connected": bool(os.getenv("ANTHROPIC_API_KEY"))}


@app.post("/api/chat")
def chat(body: Chat):
    if len(body.messages) > MAX_CHAT_MESSAGES:
        raise HTTPException(413, "This chat is too long. Select New chat to start again.")
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise HTTPException(503, "The AI key isn’t connected yet.")
    if len(body.messages) % 2 == 0 or any(
        turn.role != ("assistant" if i % 2 else "user")
        for i, turn in enumerate(body.messages)
    ):
        raise HTTPException(422, "Chat history must alternate and end with a customer message.")

    try:
        with anthropic.Anthropic(api_key=api_key, timeout=30, max_retries=0) as client:
            messages = [turn.model_dump() for turn in body.messages]
            prompt = system_prompt()
            reply = request_reply(client, messages, prompt)
            if sentence_count(reply) > 3:
                rewrite = request_reply(
                    client,
                    [
                        *messages,
                        {"role": "assistant", "content": reply},
                        {"role": "user", "content": "Please rewrite the previous assistant reply."},
                    ],
                    prompt + (
                        "\nFor this retry, rewrite the previous assistant reply in at most 3 short "
                        "sentences in the same language. Keep any question and any ORDER_CONFIRMED "
                        "block intact. Do not add a new order confirmation."
                    ),
                )
                if not 1 <= sentence_count(rewrite) <= 3:
                    raise HTTPException(502, "The assistant couldn’t finish its reply. Please try again.")
                marker = MARKER.search(reply)
                text = customer_facing_text(rewrite)
                reply = f"{text}\n\n{reply[marker.start():]}" if marker else text
    except anthropic.APIError as exc:
        log.warning(
            "AI request failed (%s): %s", type(exc).__name__, exc.message.replace(api_key, "[REDACTED]")
        )
        raise HTTPException(502, "The assistant is unavailable right now. Please try again.") from exc

    try:
        message, draft = parse_reply(reply)
        if draft is None:
            return {"reply": message, "order": None}
        if not message:
            raise InvalidOrder("Missing customer-facing confirmation")
        order, warnings = price_order(draft, BUSINESS)
        if warnings:
            return {
                "reply": f"The corrected total is £{order['total']:.2f}. Shall I confirm this order?",
                "order": None,
            }
        save_order(ORDERS_DB, order, warnings)
    except InvalidOrder as exc:
        log.warning("Order rejected: %s", exc)
        raise HTTPException(502, "The order wasn’t saved. Please try again.") from exc

    return {"reply": message, "order": order}


@app.get("/orders", response_class=HTMLResponse)
def orders_page():
    cards = []
    for record in list_orders(ORDERS_DB):
        order = record["order"]
        items = "".join(
            f"<li>{item['qty']} × {escape(item['name'])} · £{item['unit_price']:.2f} each</li>"
            for item in order["items"]
        )
        warnings = "".join(f"<li>{escape(warning)}</li>" for warning in record["warnings"])
        warning_list = f"<p>Pricing flags</p><ul>{warnings}</ul>" if warnings else ""
        address = f"<p>Address: {escape(order['address'])}</p>" if order["address"] else ""
        notes = f"<p>Notes: {escape(order['notes'])}</p>" if order["notes"] else ""
        cards.append(f"""
          <article>
            <h2>#{record['id']} · {escape(order['customer_name'])}</h2>
            <small>{escape(record['created_at'])} UTC · {escape(order['customer_contact'])}</small>
            <ul>{items}</ul>
            <p><strong>£{order['total']:.2f}</strong> · {escape(order['pickup_or_delivery'])} · {escape(order['time'])}</p>
            {address}{notes}{warning_list}
          </article>""")
    content = "".join(cards) or "<p>No confirmed orders yet.</p>"
    return f"""<!doctype html>
    <html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Saved orders</title>
    <style>
    body {{ background:#f3f5f1;color:#152b23;font:1rem system-ui;margin:0;padding:1.5rem }}
    main {{ max-width:42rem;margin:auto }} a {{ color:#17694f }}
    article {{ background:white;padding:1rem 1.25rem;border-radius:1rem;margin:1rem 0;overflow-wrap:anywhere }}
    h2 {{ margin:0;font-size:1.15rem }} small {{ color:#405951 }}
    </style>
    <main><a href="/">← Back to chat</a><h1>Saved orders</h1>{content}</main></html>"""
