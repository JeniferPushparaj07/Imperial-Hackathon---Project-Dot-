"""Person A: the backbone. FastAPI on Modal + web chat (+ WhatsApp when configured) + Whisper on GPU.

Dev:    modal serve app.py      (prints a public URL)
          <URL>/        customer chat (text + voice notes)
          <URL>/owner   owner inbox (Confirm / Decline)
          <URL>/webhook WhatsApp webhook (only if WHATSAPP_TOKEN is set)
Deploy: modal deploy app.py
"""
import os
import re
import uuid

from pathlib import Path

import modal

app = modal.App("shopagent")
secrets = [modal.Secret.from_name("shop-secrets")]
seen = modal.Dict.from_name("shopagent-seen", create_if_missing=True)  # Meta can redeliver a message
outbox = modal.Queue.from_name("shopagent-outbox", create_if_missing=True)  # bot -> web chat messages

web_image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("fastapi[standard]", "httpx", "anthropic", "pydantic", "openpyxl")
    .add_local_python_source("brain", "guardrails", "shop", "webchat", "devin")
    .add_local_file("menu.xlsx", "/root/menu.xlsx")  # default menu/offers/demo customers
    .add_local_file("static/dot-logo.png", "/root/static/dot-logo.png")
)

# Whisper runs on a T4 GPU when WHISPER_GPU=T4 is set at serve/deploy time, otherwise on CPU.
WHISPER_GPU = os.environ.get("WHISPER_GPU", "").strip() or None
if WHISPER_GPU:
    whisper_image = (
        modal.Image.from_registry("nvidia/cuda:12.4.1-cudnn-runtime-ubuntu22.04", add_python="3.11")
        .pip_install("faster-whisper")
    )
else:
    whisper_image = modal.Image.debian_slim(python_version="3.11").pip_install("faster-whisper")

GRAPH = "https://graph.facebook.com/v21.0"
WEB_OWNER = "web-owner"


# ---------- Voice notes: Whisper on a Modal GPU ----------
@app.cls(image=whisper_image, gpu=WHISPER_GPU, cpu=4.0, scaledown_window=300)
class Transcriber:
    @modal.enter()
    def load(self):
        import ctranslate2
        from faster_whisper import WhisperModel
        if ctranslate2.get_cuda_device_count() > 0:  # decided in the container, not from local env
            self.model = WhisperModel("small", device="cuda", compute_type="float16")
        else:
            self.model = WhisperModel("small", device="cpu", compute_type="int8")

    @modal.method()
    def transcribe(self, audio: bytes) -> str:
        import io
        segments, _ = self.model.transcribe(io.BytesIO(audio), vad_filter=True)  # VAD drops noise/silence
        return " ".join(s.text.strip() for s in segments)


# ---------- Sending: web chat (queue) or WhatsApp ----------
def _wa_enabled() -> bool:
    return bool(os.environ.get("WHATSAPP_TOKEN") and os.environ.get("PHONE_NUMBER_ID"))


def _is_web(to: str) -> bool:
    return to.startswith("web-")


def _push(to: str, item: dict):
    outbox.put(item, partition=to)


def _wa(payload: dict):
    import httpx
    r = httpx.post(
        f"{GRAPH}/{os.environ['PHONE_NUMBER_ID']}/messages",
        headers={"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}"},
        json={"messaging_product": "whatsapp", **payload},
        timeout=20,
    )
    print("WA send", r.status_code, r.text[:300])


def send_text(to: str, body: str):
    if _is_web(to):
        return _push(to, {"text": body})
    _wa({"to": to, "type": "text", "text": {"body": body}})


def send_slots(to: str, order_id: int, body: str, slots: list[str]):
    rows = [{"id": f"slot:{order_id}:{s}", "title": s} for s in slots[:10]]
    if _is_web(to):
        return _push(to, {"text": body, "choices": rows})
    _wa({"to": to, "type": "interactive", "interactive": {
        "type": "list", "body": {"text": body},
        "action": {"button": "Pick a time", "sections": [{"title": "Click & collect", "rows": rows}]},
    }})


def send_owner(body: str, buttons: list[dict] | None = None):
    """Owner gets everything in the web inbox, and on WhatsApp too when configured."""
    _push(WEB_OWNER, {"text": body, "choices": buttons or []})
    owner = os.environ.get("OWNER_PHONE", "")
    if _wa_enabled() and owner.isdigit():
        if buttons:
            _wa({"to": owner, "type": "interactive", "interactive": {
                "type": "button", "body": {"text": body},
                "action": {"buttons": [{"type": "reply", "reply": b} for b in buttons[:3]]},
            }})
        else:
            _wa({"to": owner, "type": "text", "text": {"body": body}})


def send_owner_buttons(order: dict):
    import shop
    name = order.get("customer_name") or "-"
    body = (f"🛒 NEW ORDER #{order['id']}\n{shop.items_text(order)}\nTotal: £{order['total']:.2f}"
            f" ({order['tier']}, {order['discount_pct']:g}% off)\n"
            f"Customer: {name} ({order['phone'].removeprefix('web-')})\n"
            f"Pickup at {order['slot']}\nNotes: {order.get('notes') or '-'}")
    for f in shop.flags(order):
        body += f"\n⚠️ {f}"
    body += f"\nReply \"accept {order['id']}\" or \"reject {order['id']} reason\""
    send_owner(body, [{"id": f"accepted:{order['id']}", "title": "Accept"},
                      {"id": f"rejected:{order['id']}", "title": "Reject"}])


# ---------- Devin agents: pushed in the background so the customer never waits ----------
@app.function(image=web_image, secrets=secrets, timeout=60)
def notify_devin(event: dict):
    import devin
    return devin.on_event(event)


def _notify_devin(event: dict):
    import devin
    if any(devin.configured().values()):
        try:
            notify_devin.spawn(event)
        except Exception as e:  # never break the order flow because of Devin
            print("devin spawn failed:", e)


# ---------- Order status: one function for owner buttons, owner text and the Devin agents ----------
def apply_status(order_id: int, status: str, reason: str = "") -> str:
    import shop
    err = shop.set_status(order_id, status, reason)
    if err:
        return err
    o = shop.get_order(order_id)
    customer_msg = {
        "accepted": f"✅ Your order #{order_id} has been accepted and is being prepared. See you at {o['slot']} 🌷",
        "ready": f"🎉 Your order #{order_id} is ready for pickup!",
        "done": f"Thanks for ordering from {shop.SHOP_NAME}! See you soon 💐",
        "rejected": (f"Sorry, we can't fulfil order #{order_id}"
                     f"{' (' + o['reason'] + ')' if o.get('reason') else ''}. "
                     "Please message us if you'd like to change it."),
    }[o["status"]]
    send_text(o["phone"], customer_msg)
    _notify_devin({"type": "status", "order_id": order_id, "status": o["status"]})
    next_btn = {"accepted": [{"id": f"ready:{order_id}", "title": "Ready"}],
                "ready": [{"id": f"done:{order_id}", "title": "Collected"}]}.get(o["status"])
    done = f"Order #{order_id} -> {o['status'].upper()}. Customer notified."
    send_owner(done, next_btn)
    return done


OWNER_WORDS = {"accept": "accepted", "ok": "accepted", "yes": "accepted", "confirm": "accepted",
               "ready": "ready", "done": "done", "collected": "done",
               "reject": "rejected", "decline": "rejected", "no": "rejected"}

CHOICE_STATUS = {
    "accepted": "accepted", "ok": "accepted", "confirm": "accepted", "yes": "accepted",
    "rejected": "rejected", "decline": "rejected", "no": "rejected",
    "ready": "ready",
    "done": "done", "collected": "done",
}


def owner_command(text: str):
    """Owner's casual commands, parsed in plain Python. Never guesses an order number."""
    import shop
    t = text.strip().lower()
    m = re.match(r"^(\w+)\s*#?(\d+)\s*(.*)$", t)
    if m and m.group(1) in OWNER_WORDS:
        result = apply_status(int(m.group(2)), OWNER_WORDS[m.group(1)], text.strip()[m.start(3):].strip())
        if "->" not in result:
            send_owner(result)
        return result
    if any(w in t for w in ("summary", "today", "how's", "hows")):
        return send_owner(shop.summary())
    if any(w in t for w in ("orders", "open", "list")):
        open_ = shop.open_orders()
        return send_owner("\n".join(f"#{o['id']} {o['status'].upper()} · {shop.items_text(o)} · "
                                     f"£{o['total']:.2f} · {o['slot']}" for o in open_) or "No open orders 🎉")
    if t.split()[:1] and t.split()[0] in OWNER_WORDS:
        return send_owner("Which order number? e.g. \"accept 12\"")
    send_owner("Commands: accept 12 · ready 12 · done 12 · reject 12 reason · orders · summary")


def download_media(media_id: str) -> bytes:
    import httpx
    h = {"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}"}
    url = httpx.get(f"{GRAPH}/{media_id}", headers=h).json()["url"]
    return httpx.get(url, headers=h, follow_redirects=True).content


# ---------- The agent workflow: one Modal job per incoming message ----------
@app.function(image=web_image, secrets=secrets, timeout=120)
def process_message(msg: dict):
    import brain
    import shop

    if seen.get(msg["id"]):
        return
    seen[msg["id"]] = True

    phone = msg["from"]
    owners = {WEB_OWNER, os.environ.get("OWNER_PHONE")}

    # 1) Button / list replies (slot choice, owner confirm)
    if msg["type"] == "interactive":
        inter = msg["interactive"]
        reply_id = (inter.get("list_reply") or inter.get("button_reply"))["id"]
        kind, rest = reply_id.split(":", 1)
        if kind == "slot":
            c = shop.get_customer(phone)
            if c.get("muted") or c.get("closed"):
                return
            order_id, slot = rest.split(":", 1)
            o = shop.get_order(int(order_id))
            if o["phone"] != phone or o["status"] != "awaiting_slot":
                return
            shop.set_slot(int(order_id), slot)
            send_text(phone, f"Got it, {slot} it is! Waiting for the shop to confirm 💌")
            o = shop.get_order(int(order_id))
            send_owner_buttons(o)
            _notify_devin({"type": "new_order", "order": o})
        elif kind in CHOICE_STATUS and phone in owners:
            result = apply_status(int(rest), CHOICE_STATUS[kind])
            if "->" not in result:
                send_owner(result)  # error, e.g. already handled
        return

    if phone in owners:
        if msg["type"] == "text":
            owner_command(msg["text"]["body"])  # "accept 12", "orders", "summary"...
        return

    # 2) Text or voice → text
    if msg["type"] == "text":
        text = msg["text"]["body"]
    elif msg["type"] == "audio":
        audio = msg["audio"].get("bytes") or download_media(msg["audio"]["id"])
        text = Transcriber().transcribe.remote(audio)
        print("transcript:", text)
        if _is_web(phone):
            _push(phone, {"transcript": text})
    else:
        return

    # 3) Pre-LLM guardrails: thank-you auto-stop, anti-abuse, >5 continuous messages
    allowed, reason = shop.check_customer_message(phone, text)
    if not allowed:
        print("suppressed", phone, reason)
        return

    # 4) Understand via Claude, then post-extraction guardrails
    menu = shop.get_menu()
    order = brain.extract_order(text, menu)
    if order.get("customer_name"):
        c = shop.get_customer(phone)
        c["name"] = order["customer_name"]
        shop._save_customer(c)
    allowed, reason = shop.record_customer_intent(phone, order["intent"])
    if not allowed:
        print("suppressed", phone, reason)
        return
    if order["intent"] != "order" or not order["items"]:
        try:
            reply = brain.write_grounded_reply(text, menu, order["intent"])
        except Exception:
            names = ", ".join(m["name"] for m in menu[:5])
            reply = f"Hi! Welcome to {shop.SHOP_NAME}. Today we have: {names}. What can I get for you?"
        send_text(phone, reply)
        return

    # 5) Price in Python, reply by Claude, slots as a list
    pricing = shop.price(order, phone)
    if not pricing["lines"]:
        names = ", ".join(m["name"] for m in menu[:5])
        send_text(phone, f"Sorry, we don't have that on today's {shop.SHOP_NAME} menu. Today we have: {names}.")
        return
    blocked = shop.limit_error(pricing, phone)
    if blocked:
        print("limit:", phone, blocked)
        send_text(phone, blocked)
        return
    order_id = shop.save_order(phone, order, pricing)
    reply = brain.write_reply(order, pricing, shop.get_customer(phone), text)
    send_slots(phone, order_id, reply, shop.slots_today())


def _web_user(raw: str) -> str:
    """Web chat identity: 'owner' -> web-owner, otherwise web-<digits of the phone typed in>."""
    if raw == "owner":
        return WEB_OWNER
    digits = re.sub(r"\D", "", raw or "")[:20]
    return f"web-{digits or 'guest'}"


# ---------- FastAPI: web chat + WhatsApp webhook ----------
@app.function(image=web_image, secrets=secrets)
@modal.asgi_app()
def web():
    from fastapi import FastAPI, Request
    from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse

    import webchat

    api = FastAPI()

    def _new_msg(user: str, **kw) -> dict:
        return {"id": uuid.uuid4().hex, "from": _web_user(user), **kw}

    @api.get("/logo.png")
    def dot_logo():
        for candidate in (Path("/root/static/dot-logo.png"), Path(__file__).with_name("static") / "dot-logo.png"):
            if candidate.exists():
                return FileResponse(candidate, media_type="image/png")
        return PlainTextResponse("not found", status_code=404)

    @api.get("/", response_class=HTMLResponse)
    def customer_page():
        return webchat.page(owner=False)

    @api.get("/owner", response_class=HTMLResponse)
    def owner_page():
        return webchat.page(owner=True)

    @api.post("/api/new-chat")
    def new_chat(body: dict):
        import shop
        user = body.get("user", "")
        c = shop.reset_chat(_web_user(user))
        return {"ok": True, "muted": bool(c.get("muted"))}

    @api.post("/api/send")
    async def web_send(body: dict):
        user = body.get("user", "")
        choice = body.get("choice")
        if choice:
            if user == "owner" and isinstance(choice, str):
                action, separator, order_id = choice.partition(":")
                alias = {"ok": "accepted", "no": "rejected"}.get(action)
                if alias and separator and order_id.isdecimal():
                    choice = f"{alias}:{order_id}"
            msg = _new_msg(user, type="interactive", interactive={"button_reply": {"id": choice}})
        else:
            msg = _new_msg(user, type="text", text={"body": str(body.get("text", ""))[:2000]})
        await process_message.spawn.aio(msg)
        return {"ok": True}

    @api.post("/api/voice")
    async def web_voice(request: Request, user: str):
        audio = await request.body()
        if not audio or len(audio) > 10_000_000:
            return {"ok": False}
        await process_message.spawn.aio(_new_msg(user, type="audio", audio={"bytes": audio}))
        return {"ok": True}

    @api.get("/api/inbox")
    async def web_inbox(user: str):
        return await outbox.get_many.aio(50, block=False, partition=_web_user(user))

    # ----- owner tools: upload today's menu (Excel/CSV), list orders, reset the demo -----
    @api.post("/api/menu")
    async def upload_menu(request: Request, filename: str):
        import shop
        summary = shop.import_file(await request.body(), filename)
        return {"ok": True, "summary": summary, "menu": shop.get_menu()}

    @api.get("/api/menu")
    def show_menu():
        import shop
        return shop.get_menu()

    @api.post("/api/sync")
    def sync():
        import shop
        return {"ok": True, "summary": shop.sync_sheet() if shop.SHEET_ID else "no SHEET_ID set",
                "menu": shop.get_menu()}

    @api.get("/api/orders")
    def show_orders():
        import shop
        return shop.list_orders()

    # ----- for the Devin agents -----
    @api.post("/api/status")
    def change_status(body: dict):
        """Owner assistant: {"order_id": 12, "status": "READY", "reason": ""} -> customer + owner notified."""
        result = apply_status(int(body["order_id"]), str(body["status"]), str(body.get("reason", "")))
        return {"ok": "->" in result, "result": result}

    @api.get("/api/sheet-rows")
    def rows():
        """Sheet manager: all orders in the tracker's exact column order; upsert by Order ID."""
        import shop
        return {"columns": shop.SHEET_COLUMNS, "rows": shop.sheet_rows()}

    @api.get("/api/devin")
    def devin_status():
        """Which Devin agent connections are configured (no secrets shown)."""
        import devin
        return devin.configured()

    @api.get("/api/summary")
    def get_summary():
        import shop
        return {"summary": shop.summary(), "open": shop.open_orders()}

    @api.get("/api/workflow/status")
    def workflow_status():
        import shop
        orders = shop.list_orders()
        counts = {"awaiting_slot": 0, "new": 0, "accepted": 0, "ready": 0, "done": 0, "rejected": 0}
        for o in orders:
            s = o.get("status", "")
            counts[s] = counts.get(s, 0) + 1
        return {
            "shop": shop.SHOP_NAME,
            "menu_count": len(shop.get_menu()),
            "orders_total": len(orders),
            "counts": counts,
            "sheet_rows": len(shop.sheet_rows()),
            "guardrails": {"spam_limit": shop.SPAM_LIMIT, "thank_you_stop": True, "grounded": True},
        }

    @api.post("/api/reset")
    def reset():
        import shop
        return {"ok": True, "summary": shop.reset_demo()}

    @api.get("/webhook")
    def verify(request: Request):
        q = request.query_params
        if q.get("hub.mode") == "subscribe" and q.get("hub.verify_token") == os.environ.get("VERIFY_TOKEN"):
            return PlainTextResponse(q.get("hub.challenge"))
        return PlainTextResponse("forbidden", status_code=403)

    @api.post("/webhook")
    async def incoming(request: Request):
        data = await request.json()
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                for msg in change.get("value", {}).get("messages", []):
                    await process_message.spawn.aio(msg)  # answer Meta fast, work runs as its own Modal job
        return {"ok": True}

    @api.get("/health")
    def health():
        return {"shopagent": "up", "whatsapp": _wa_enabled()}

    return api
