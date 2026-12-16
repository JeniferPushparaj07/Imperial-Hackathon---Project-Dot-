# ShopAgent: an AI order assistant for small shops

## Live demo
Base URL: https://aida-daniyarova5--shopagent-web.us-east.modal.run

| Page | Link |
|---|---|
| Customer chat | [/](https://aida-daniyarova5--shopagent-web.us-east.modal.run/) |
| Owner inbox | [/owner](https://aida-daniyarova5--shopagent-web.us-east.modal.run/owner) |
| For the Devin agents | `/api/sheet-rows`, `/api/status`, `/api/summary` (see [DEVIN.md](DEVIN.md)) |

Try it: open the customer chat, enter `447700900001` (a regular customer, 10% off) or any other number (new customer, 5% off), and order by text or voice note. Accept the order in the owner inbox.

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
| Menu + offers | owner's Excel/CSV (`menu.xlsx`), uploaded on `/owner` |
| Customers, orders, spam counters | Modal Dict |
| Chat delivery | Modal Queue → web chat (WhatsApp optional) |

## Setup (about 15 minutes)
1. **Meta** (optional): developers.facebook.com → Create app → Business → add WhatsApp. Copy the test `PHONE_NUMBER_ID` and the temporary token. Add the team's phones as recipients.
2. **Modal**:
   ```bash
   pip install modal && modal setup
   modal secret create shop-secrets \
     ANTHROPIC_API_KEY=... VERIFY_TOKEN=any-string OWNER_PHONE=owner
   # optional WhatsApp: add WHATSAPP_TOKEN=... PHONE_NUMBER_ID=... OWNER_PHONE=447700900000
   modal serve app.py
   ```
3. In Meta → WhatsApp → Configuration, set the webhook URL to `<modal url>/webhook` and the verify token to `VERIFY_TOKEN`. Subscribe to `messages`.
4. **Owner phone:** send any message to the test number first. Meta only allows free-form messages within 24h of the person writing to the bot.

## Web chat (no WhatsApp needed)
`modal serve app.py` also serves a chat page: `<modal url>/` for customers (text + voice notes, slot buttons) and `<modal url>/owner` for the owner (Confirm / Decline). Same agent pipeline as WhatsApp. WhatsApp turns on when `WHATSAPP_TOKEN` and `PHONE_NUMBER_ID` are in the secret.

## Test the brain locally
```bash
pip install anthropic pydantic
python brain.py
```

## Files
- `app.py`: webhook, WhatsApp sending, Whisper, the agent workflow (Person A)
- `brain.py`: Claude extraction and reply (Person B)
- `shop.py`: Excel import, pricing, tiers, spam guard, orders in a Modal Dict
- `webchat.py`: customer chat + owner inbox page
- `menu.xlsx`: demo menu, offers, and 2 demo customers (447700900001 = regular, 447700900002 = rare)
