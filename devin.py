"""Push events into the teammates' running Devin agent sessions (Devin API v3).

Secrets (all optional; without them nothing is sent):
  DEVIN_API_KEY        cog_... service-user key (Settings > Devin API > Service users)
  DEVIN_ORG_ID         org-... (top of Settings > Devin API)
  DEVIN_SHEET_SESSION  session id of Agent 2, the sheet manager   (from its URL: app.devin.ai/sessions/<id>)
  DEVIN_OWNER_SESSION  session id of Agent 3, the owner assistant
"""
import json
import os

import modal

API = "https://api.devin.ai/v3/organizations"
# Session ids created by devin_setup.py live here (they override the env vars).
sessions = modal.Dict.from_name("shopagent-devin", create_if_missing=True)


def _session_for(session_env: str) -> str:
    return sessions.get(session_env) or os.environ.get(session_env, "")


def configured() -> dict:
    return {
        "key": bool(os.environ.get("DEVIN_API_KEY")),
        "org": bool(os.environ.get("DEVIN_ORG_ID")),
        "sheet_manager": bool(_session_for("DEVIN_SHEET_SESSION")),
        "owner_assistant": bool(_session_for("DEVIN_OWNER_SESSION")),
    }


def _session_id(raw: str) -> str:
    raw = raw.strip().rstrip("/").split("/")[-1]  # accept a full session URL too
    return raw if raw.startswith("devin-") else f"devin-{raw}"


def send(session_env: str, message: str) -> str:
    """Send one message to the session named by env var session_env. Returns a short result."""
    import httpx
    key, org = os.environ.get("DEVIN_API_KEY", ""), os.environ.get("DEVIN_ORG_ID", "")
    session = _session_for(session_env)
    if not (key and org and session):
        return f"skipped ({session_env} not configured)"
    r = httpx.post(
        f"{API}/{org}/sessions/{_session_id(session)}/messages",
        headers={"Authorization": f"Bearer {key}"},
        json={"message": message},
        timeout=20,
    )
    return f"{r.status_code} {r.text[:200]}"


def order_json(o: dict) -> dict:
    """The order in Agent 1's ORDER_CONFIRMED format, plus our order id."""
    return {
        "order_id": o["id"],
        "customer_name": o.get("customer_name", ""),
        "customer_contact": o["phone"].removeprefix("web-"),
        "items": [{"name": l["name"], "qty": l["qty"], "unit_price": round(l["line_total"] / l["qty"], 2)}
                  for l in o["items"]],
        "total": o["total"],
        "discount": f"{o.get('discount_pct', 0):g}% ({o.get('tier', '')} customer)",
        "pickup_or_delivery": "pickup",
        "address": "",
        "time": o.get("slot") or "",
        "notes": o.get("notes", ""),
    }


def on_event(event: dict) -> dict:
    """new_order -> Agent 2 + Agent 3. status -> Agent 2 only (Agent 3 caused it, avoid loops)."""
    out = {}
    if event["type"] == "new_order":
        payload = json.dumps(order_json(event["order"]), ensure_ascii=False)
        out["sheet_manager"] = send(
            "DEVIN_SHEET_SESSION",
            "NEW ORDER (already validated and priced by the ShopAgent backend: use this order_id, "
            f"copy the values, do not recalculate):\nORDER_CONFIRMED\n{payload}")
        base = os.environ.get("PUBLIC_URL", "<backend url>")
        example = json.dumps({"order_id": event["order"]["id"], "status": "ACCEPTED"})
        out["owner_assistant"] = send(
            "DEVIN_OWNER_SESSION",
            "NEW ORDER was added. Alert the owner. To change its status call "
            f"POST {base}/api/status with {example}; the backend notifies the customer itself.\n{payload}")
    elif event["type"] == "status":
        out["sheet_manager"] = send(
            "DEVIN_SHEET_SESSION",
            "STATUS UPDATE\n" + json.dumps({"order_id": event["order_id"], "status": event["status"].upper()}))
    print("devin:", event["type"], out)
    return out
