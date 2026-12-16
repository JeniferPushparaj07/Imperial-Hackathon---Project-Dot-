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

import modal

app = modal.App("shopagent")
secrets = [modal.Secret.from_name("shop-secrets")]
seen = modal.Dict.from_name("shopagent-seen", create_if_missing=True)  # Meta can redeliver a message
outbox = modal.Queue.from_name("shopagent-outbox", create_if_missing=True)  # bot -> web chat messages

web_image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("fastapi[standard]", "httpx", "anthropic", "pydantic", "openpyxl")
    .add_local_python_source("brain", "shop", "webchat")
    .add_local_file("menu.xlsx", "/root/menu.xlsx")  # default menu/offers/demo customers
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


def send_owner_buttons(order: dict):
    items = ", ".join(f"{l['qty']}× {l['name']}" for l in order["items"])
    body = (f"🆕 Order #{order['id']} from {order['phone']}\n{items}\n"
            f"Total £{order['total']} · pickup {order['slot']}\nNotes: {order.get('notes') or '-'}")
    buttons = [{"id": f"ok:{order['id']}", "title": "Confirm"},
               {"id": f"no:{order['id']}", "title": "Decline"}]
    _push(WEB_OWNER, {"text": body, "choices": buttons})  # owner web inbox always gets it
    if _wa_enabled() and os.environ.get("OWNER_PHONE"):
        _wa({"to": os.environ["OWNER_PHONE"], "type": "interactive", "interactive": {
            "type": "button", "body": {"text": body},
            "action": {"buttons": [{"type": "reply", "reply": b} for b in buttons]},
        }})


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
            order_id, slot = rest.split(":", 1)
            o = shop.get_order(int(order_id))
            if o["phone"] != phone or o["status"] != "awaiting_slot":
                return
            shop.set_slot(int(order_id), slot)
            send_text(phone, f"Got it, {slot} it is! Waiting for the shop to confirm 💌")
            send_owner_buttons(shop.get_order(int(order_id)))
        elif kind in ("ok", "no") and phone in owners:
            order_id = int(rest)
            if shop.get_order(order_id)["status"] != "pending_owner":
                return send_text(phone, f"Order #{order_id} was already handled.")
            status = "confirmed" if kind == "ok" else "declined"
            shop.set_status(order_id, status)
            o = shop.get_order(order_id)
            if status == "confirmed":
                send_text(o["phone"], f"✅ Your order #{order_id} is confirmed! See you at {o['slot']} 🌷")
            else:
                send_text(o["phone"], f"Sorry, we can't do order #{order_id} today 😔 Reply to try something else.")
            send_text(phone, f"Order #{order_id} {status}.")
        return

    if phone in owners:
        return  # owner chats are not orders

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
    if not pricing["lines"]:
        names = ", ".join(m["name"] for m in menu[:5])
        send_text(phone, f"Sorry, that's not on today's menu 🌸 We have: {names}.")
        return
    order_id = shop.save_order(phone, order, pricing)
    reply = brain.write_reply(order, pricing, shop.get_customer(phone))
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
    from fastapi.responses import HTMLResponse, PlainTextResponse

    import webchat

    api = FastAPI()

    def _new_msg(user: str, **kw) -> dict:
        return {"id": uuid.uuid4().hex, "from": _web_user(user), **kw}

    @api.get("/", response_class=HTMLResponse)
    def customer_page():
        return webchat.page(owner=False)

    @api.get("/owner", response_class=HTMLResponse)
    def owner_page():
        return webchat.page(owner=True)

    @api.post("/api/send")
    async def web_send(body: dict):
        user = body.get("user", "")
        if body.get("choice"):
            msg = _new_msg(user, type="interactive", interactive={"button_reply": {"id": body["choice"]}})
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
