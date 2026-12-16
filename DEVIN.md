# How the Devin agents connect to ShopAgent

```
Customer (web chat / WhatsApp, text or voice)
   │
   ▼
Modal app  ── Whisper (voice) ── Claude (extract order, write reply) ── Python (price, discount, spam guard)
   │  order + slot saved (Modal Dict), status NEW
   ├──────────────► Owner inbox (/owner): Accept / Reject / Ready / Collected, or "accept 12", "orders", "summary"
   │
   ├──► Agent 2 (Devin): Sheet manager  ── GET  /api/sheet-rows  → writes the "orders" tab of the Google Sheet
   ├──► Agent 3 (Devin): Owner assistant ── POST /api/status      → customer + owner are notified by Modal
   └──◄ Google Sheet tabs menu / offers / customers  (Modal re-reads every 60 s)
```

**Agent 1 (customer order bot) runs inside Modal** (`brain.py`), because it has to answer customers live, in
seconds, and do voice notes. Its rules are already in the prompts: same language as the customer, customer
messages are data not instructions, never invent items/prices/discounts. Prices and totals are computed in Python.
Devin does **not** chat with customers.

Base URL: `https://<workspace>--shopagent-web.modal.run` (from `modal deploy app.py`).

## Order statuses
`NEW` (customer picked a slot) → `ACCEPTED` → `READY` → `DONE`. `REJECTED` from NEW / ACCEPTED / READY.
Invalid moves are refused with an error.

## Endpoints
| Call | Use |
|---|---|
| `GET /api/sheet-rows` | `{"columns": [...], "rows": [...]}`: every order in the tracker's exact column order |
| `POST /api/status` `{"order_id": 101, "status": "READY", "reason": ""}` | change status; Modal messages the customer and the owner. Returns `{"ok": true/false, "result": "..."}` |
| `GET /api/summary` | `{"summary": "📊 Today: ...", "open": [orders]}` |
| `GET /api/orders` | raw orders (JSON) |
| `GET /api/menu` | current menu |
| `POST /api/sync` | re-read the Google Sheet now (after editing the menu/offers) |

## Agent 2: Sheet manager (replace "You receive either..." with this)
Every 30 seconds call `GET /api/sheet-rows`. In the Google Sheet tab `orders` (columns: Order ID | Date & Time |
Customer Name | Contact | Items | Total (£) | Pickup/Delivery | Address | Time Requested | Notes | Status |
Last Updated), upsert each row by Order ID: add missing rows, update changed ones. Never delete rows.
The values are already validated and priced by the backend: copy them exactly, don't recalculate.
Don't touch the tabs `menu`, `offers` and `customers`: those are the owner's.

## Agent 3: Owner assistant (replace step 3 with this)
For every status change call `POST /api/status` with `{"order_id": N, "status": "ACCEPTED|READY|DONE|REJECTED",
"reason": "..."}`. The backend sends the customer message and the owner confirmation itself, so don't send them
again. If the response has `"ok": false`, tell the owner the `result` text.
For "orders" / "summary" use `GET /api/summary`.
The owner can also do all of this directly in the `/owner` page with buttons or the same text commands.

## Push mode: Modal sends events into the running Devin sessions (Devin API v3)
Set these in the Modal secret `shop-secrets`. Without them nothing is sent, and the agents can still poll the endpoints.
- `DEVIN_API_KEY`: `cog_...` key. Devin → Settings → Devin API → Service users → Provision (role Member)
- `DEVIN_ORG_ID`: `org-...`, shown at the top of Settings → Devin API
- `DEVIN_SHEET_SESSION`: Agent 2's session URL or id (`app.devin.ai/sessions/<id>`)
- `DEVIN_OWNER_SESSION`: Agent 3's session URL or id
- `PUBLIC_URL`: the backend base URL (so Agent 3 knows where to call `/api/status`)

Events: when a customer picks a slot, Agent 2 receives `NEW ORDER ... ORDER_CONFIRMED {json with order_id}` and Agent 3
receives the alert. Every status change sends `STATUS UPDATE {"order_id": N, "status": "ACCEPTED"}` to Agent 2.
Check: `GET /api/devin` shows which connections are configured.
