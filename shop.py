"""Data, money and the owner. No database: the owner's Google Sheet (or Excel/CSV) + a Modal Dict.

sync_sheet() -> summary                     reads tabs menu / offers / customers from the Google Sheet
import_file(bytes, filename) -> summary     owner uploads menu / offers / customers (Excel/CSV backup)
get_menu() -> list[dict]
get_customer(phone) -> dict
is_spam(phone, intent) -> bool
price(order, phone) -> {"total", "subtotal", "discount_pct", "tier", "lines"}
save_order / set_slot / set_status / get_order / list_orders
"""
import csv
import io
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import modal

import guardrails

db = modal.Dict.from_name("shopagent-db", create_if_missing=True)
DEFAULT_FILE = Path(__file__).with_name("menu.xlsx")
SPAM_LIMIT = guardrails.SPAM_LIMIT
SHOP_NAME = os.environ.get("SHOP_NAME", "Dot")
# Order lifecycle (same names as the Devin agents use, upper-cased in the sheet):
# awaiting_slot -> new -> accepted -> ready -> done ; new/accepted/ready -> rejected
STATUSES = ("new", "accepted", "ready", "done", "rejected")
ALLOWED_FROM = {
    "accepted": {"new"},
    "ready": {"new", "accepted"},
    "done": {"new", "accepted", "ready"},
    "rejected": {"awaiting_slot", "new", "accepted", "ready"},
}
SHEET_ID = os.environ.get("SHEET_ID", "").strip()  # Google Sheet shared as "anyone with the link: viewer"
SHEET_REFRESH_S = 60


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _digits(phone) -> str:
    if isinstance(phone, float) and phone.is_integer():
        phone = int(phone)  # Excel stores phone numbers as numbers
    return re.sub(r"\D", "", str(phone or "")) or "guest"


# ---------- Owner upload: Excel (.xlsx) or CSV ----------
def _kind(head: list[str]) -> str | None:
    if "tier" in head:
        return "offers"
    if "phone" in head:
        return "customers"
    if "name" in head and "price" in head:
        return "menu"
    return None


def _tables(data: bytes, filename: str) -> dict[str, list[dict]]:
    sheets = []
    if filename.lower().endswith(".csv"):
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        sheets.append(rows)
    else:
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheets = [list(ws.iter_rows(values_only=True)) for ws in wb.worksheets]
    out = {}
    for rows in sheets:
        rows = [r for r in rows if r and any(c not in (None, "") for c in r)]
        if not rows:
            continue
        head = [str(h or "").strip().lower() for h in rows[0]]
        kind = _kind(head)
        if kind:
            out[kind] = [dict(zip(head, r)) for r in rows[1:]]
    return out


def _date(v) -> str | None:
    if v in (None, ""):
        return None
    d = v if isinstance(v, datetime) else None
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y", "%m/%d/%Y", "%d.%m.%Y"):
        if d:
            break
        try:
            d = datetime.strptime(str(v).strip(), fmt)
        except ValueError:
            pass
    if not d:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()


def import_file(data: bytes, filename: str, seed_customers_only: bool = False) -> str:
    t = _tables(data, filename)
    done = []
    if "menu" in t:
        menu = [{"name": str(r["name"]).strip(), "price": round(float(r["price"]), 2),
                 "unit": str(r.get("unit") or "item").strip()}
                for r in t["menu"] if r.get("name") and r.get("price") not in (None, "")]
        db["menu"] = menu
        done.append(f"{len(menu)} menu items")
    if "offers" in t:
        offers = {str(r["tier"]).strip().lower(): float(r.get("discount_pct") or 0)
                  for r in t["offers"] if r.get("tier")}
        db["offers"] = offers
        done.append(f"offers {offers}")
    if "customers" in t:
        for r in t["customers"]:
            if not r.get("phone"):
                continue
            if seed_customers_only and f"cust:{_digits(r['phone'])}" in db:
                continue  # sheet re-sync must not wipe orders confirmed since
            c = get_customer(r["phone"])
            c["name"] = r.get("name") or c.get("name")
            c["orders_count"] = int(float(r.get("orders_count") or 0))
            c["last_order_at"] = _date(r.get("last_order_date"))
            db[f"cust:{_digits(r['phone'])}"] = c
        done.append(f"{len(t['customers'])} customers")
    return ", ".join(done) or "nothing recognised (need columns name+price, tier+discount_pct, or phone)"


def sync_sheet() -> str:
    """Read each tab of the Google Sheet as CSV (no credentials: link-shared sheet)."""
    import httpx
    done = []
    for tab in ("menu", "offers", "customers"):
        r = httpx.get(f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/gviz/tq",
                      params={"tqx": "out:csv", "sheet": tab}, follow_redirects=True, timeout=15)
        if r.status_code != 200 or r.text.lstrip().startswith("<"):
            done.append(f"{tab}: can't read (is the sheet shared 'anyone with the link'?)")
            continue
        done.append(import_file(r.content, f"{tab}.csv", seed_customers_only=True))
    db["synced_at"] = time.time()
    return "; ".join(done)


def _ensure_loaded():
    if SHEET_ID:
        if time.time() - db.get("synced_at", 0) > SHEET_REFRESH_S:
            try:
                print("sheet sync:", sync_sheet())
            except Exception as e:  # keep serving the last good menu
                print("sheet sync failed:", e)
        if "menu" in db:
            return
    if "menu" not in db and DEFAULT_FILE.exists():
        import_file(DEFAULT_FILE.read_bytes(), DEFAULT_FILE.name)


def reset_demo() -> str:
    db.clear()
    _ensure_loaded()
    return "demo reset: menu reloaded, customers and orders cleared"


# ---------- Customers + guardrails (thank-you stop & anti-abuse) ----------
def get_customer(phone: str) -> dict:
    key = f"cust:{_digits(phone)}"
    c = db.get(key)
    if c is None:
        c = {"phone": _digits(phone), "name": None, "orders_count": 0,
             "last_order_at": None, "hi_streak": 0, "continuous_msgs": 0,
             "closed": False, "muted": False}
        db[key] = c
    else:
        guardrails.ensure_guard_fields(c)
    return c


def _save_customer(c: dict):
    db[f"cust:{c['phone']}"] = c


def check_customer_message(phone: str, text: str) -> tuple[bool, str | None]:
    """Pre-LLM guardrail check: thank-you auto-stop, abuse detection, >5 continuous messages."""
    c = get_customer(phone)
    allowed, reason = guardrails.check_incoming(c, text)
    _save_customer(c)
    return allowed, reason


def record_customer_intent(phone: str, intent: str) -> tuple[bool, str | None]:
    """Post-extraction guardrail check for thanks / abuse / spam streaks."""
    c = get_customer(phone)
    allowed, reason = guardrails.record_intent(c, intent)
    _save_customer(c)
    return allowed, reason


def reset_chat(phone: str) -> dict:
    """Open a fresh chat for a customer (reopens after 'thank you'; keeps abusive mutes)."""
    c = get_customer(phone)
    guardrails.on_new_chat(c)
    _save_customer(c)
    return c


def is_spam(phone: str, intent: str) -> bool:
    """Count consecutive non-order messages. Above SPAM_LIMIT the bot goes silent."""
    allowed, _ = record_customer_intent(phone, intent)
    return not allowed


# ---------- Menu, tiers, pricing (all maths in Python, never in the LLM) ----------
def get_menu() -> list[dict]:
    _ensure_loaded()
    return db.get("menu", [])


def tier_of(c: dict) -> str:
    if c["orders_count"] == 0:
        return "new"
    last = c.get("last_order_at")
    if last and datetime.now(timezone.utc) - datetime.fromisoformat(last) > timedelta(days=60):
        return "rare"
    # 1-2 orders: not new any more, not regular yet -> no offer, 0% discount
    return "regular" if c["orders_count"] >= 3 else "returning"


def price(order: dict, phone: str) -> dict:
    menu = {m["name"].strip().lower(): m for m in get_menu()}
    lines, subtotal = [], 0.0
    for it in order["items"]:
        m = menu.get(it["name"].strip().lower())  # never price anything not on the menu
        if not m:
            continue
        qty = max(1, int(it["qty"]))
        line = round(m["price"] * qty, 2)
        lines.append({"name": m["name"], "qty": qty, "line_total": line})
        subtotal += line
    tier = tier_of(get_customer(phone))
    pct = float(db.get("offers", {}).get(tier, 0))
    total = round(subtotal * (1 - pct / 100), 2)
    return {"lines": lines, "subtotal": round(subtotal, 2), "discount_pct": pct, "tier": tier, "total": total}


# ---------- Orders ----------
def save_order(phone: str, order: dict, pricing: dict) -> int:
    oid = db.get("order_seq", 100) + 1
    db["order_seq"] = oid
    db[f"order:{oid}"] = {
        "id": oid, "phone": phone, "items": pricing["lines"], "notes": order.get("notes", ""),
        "subtotal": pricing["subtotal"], "discount_pct": pricing["discount_pct"], "tier": pricing["tier"],
        "total": pricing["total"], "slot": None, "status": "awaiting_slot", "reason": "",
        "customer_name": order.get("customer_name") or get_customer(phone).get("name") or "",
        "created_at": _now(), "updated_at": _now(),
    }
    return oid


def get_order(order_id: int) -> dict:
    return db[f"order:{order_id}"]


def _update_order(order_id: int, **kw):
    o = get_order(order_id)
    o.update(kw, updated_at=_now())
    db[f"order:{order_id}"] = o


def find_order(order_id: int) -> dict | None:
    return db.get(f"order:{order_id}")


def set_slot(order_id: int, slot: str):
    _update_order(order_id, slot=slot, status="new")
    o = get_order(order_id)
    c = get_customer(o["phone"])
    guardrails.on_slot_picked(c)
    _save_customer(c)


def set_status(order_id: int, status: str, reason: str = "") -> str | None:
    """Change an order's status. Returns an error string, or None if it worked."""
    status = status.strip().lower()
    o = find_order(order_id)
    if not o:
        return f"Order #{order_id} doesn't exist."
    if status not in ALLOWED_FROM:
        return f"Unknown status '{status}'. Use: accepted, ready, done, rejected."
    if o["status"] not in ALLOWED_FROM[status]:
        return f"Order #{order_id} is {o['status'].upper()}, can't change it to {status.upper()}."
    _update_order(order_id, status=status, reason=reason or o.get("reason", ""))
    if status == "accepted":
        c = get_customer(get_order(order_id)["phone"])
        c["orders_count"] += 1
        c["last_order_at"] = _now()
        _save_customer(c)
    return None


def list_orders() -> list[dict]:
    return sorted((v for k, v in db.items() if k.startswith("order:")), key=lambda o: -o["id"])


MAX_QTY_PER_ITEM = int(os.environ.get("MAX_QTY_PER_ITEM", "50"))
MAX_OPEN_ORDERS = int(os.environ.get("MAX_OPEN_ORDERS", "3"))


def limit_error(pricing: dict, phone: str) -> str | None:
    """Hard order limits, checked in Python before anything is saved. Returns the customer message."""
    big = [l for l in pricing["lines"] if l["qty"] > MAX_QTY_PER_ITEM]
    if big:
        return (f"Wow, {big[0]['qty']} x {big[0]['name']}! 😮 Online orders are limited to {MAX_QTY_PER_ITEM} "
                "per item. For bigger orders please call the shop and we'll sort it out together 📞")
    mine = [o for o in open_orders() if o["phone"] == phone]
    if len(mine) >= MAX_OPEN_ORDERS:
        return (f"You already have {len(mine)} open orders with us 🌸 Please collect or wait for those "
                "before placing a new one.")
    return None


def open_orders() -> list[dict]:
    return [o for o in list_orders() if o["status"] in ("new", "accepted", "ready")]


def items_text(o: dict) -> str:
    return ", ".join(f"{l['qty']} x {l['name']}" for l in o["items"])


def flags(o: dict) -> list[str]:
    """Suspicious-order hints for the owner (plain Python)."""
    out = []
    if o.get("tier") == "new" and o["total"] >= 150:
        out.append(f"very large first order (£{o['total']})")
    since = datetime.now(timezone.utc) - timedelta(minutes=10)
    recent = [x for x in list_orders() if x["phone"] == o["phone"]
              and datetime.fromisoformat(x["created_at"]) > since]
    if len(recent) >= 3:
        out.append(f"{len(recent)} orders from this contact in 10 min")
    return out


def summary() -> str:
    today = datetime.now(timezone.utc).date().isoformat()
    orders = [o for o in list_orders() if o["created_at"].startswith(today) and o["status"] != "awaiting_slot"]
    paid = [o for o in orders if o["status"] in ("accepted", "ready", "done")]
    counts: dict[str, int] = {}
    for o in paid:
        for l in o["items"]:
            counts[l["name"]] = counts.get(l["name"], 0) + l["qty"]
    best = max(counts, key=counts.get) if counts else "-"
    return (f"📊 Today: {len(orders)} orders, revenue £{sum(o['total'] for o in paid):.2f}\n"
            f"Best seller: {best}\nOpen: {len(open_orders())}")


SHEET_COLUMNS = ["Order ID", "Date & Time", "Customer Name", "Contact", "Items", "Total (£)",
                 "Pickup/Delivery", "Address", "Time Requested", "Notes", "Status", "Last Updated"]


def sheet_rows() -> list[dict]:
    """Orders in the exact column layout the Devin sheet manager keeps."""
    rows = []
    for o in sorted(list_orders(), key=lambda x: x["id"]):
        if o["status"] == "awaiting_slot":
            continue  # not a complete order yet
        notes = "; ".join(x for x in [
            o.get("notes") or "",
            f"{o.get('tier')} customer, {o.get('discount_pct', 0):g}% off" if o.get("discount_pct") else "",
            f"reason: {o['reason']}" if o.get("reason") else "",
        ] if x)
        rows.append(dict(zip(SHEET_COLUMNS, [
            o["id"], o["created_at"][:16].replace("T", " "), o.get("customer_name", ""),
            o["phone"].removeprefix("web-"), items_text(o), o["total"], "Pickup", "",
            o.get("slot") or "", notes, o["status"].upper(),
            o.get("updated_at", o["created_at"])[:16].replace("T", " "),
        ])))
    return rows


def slots_today() -> list[str]:
    """Click & collect slots: every hour from 10:00 to 19:00 (edit as needed)."""
    return [f"{h:02d}:00" for h in range(10, 20)]
