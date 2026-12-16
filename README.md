# ShopAgent: an AI order assistant for small shops

Customers of a florist or butcher message on WhatsApp, by text or voice note. The agent:
1. turns a voice note into text (Whisper on a Modal GPU, VAD removes noise),
2. pulls the order out against today's menu (Claude, structured JSON),
3. goes silent if someone sends more than 5 non-order messages in a row (spam guard),
4. calculates the price and discount for the customer's tier (new / regular / rare) in Python,
5. writes a short, warm reply and offers click & collect slots,
6. alerts the owner when the customer picks a slot, and notifies the customer as the owner updates the order.

## What runs where
| Step | Where |
|---|---|
| Webhook (FastAPI) | Modal `@asgi_app` |
| Each incoming message | its own Modal job (`process_message.spawn`) |
| Voice to text | Modal GPU (T4), faster-whisper |
| Understanding + reply | Claude (`claude-opus-5-5`, low effort) |
| Menu, offers, customers, orders | Supabase |

## Setup (about 15 minutes)
1. **Supabase**: create a project, run `schema.sql` in the SQL editor, and copy the URL and the service key.
2. **Meta**: developers.facebook.com → Create app → Business → add WhatsApp. Copy the test `PHONE_NUMBER_ID` and the temporary token. Add the team's phones as recipients.
3. **Modal**:
   ```bash
   pip install modal && modal setup
   modal secret create shop-secrets \
     ANTHROPIC_API_KEY=... WHATSAPP_TOKEN=... PHONE_NUMBER_ID=... \
     VERIFY_TOKEN=any-string OWNER_PHONE=447700900000 WHATSAPP_APP_SECRET=... \
     BUSINESS_NAME="My shop" SHEET_MANAGER_URL=https://... \
     SUPABASE_URL=... SUPABASE_KEY=...
   modal serve app.py
   ```
4. In Meta → WhatsApp → Configuration, set the webhook URL to `<modal url>/webhook` and the verify token to `VERIFY_TOKEN`. Subscribe to `messages`.
5. **Owner phone:** send any message to the test number first. Meta only allows free-form messages within 24h of the person writing to the bot.

Use the Meta app secret (not the webhook verify token or access token) for `WHATSAPP_APP_SECRET`.
`SHEET_MANAGER_URL` must accept a POST with JSON `{"order_id": 12, "status": "ACCEPTED"}` and respond with a 2xx status. Orders stay unchanged if the endpoint is not configured.

For an existing Supabase project, apply the following instead of rerunning `schema.sql`:

```sql
alter table orders add column if not exists fulfillment_type text default 'pickup';
alter table orders add column if not exists rejection_reason text;
update orders set status = case status
  when 'pending_owner' then 'NEW'
  when 'confirmed' then 'ACCEPTED'
  when 'declined' then 'REJECTED'
end
where status in ('pending_owner', 'confirmed', 'declined');
```

## Owner commands

From the configured owner number, send text or a voice note: `accept 12`, `ready 12`,
`done 12`, or `reject 12 sold out`. Use `orders` for open orders and `summary` for today's
totals (UTC). New orders are flagged at 3 orders from the same phone within 10 minutes or
a first order of £100 or more. Override those defaults with `SUSPICIOUS_ORDER_COUNT`,
`SUSPICIOUS_WINDOW_MINUTES`, and `SUSPICIOUS_FIRST_ORDER_TOTAL`.

## Owner dashboard

Run `python owner_server.py` and open [http://localhost:8080/owner](http://localhost:8080/owner).
The page polls the order backend every three seconds. Confirm and Decline update pending orders.
Set `PORT` or `BACKEND_URL` to override the defaults. The local server relays API calls without
requiring browser CORS access. You can also open `owner.html` directly if the backend allows CORS,
or point it to a different backend with `?api=https://…`.

Use the proxy on a trusted network only. It exposes order data and owner actions without adding
authentication; do not publish it as-is.

## Test the brain locally
```bash
pip install anthropic pydantic
python brain.py
```

## Files
- `app.py`: webhook, WhatsApp sending, Whisper, the agent workflow (Person A)
- `brain.py`: Claude extraction and reply (Person B)
- `shop.py`: Supabase, pricing, tiers, spam guard, slots (Person C)
- `schema.sql`: tables and demo menu/offers
