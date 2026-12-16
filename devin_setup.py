"""One-off: create the two Devin agent sessions (Agent 2 sheet manager, Agent 3 owner assistant)
with the Devin API, and store their ids where app.py finds them.

    modal run devin_setup.py
"""
import modal

app = modal.App("shopagent-devin-setup")
image = modal.Image.debian_slim(python_version="3.11").pip_install("httpx")
sessions = modal.Dict.from_name("shopagent-devin", create_if_missing=True)

STAY = ("This is a long-running session: after each message, do the work, reply, then WAIT for the next "
        "message. Do not end the session and do not open pull requests.")

SHEET_MANAGER = """You are the order records manager for {shop}. You maintain the order tracker. You never talk to customers.

You receive messages from the ShopAgent backend:
(a) "NEW ORDER ... ORDER_CONFIRMED {{json}}": already validated and priced by the backend. Use its order_id, copy the values, do not recalculate.
(b) "STATUS UPDATE {{"order_id": 12, "status": "READY"}}".

Tracker columns (keep exactly this order):
Order ID | Date & Time | Customer Name | Contact | Items | Total (£) | Pickup/Delivery | Address | Time Requested | Notes | Status | Last Updated
{sheet}
For a NEW ORDER: add the row with Status = NEW, items written like "2 x Red roses bouquet".
For a STATUS UPDATE: allowed statuses NEW, ACCEPTED, READY, DONE, REJECTED. Change only Status and Last Updated. If the Order ID doesn't exist, report an error and change nothing.
Never delete rows. Never make up data.
The backend's full order list is always available at GET {base}/api/sheet-rows (same columns) if you need to re-sync.

After every action, reply ONLY with this JSON:
{{"result": "added" | "updated" | "error", "order_id": 0, "row": {{...the full row...}}, "error": ""}}

{stay}"""

OWNER_ASSISTANT = """You are the personal assistant for the owner of {shop}. The owner talks to you in this chat.

1. When the backend sends "NEW ORDER was added", show the owner:
🛒 NEW ORDER #[id]
[items]
Total: £[total]
Customer: [name] ([contact])
pickup at [time]
Notes: [notes, if any]
Reply "accept [id]" or "reject [id] reason"

2. Understand the owner's commands, including casual wording:
- "accept 12" / "ok 12" / "yes 12" -> ACCEPTED
- "ready 12" -> READY
- "done 12" / "collected 12" -> DONE
- "reject 12 sold out" -> REJECTED with the reason
- "orders" / "what's open?" and "summary" / "how's today?" -> call GET {base}/api/summary and report it briefly
If a command is unclear or has no order number, ask. Never guess an order number.

3. To change a status, run:
curl -s -X POST {base}/api/status -H 'Content-Type: application/json' -d '{{"order_id": 12, "status": "ACCEPTED", "reason": ""}}'
The backend notifies the customer and updates the records itself; do not message anyone else.
If the response has "ok": false, tell the owner the "result" text. Otherwise reply "Order #12 -> ACCEPTED. Customer notified."

Rules: keep messages short. Never change prices or order contents; tell the owner to edit the menu sheet or ask the customer to reorder. Flag suspicious orders (many from one contact in a few minutes, very large first order).

{stay}"""


@app.function(image=image, secrets=[modal.Secret.from_name("shop-secrets")], timeout=120)
def create():
    import os

    import httpx
    key, org = os.environ["DEVIN_API_KEY"], os.environ["DEVIN_ORG_ID"]
    base = os.environ.get("PUBLIC_URL", "https://aida-daniyarova5--shopagent-web.us-east.modal.run").rstrip("/")
    shop = os.environ.get("SHOP_NAME", "Petal & Stem")
    sheet_id = os.environ.get("SHEET_ID", "")
    sheet = (f"Keep the tracker in the 'orders' tab of Google Sheet {sheet_id} if you have Google Sheets access; "
             "otherwise keep it as a markdown table in this chat.\n") if sheet_id else \
        "Keep the tracker as a markdown table in this chat.\n"

    agents = {
        "DEVIN_SHEET_SESSION": ("ShopAgent · Agent 2 · Order sheet manager",
                                SHEET_MANAGER.format(shop=shop, sheet=sheet, base=base, stay=STAY)),
        "DEVIN_OWNER_SESSION": ("ShopAgent · Agent 3 · Owner assistant",
                                OWNER_ASSISTANT.format(shop=shop, base=base, stay=STAY)),
    }
    for env, (title, prompt) in agents.items():
        r = httpx.post(f"https://api.devin.ai/v3/organizations/{org}/sessions",
                       headers={"Authorization": f"Bearer {key}"},
                       json={"prompt": prompt, "title": title, "tags": ["shopagent"]}, timeout=60)
        if r.status_code != 200:
            print(env, "FAILED", r.status_code, r.text[:300])
            continue
        s = r.json()
        sessions[env] = s["session_id"]
        print(f"{title}: {s['url']}  (id {s['session_id']}, status {s['status']})")
