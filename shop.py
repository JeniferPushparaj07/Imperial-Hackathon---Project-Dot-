"""Person C: data, money and the owner (Supabase).

is_spam(phone, text_intent) -> bool
get_menu() -> list[dict]
get_customer(phone) -> dict
price(order, phone) -> {"total", "subtotal", "discount_pct", "tier", "lines"}
save_order(phone, order, pricing) -> order_id
set_slot(order_id, slot) / set_status(order_id, status) / get_order(order_id)
"""
import os
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from supabase import create_client

sb = None
SPAM_LIMIT = 5
OPEN_STATUSES = ("NEW", "ACCEPTED", "READY")
ALLOWED_TRANSITIONS = {
    "ACCEPTED": ("NEW",),
    "READY": ("ACCEPTED",),
    "DONE": ("ACCEPTED", "READY"),
    "REJECTED": ("NEW", "ACCEPTED", "READY"),
}


def _sb():
    global sb
    if sb is None:
        sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])
    return sb


def get_customer(phone: str) -> dict:
    rows = _sb().table("customers").select("*").eq("phone", phone).execute().data
    if rows:
        return rows[0]
    new = {"phone": phone, "orders_count": 0, "hi_streak": 0, "muted": False}
    _sb().table("customers").insert(new).execute()
    return new


def is_spam(phone: str, intent: str) -> bool:
    """Count consecutive non-order messages. Above SPAM_LIMIT the bot goes silent."""
    c = get_customer(phone)
    if intent == "order":
        _sb().table("customers").update({"hi_streak": 0, "muted": False}).eq("phone", phone).execute()
        return False
    streak = c["hi_streak"] + 1
    muted = streak > SPAM_LIMIT
    _sb().table("customers").update({"hi_streak": streak, "muted": muted}).eq("phone", phone).execute()
    return muted


def get_menu() -> list[dict]:
    return _sb().table("menu").select("*").eq("date", date.today().isoformat()).execute().data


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
    offer = _sb().table("offers").select("*").eq("tier", tier).execute().data
    pct = float(offer[0]["discount_pct"]) if offer else 0.0
    total = round(subtotal * (1 - pct / 100), 2)
    return {"lines": lines, "subtotal": subtotal, "discount_pct": pct, "tier": tier, "total": total}


def save_order(phone: str, order: dict, pricing: dict) -> int:
    row = _sb().table("orders").insert({
        "phone": phone, "items": pricing["lines"], "notes": order.get("notes", ""),
        "total": pricing["total"], "status": "awaiting_slot",
    }).execute().data[0]
    return row["id"]


def set_slot(order_id: int, slot: str, phone: str) -> dict | None:
    rows = (_sb().table("orders").update({"slot": slot, "status": "NEW"})
            .eq("id", order_id).eq("phone", phone).eq("status", "awaiting_slot").execute().data)
    return rows[0] if rows else None


def set_status(order_id: int, status: str, reason: str | None = None) -> bool:
    if status not in ALLOWED_TRANSITIONS:
        return False
    rows = (_sb().table("orders").update({
        "status": status, "rejection_reason": reason if status == "REJECTED" else None,
    }).eq("id", order_id).in_("status", ALLOWED_TRANSITIONS[status]).execute().data)
    if not rows:
        return False
    if status == "ACCEPTED":
        phone = rows[0]["phone"]
        c = get_customer(phone)
        _sb().table("customers").update({
            "orders_count": c["orders_count"] + 1,
            "last_order_at": datetime.now(timezone.utc).isoformat(),
        }).eq("phone", phone).execute()
    return True


def get_order(order_id: int) -> dict | None:
    rows = _sb().table("orders").select("*").eq("id", order_id).execute().data
    return rows[0] if rows else None


def list_open_orders() -> list[dict]:
    return _sb().table("orders").select("*").in_("status", OPEN_STATUSES).order("id").execute().data


def daily_summary() -> dict:
    start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    rows = (_sb().table("orders").select("status,total,items").gte("created_at", start.isoformat())
            .lt("created_at", end.isoformat()).neq("status", "awaiting_slot").execute().data)
    sales = [row for row in rows if row["status"] != "REJECTED"]
    quantities = Counter()
    for row in sales:
        for item in row["items"] or []:
            quantities[item["name"]] += item["qty"]
    return {
        "order_count": len(rows),
        "revenue": round(sum((float(row["total"] or 0) for row in sales), 0.0), 2),
        "best_seller": quantities.most_common(1)[0][0] if quantities else None,
        "open_orders": sum(row["status"] in OPEN_STATUSES for row in rows),
    }


def check_suspicious(order: dict, customer: dict) -> list[str]:
    minutes = int(os.environ.get("SUSPICIOUS_WINDOW_MINUTES", "10"))
    threshold = int(os.environ.get("SUSPICIOUS_ORDER_COUNT", "3"))
    large_total = float(os.environ.get("SUSPICIOUS_FIRST_ORDER_TOTAL", "100"))
    since = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    count = (_sb().table("orders").select("id", count="exact", head=True).eq("phone", order["phone"])
             .gte("created_at", since.isoformat()).neq("status", "awaiting_slot").execute().count)
    warnings = []
    if count is not None and count >= threshold:
        warnings.append(f"{count} orders from this contact in {minutes} minutes")
    if not customer.get("orders_count") and float(order.get("total") or 0) >= large_total:
        warnings.append("Very large first order")
    return warnings


def latest_order_awaiting_slot(phone: str) -> dict | None:
    rows = (_sb().table("orders").select("*").eq("phone", phone).eq("status", "awaiting_slot")
            .order("id", desc=True).limit(1).execute().data)
    return rows[0] if rows else None


def slots_today() -> list[str]:
    """Click & collect slots: every hour from 10:00 to 19:00 (edit as needed)."""
    return [f"{h:02d}:00" for h in range(10, 20)]
