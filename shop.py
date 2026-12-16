"""Person C: data, money and the owner (Supabase).

is_spam(phone, text_intent) -> bool
get_menu() -> list[dict]
get_customer(phone) -> dict
price(order, phone) -> {"total", "subtotal", "discount_pct", "tier", "lines"}
save_order(phone, order, pricing) -> order_id
set_slot(order_id, slot) / set_status(order_id, status) / get_order(order_id)
"""
import os
from datetime import date, datetime, timedelta, timezone

from supabase import create_client

sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])
SPAM_LIMIT = 5


def get_customer(phone: str) -> dict:
    rows = sb.table("customers").select("*").eq("phone", phone).execute().data
    if rows:
        return rows[0]
    new = {"phone": phone, "orders_count": 0, "hi_streak": 0, "muted": False}
    sb.table("customers").insert(new).execute()
    return new


def is_spam(phone: str, intent: str) -> bool:
    """Count consecutive non-order messages. Above SPAM_LIMIT the bot goes silent."""
    c = get_customer(phone)
    if intent == "order":
        sb.table("customers").update({"hi_streak": 0, "muted": False}).eq("phone", phone).execute()
        return False
    streak = c["hi_streak"] + 1
    muted = streak > SPAM_LIMIT
    sb.table("customers").update({"hi_streak": streak, "muted": muted}).eq("phone", phone).execute()
    return muted


def get_menu() -> list[dict]:
    return sb.table("menu").select("*").eq("date", date.today().isoformat()).execute().data


def tier_of(c: dict) -> str:
    if c["orders_count"] == 0:
        return "new"
    last = c.get("last_order_at")
    if last:
        last_dt = datetime.fromisoformat(last.replace("Z", "+00:00"))
        if datetime.now(timezone.utc) - last_dt > timedelta(days=60):
            return "rare"
    return "regular" if c["orders_count"] >= 3 else "new"


def price(order: dict, phone: str) -> dict:
    """All maths in Python, never in the LLM."""
    menu = {m["name"]: m for m in get_menu()}
    lines, subtotal = [], 0.0
    for it in order["items"]:
        m = menu.get(it["name"])
        if not m:
            continue
        line = float(m["price"]) * it["qty"]
        lines.append({"name": it["name"], "qty": it["qty"], "line_total": line})
        subtotal += line
    tier = tier_of(get_customer(phone))
    offer = sb.table("offers").select("*").eq("tier", tier).execute().data
    pct = float(offer[0]["discount_pct"]) if offer else 0.0
    total = round(subtotal * (1 - pct / 100), 2)
    return {"lines": lines, "subtotal": subtotal, "discount_pct": pct, "tier": tier, "total": total}


def save_order(phone: str, order: dict, pricing: dict) -> int:
    row = sb.table("orders").insert({
        "phone": phone, "items": pricing["lines"], "notes": order.get("notes", ""),
        "total": pricing["total"], "status": "awaiting_slot",
    }).execute().data[0]
    return row["id"]


def set_slot(order_id: int, slot: str):
    sb.table("orders").update({"slot": slot, "status": "pending_owner"}).eq("id", order_id).execute()


def set_status(order_id: int, status: str):
    sb.table("orders").update({"status": status}).eq("id", order_id).execute()
    if status == "confirmed":
        o = get_order(order_id)
        c = get_customer(o["phone"])
        sb.table("customers").update({
            "orders_count": c["orders_count"] + 1,
            "last_order_at": datetime.now(timezone.utc).isoformat(),
        }).eq("phone", o["phone"]).execute()


def get_order(order_id: int) -> dict:
    return sb.table("orders").select("*").eq("id", order_id).execute().data[0]


def latest_order_awaiting_slot(phone: str) -> dict | None:
    rows = (sb.table("orders").select("*").eq("phone", phone).eq("status", "awaiting_slot")
            .order("id", desc=True).limit(1).execute().data)
    return rows[0] if rows else None


def slots_today() -> list[str]:
    """Click & collect slots: every hour from 10:00 to 19:00 (edit as needed)."""
    return [f"{h:02d}:00" for h in range(10, 20)]
