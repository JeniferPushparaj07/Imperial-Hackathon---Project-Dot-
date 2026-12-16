"""Person A: the backbone. FastAPI webhook on Modal + WhatsApp Cloud API + Whisper on GPU.

Dev:    modal serve app.py      (prints a public URL; put <URL>/webhook into Meta)
Deploy: modal deploy app.py
"""
import os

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
    import httpx
    r = httpx.post(
        f"{GRAPH}/{os.environ['PHONE_NUMBER_ID']}/messages",
        headers={"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}"},
        json={"messaging_product": "whatsapp", **payload},
        timeout=20,
    )
    print("WA send", r.status_code, r.text[:300])


def send_text(to: str, body: str):
    _wa({"to": to, "type": "text", "text": {"body": body}})


def send_slots(to: str, order_id: int, body: str, slots: list[str]):
    rows = [{"id": f"slot:{order_id}:{s}", "title": s} for s in slots[:10]]
    _wa({"to": to, "type": "interactive", "interactive": {
        "type": "list", "body": {"text": body},
        "action": {"button": "Pick a time", "sections": [{"title": "Click & collect", "rows": rows}]},
    }})


def send_owner_buttons(order: dict):
    items = ", ".join(f"{l['qty']}× {l['name']}" for l in order["items"])
    body = (f"🆕 Order #{order['id']} from {order['phone']}\n{items}\n"
            f"Total £{order['total']} · pickup {order['slot']}\nNotes: {order.get('notes') or '-'}")
    _wa({"to": os.environ["OWNER_PHONE"], "type": "interactive", "interactive": {
        "type": "button", "body": {"text": body},
        "action": {"buttons": [
            {"type": "reply", "reply": {"id": f"ok:{order['id']}", "title": "Confirm"}},
            {"type": "reply", "reply": {"id": f"no:{order['id']}", "title": "Decline"}},
        ]},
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

    phone = msg["from"]
    owner = os.environ["OWNER_PHONE"]

    # 1) Button / list replies (slot choice, owner confirm)
    if msg["type"] == "interactive":
        inter = msg["interactive"]
        reply_id = (inter.get("list_reply") or inter.get("button_reply"))["id"]
        kind, rest = reply_id.split(":", 1)
        if kind == "slot":
            order_id, slot = rest.split(":", 1)
            shop.set_slot(int(order_id), slot)
            send_text(phone, f"Got it, {slot} it is! Waiting for the shop to confirm 💌")
            send_owner_buttons(shop.get_order(int(order_id)))
        elif kind in ("ok", "no") and phone == owner:
            order_id = int(rest)
            status = "confirmed" if kind == "ok" else "declined"
            shop.set_status(order_id, status)
            o = shop.get_order(order_id)
            if status == "confirmed":
                send_text(o["phone"], f"✅ Your order #{order_id} is confirmed! See you at {o['slot']} 🌷")
            else:
                send_text(o["phone"], f"Sorry, we can't do order #{order_id} today 😔 Reply to try something else.")
            send_text(owner, f"Order #{order_id} {status}.")
        return

    if phone == owner:
        return  # owner chats are not orders

    # 2) Text or voice → text
    if msg["type"] == "text":
        text = msg["text"]["body"]
    elif msg["type"] == "audio":
        text = Transcriber().transcribe.remote(download_media(msg["audio"]["id"]))
        print("transcript:", text)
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
    order_id = shop.save_order(phone, order, pricing)
    reply = brain.write_reply(order, pricing, shop.get_customer(phone))
    send_slots(phone, order_id, reply, shop.slots_today())


# ---------- FastAPI webhook ----------
@app.function(image=web_image, secrets=secrets)
@modal.asgi_app()
def web():
    from fastapi import FastAPI, Request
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
        data = await request.json()
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                for msg in change.get("value", {}).get("messages", []):
                    process_message.spawn(msg)  # answer Meta fast, work runs as its own Modal job
        return {"ok": True}

    @api.get("/")
    def health():
        return {"shopagent": "up"}

    return api
