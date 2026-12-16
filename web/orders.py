import json
import re
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, ValidationError

MONEY = Decimal("0.01")
MARKER = re.compile(r"(?m)^[ \t]*ORDER_CONFIRMED\b")
FENCE = re.compile(r"\A\x60{3}(?:json)?\s*(.*?)\s*\x60{3}\Z", re.DOTALL | re.IGNORECASE)
Nonempty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Amount = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]


class InvalidOrder(ValueError):
    pass


class MenuItem(BaseModel):
    name: Nonempty
    price: Amount


class Business(BaseModel):
    is_sample: bool
    name: Nonempty
    type: Nonempty
    menu: list[MenuItem] = Field(min_length=1)
    hours: Nonempty
    fulfillment: dict[str, Nonempty] = Field(min_length=1)

    @property
    def prices(self):
        return {item.name.casefold(): item for item in self.menu}


class OrderItem(BaseModel):
    name: Nonempty
    qty: Annotated[int, Field(strict=True, gt=0, le=10000)]
    unit_price: Amount


class ConfirmedOrder(BaseModel):
    customer_name: Nonempty
    customer_contact: str
    items: list[OrderItem] = Field(min_length=1, max_length=100)
    total: Amount
    pickup_or_delivery: Nonempty
    address: str
    time: Nonempty
    notes: str


def parse_reply(reply: str) -> tuple[str, ConfirmedOrder | None]:
    marker = MARKER.search(reply)
    if not marker:
        return reply.strip(), None

    message = reply[:marker.start()].strip()
    payload = reply[marker.end():].strip()
    fenced = FENCE.fullmatch(payload)
    try:
        return message, ConfirmedOrder.model_validate_json(fenced[1] if fenced else payload)
    except ValidationError as exc:
        raise InvalidOrder("Malformed order confirmation") from exc


def price_order(order: ConfirmedOrder, business: Business) -> tuple[dict, list[str]]:
    fulfillment = order.pickup_or_delivery.casefold()
    if fulfillment not in business.fulfillment:
        raise InvalidOrder("Unavailable fulfillment option")
    if fulfillment == "delivery" and not order.address.strip():
        raise InvalidOrder("Delivery requires an address")

    items, warnings = [], []
    total = Decimal("0.00")
    prices = business.prices
    for item in order.items:
        menu_item = prices.get(item.name.casefold())
        if menu_item is None:
            raise InvalidOrder("Unknown menu item")
        if item.unit_price != menu_item.price:
            warnings.append(f"Unit price corrected for {menu_item.name}.")
        total += menu_item.price * item.qty
        items.append({"name": menu_item.name, "qty": item.qty, "unit_price": float(menu_item.price)})
    if order.total != total:
        warnings.append("Order total corrected from menu prices.")

    return {
        **order.model_dump(),
        "customer_contact": "web-demo",
        "items": items,
        "total": float(total.quantize(MONEY)),
        "pickup_or_delivery": fulfillment,
        "address": order.address.strip() if fulfillment == "delivery" else "",
    }, warnings


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            payload TEXT NOT NULL,
            warnings TEXT NOT NULL
        )
    """)
    return db


def save_order(path: Path, order: dict, warnings: list[str]) -> int:
    with closing(_connect(path)) as db, db:
        cursor = db.execute(
            "INSERT INTO orders (payload, warnings) VALUES (?, ?)",
            (json.dumps(order), json.dumps(warnings)),
        )
        return cursor.lastrowid


def list_orders(path: Path) -> list[dict]:
    with closing(_connect(path)) as db:
        rows = db.execute("SELECT id, created_at, payload, warnings FROM orders ORDER BY id DESC")
        return [
            {"id": id_, "created_at": created_at, "order": json.loads(order), "warnings": json.loads(warnings)}
            for id_, created_at, order, warnings in rows
        ]
