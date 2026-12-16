"""Person A: the backbone. FastAPI webhook on Modal + WhatsApp Cloud API + Whisper on GPU.

Dev:    modal serve app.py      (prints a public URL; put <URL>/webhook into Meta)
Deploy: modal deploy app.py
"""
import hmac
import os

import httpx
import modal

app = modal.App("shopagent")
secrets = [modal.Secret.from_name("shop-secrets")]

web_image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("fastapi[standard]", "httpx", "anthropic", "pydantic", "supabase")
    .add_local_python_source("brain", "shop")
)

whisper_image = (
    modal.Image.from_registry("nvidia/cuda:12.4.1-cudnn-runtime-ubuntu22.04", add_python="3.11")
    .pip_install("faster-whisper")
)

GRAPH = "https://graph.facebook.com/v21.0"


# ---------- Voice notes: Whisper on a Modal GPU ----------
@app.cls(image=whisper_image, gpu="T4", scaledown_window=300)
class Transcriber:
    @modal.enter()
    def load(self):
        from faster_whisper import WhisperModel
        self.model = WhisperModel("small", device="cuda", compute_type="float16")

    @modal.method()
    def transcribe(self, audio: bytes) -> str:
        import io
        segments, _ = self.model.transcribe(io.BytesIO(audio), vad_filter=True)  # VAD drops noise/silence
        return " ".join(s.text.strip() for s in segments)


# ---------- WhatsApp helpers ----------
def _wa(payload: dict):
    r = httpx.post(
        f"{GRAPH}/{os.environ['PHONE_NUMBER_ID']}/messages",
        headers={"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}"},
        json={"messaging_product": "whatsapp", **payload},
        timeout=20,
    )
    print("WA send", r.status_code, r.text[:300])
    r.raise_for_status()


def send_text(to: str, body: str):
    _wa({"to": to, "type": "text", "text": {"body": body}})


def send_slots(to: str, order_id: int, body: str, slots: list[str]):
    rows = [{"id": f"slot:{order_id}:{s}", "title": s} for s in slots[:10]]
    _wa({"to": to, "type": "interactive", "interactive": {
        "type": "list", "body": {"text": body},
        "action": {"button": "Pick a time", "sections": [{"title": "Click & collect", "rows": rows}]},
    }})


def business_name() -> str:
    return os.environ.get("BUSINESS_NAME") or "our shop"


def format_new_order_alert(order: dict, customer: dict, flags: list[str] | None = None) -> str:
    order_id = order["id"]
    items = ", ".join(f"{item['qty']}× {item['name']}" for item in order["items"])
    fulfillment = order.get("fulfillment_type") or "pickup"
    lines = [
        f"🛒 NEW ORDER #{order_id}",
        items,
        f"Total: £{order['total']:.2f}",
        f"Customer: {customer.get('name') or 'Unknown'} ({order['phone']})",
        f"{fulfillment} at {order['slot']}",
    ]
    if notes := (order.get("notes") or "").strip():
        lines.append(f"Notes: {notes}")
    lines.append(f'Reply "accept {order_id}" or "reject {order_id} reason"')
    if flags:
        lines.append(f"⚠️ Suspicious: {'; '.join(flags)}")
    return "\n".join(lines)


def notify_sheet_manager(order_id: int, status: str) -> dict:
    payload = {"order_id": order_id, "status": status}
    httpx.post(os.environ["SHEET_MANAGER_URL"], json=payload, timeout=20).raise_for_status()
    print("Sheet manager notified", payload)
    return payload


def customer_status_message(order: dict, status: str, reason: str | None = None) -> str:
    order_id = order["id"]
    if status == "ACCEPTED":
        return f"✅ Your order #{order_id} has been accepted and is being prepared."
    if status == "READY":
        return f"🎉 Your order #{order_id} is ready for {order.get('fulfillment_type') or 'pickup'}!"
    if status == "DONE":
        return f"Thanks for ordering from {business_name()}! See you soon."
    if status == "REJECTED":
        return (f"Sorry, we can't fulfil order #{order_id} ({reason}). "
                "Please message us if you'd like to change it.")
    raise ValueError(f"Unsupported customer status: {status}")


def apply_status_change(order_id: int, status: str, reason: str | None = None):
    import shop

    owner = os.environ["OWNER_PHONE"]
    order = shop.get_order(order_id)
    if order is None:
        send_text(owner, f"Order #{order_id} not found.")
        return
    if order["status"] == status:
        send_text(owner, f"Order #{order_id} is already {status}.")
        return
    if not os.environ.get("SHEET_MANAGER_URL"):
        send_text(owner, "No status change: the sheet manager isn't configured.")
        return
    message = customer_status_message(order, status, reason)
    if not shop.set_status(order_id, status, reason):
        send_text(owner, f"No status change for order #{order_id}.")
        return
    try:
        notify_sheet_manager(order_id, status)
    except httpx.HTTPError:
        send_text(owner, f"Order #{order_id} -> {status}. Sheet update failed; customer not notified.")
        return
    try:
        send_text(order["phone"], message)
    except httpx.HTTPError:
        send_text(owner, f"Order #{order_id} -> {status}. Customer notification failed.")
        return
    send_text(owner, f"Order #{order_id} -> {status}. Customer notified.")


def handle_owner_message(text: str):
    import brain
    import shop

    owner = os.environ["OWNER_PHONE"]
    command = brain.parse_owner_command(text)
    action = command["action"]
    if action in ("accept", "ready", "done", "reject"):
        order_id = command["order_id"]
        reason = (command["reason"] or "").strip()
        if order_id is None:
            send_text(owner, "Which order? Please include the order number.")
        elif action == "reject" and not reason:
            send_text(owner, f"Why reject order #{order_id}? Please include a reason.")
        else:
            statuses = {"accept": "ACCEPTED", "ready": "READY", "done": "DONE", "reject": "REJECTED"}
            apply_status_change(order_id, statuses[action], reason if action == "reject" else None)
        return
    if action == "orders":
        lines = [f"#{order['id']} · {order['status']}" for order in shop.list_open_orders()]
        for start in range(0, len(lines), 100):
            send_text(owner, "\n".join(lines[start:start + 100]))
        if lines:
            return
        message = "No open orders."
    elif action == "summary":
        summary = shop.daily_summary()
        message = (f"Today: {summary['order_count']} orders · £{summary['revenue']:.2f} revenue\n"
                   f"Best seller: {summary['best_seller'] or 'None'} · Open: {summary['open_orders']}")
    elif action == "edit_order":
        message = "I can't change prices or order contents. Please edit the sheet or ask the customer to reorder."
    else:
        message = "I didn't catch that. What would you like me to do?"
    send_text(owner, message)


def download_media(media_id: str) -> bytes:
    h = {"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}"}
    url = httpx.get(f"{GRAPH}/{media_id}", headers=h).json()["url"]
    return httpx.get(url, headers=h, follow_redirects=True).content


# ---------- The agent workflow: one Modal job per incoming message ----------
@app.function(image=web_image, secrets=secrets, timeout=120)
def process_message(msg: dict):
    import brain
    import shop

    phone = msg["from"]
    owner = os.environ["OWNER_PHONE"]

    # 1) Button / list replies (slot choice, owner confirm)
    if msg["type"] == "interactive":
        inter = msg["interactive"]
        reply_id = (inter.get("list_reply") or inter.get("button_reply"))["id"]
        kind, _, rest = reply_id.partition(":")
        if kind == "slot" and phone != owner:
            order_id, _, slot = rest.partition(":")
            if not order_id.isdecimal() or not slot:
                return
            order = shop.set_slot(int(order_id), slot, phone)
            if order is None:
                return
            send_text(phone, f"Got it, {slot} it is! Waiting for the shop to confirm 💌")
            customer = shop.get_customer(phone)
            if not customer.get("name"):
                customer = {**customer, "name": msg.get("contact_name")}
            flags = shop.check_suspicious(order, customer)
            send_text(owner, format_new_order_alert(order, customer, flags))
        elif kind in ("ok", "no") and phone == owner and rest.isdecimal():
            if kind == "ok":
                apply_status_change(int(rest), "ACCEPTED")
            else:
                apply_status_change(int(rest), "REJECTED", "unavailable")
        return

    # 2) Text or voice → text
    if msg["type"] == "text":
        text = msg["text"]["body"]
    elif msg["type"] == "audio":
        text = Transcriber().transcribe.remote(download_media(msg["audio"]["id"]))
        print("transcript:", text)
    else:
        return

    if phone == owner:
        handle_owner_message(text)
        return
    if brain.looks_like_owner_status(text):
        return

    # 3) Understand, then the spam guard (plain Python)
    menu = shop.get_menu()
    order = brain.extract_order(text, menu)
    if shop.is_spam(phone, order["intent"]):
        print("muted", phone)
        return
    if order["intent"] != "order" or not order["items"]:
        names = ", ".join(m["name"] for m in menu[:5])
        send_text(phone, f"Hi! 🌸 Today we have: {names}. What would you like?")
        return

    # 4) Price in Python, reply by Claude, slots as a list
    pricing = shop.price(order, phone)
    order_id = shop.save_order(phone, order, pricing)
    reply = brain.write_reply(order, pricing, shop.get_customer(phone))
    send_slots(phone, order_id, reply, shop.slots_today())


# ---------- FastAPI webhook ----------
@app.function(image=web_image, secrets=secrets)
@modal.asgi_app()
def web():
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import PlainTextResponse

    api = FastAPI()

    @api.get("/webhook")
    def verify(request: Request):
        q = request.query_params
        if q.get("hub.mode") == "subscribe" and q.get("hub.verify_token") == os.environ["VERIFY_TOKEN"]:
            return PlainTextResponse(q.get("hub.challenge"))
        return PlainTextResponse("forbidden", status_code=403)

    @api.post("/webhook")
    async def incoming(request: Request):
        secret = os.environ.get("WHATSAPP_APP_SECRET")
        if not secret:
            raise HTTPException(status_code=503, detail="Webhook signature verification isn't configured")
        digest = hmac.digest(secret.encode(), await request.body(), "sha256").hex()
        signature = request.headers.get("X-Hub-Signature-256", "")
        if not hmac.compare_digest(signature.encode(), f"sha256={digest}".encode()):
            raise HTTPException(status_code=403, detail="Invalid webhook signature")
        data = await request.json()
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                names = {c.get("wa_id"): c.get("profile", {}).get("name") for c in value.get("contacts", [])}
                for msg in value.get("messages", []):
                    process_message.spawn({**msg, "contact_name": names.get(msg.get("from"))})
        return {"ok": True}

    @api.get("/")
    def health():
        return {"shopagent": "up"}

    return api
