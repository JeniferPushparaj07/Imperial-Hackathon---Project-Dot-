# ShopAgent: an AI order assistant for small shops

Customers of a florist or butcher message on WhatsApp, by text or voice note. The agent:
1. turns a voice note into text (Whisper on a Modal GPU, VAD removes noise),
2. pulls the order out against today's menu (Claude, structured JSON),
3. goes silent if someone sends more than 5 non-order messages in a row (spam guard),
4. calculates the price and discount for the customer's tier (new / regular / rare) in Python,
5. writes a short, warm reply and offers click & collect slots,
6. sends the order to the owner with Confirm / Decline buttons, then confirms to the customer.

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
     VERIFY_TOKEN=any-string OWNER_PHONE=447700900000 \
     SUPABASE_URL=... SUPABASE_KEY=...
   modal serve app.py
   ```
4. In Meta → WhatsApp → Configuration, set the webhook URL to `<modal url>/webhook` and the verify token to `VERIFY_TOKEN`. Subscribe to `messages`.
5. **Owner phone:** send any message to the test number first. Meta only allows free-form messages within 24h of the person writing to the bot.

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

## Browser demo

From the repository root, install the browser app dependencies and start the server:

```bash
python -m pip install -r web/requirements.txt
python -m uvicorn web.app:app --host 127.0.0.1 --port 8000
```

Open [the chat](http://localhost:8000) and play the customer. Set `ANTHROPIC_API_KEY`
in the server environment to enable replies (`ANTHROPIC_MODEL` is optional). If your
key requires a workspace header, set `ANTHROPIC_WORKSPACE_ID` to the Anthropic workspace
ID. No Meta accounts are needed. [Saved orders](http://localhost:8000/orders) are stored in SQLite
at `~/.dot-data/orders.db` by default; set `ORDERS_DB` to override it. This is a local
demo: the orders page has no login, so use sample data only and do not expose it publicly.

Edit `web/business.json` to replace the sample name, menu, prices, hours and
fulfillment options. Use GBP prices such as `"2.50"` and fulfillment keys `pickup`
and/or `delivery`. Set `is_sample` to `false` when replacing the sample, then restart
the server.

Run browser app tests with `python -m pip install pytest` followed by
`python -m pytest web`.
