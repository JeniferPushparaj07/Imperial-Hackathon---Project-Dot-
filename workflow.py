"""Connected Dot agentic workflow gateway & sheet-sync helper.

Serves the Dot Customer Chat (/) and Owner Inbox (/owner) locally while
connecting live to the Modal backend (LIVE_BACKEND_URL), enforcing the
thank-you and anti-abuse guardrails at the edge and normalizing owner
confirm/decline choice payloads.

Run locally:
    .venv/bin/python workflow.py
"""
import csv
import os
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response

import guardrails
import webchat

LIVE_BACKEND_URL = os.environ.get(
    "LIVE_BACKEND_URL",
    "https://aida-daniyarova5--shopagent-web.us-east.modal.run",
).rstrip("/")

LOGO_PATH = Path(__file__).with_name("static") / "dot-logo.png"

OWNER_CHOICE_MAP = {
    "accepted": "accepted",
    "ok": "accepted",
    "confirm": "accepted",
    "yes": "accepted",
    "rejected": "rejected",
    "decline": "rejected",
    "no": "rejected",
    "ready": "ready",
    "done": "done",
    "collected": "done",
}

ALLOWED_PROXY_PATHS = {"orders", "sheet-rows", "summary", "status", "menu", "sync", "inbox"}


def _is_cross_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return False
    host = request.headers.get("host", "")
    return bool(host and urlparse(origin).netloc.lower() != host.lower())


def normalize_owner_choice(choice: str) -> str:
    """Normalize owner interactive choice IDs (e.g. ok:101 -> accepted:101) for the live backend."""
    if not choice or ":" not in choice:
        return choice
    kind, rest = choice.split(":", 1)
    mapped = OWNER_CHOICE_MAP.get(kind.strip().lower())
    return f"{mapped}:{rest}" if mapped else choice


def _safe_csv_value(v) -> str:
    """Neutralize spreadsheet formula injection on CSV export."""
    s = str("" if v is None else v)
    if s and s.lstrip(" \t\r")[:1] in ("=", "+", "-", "@"):
        return "'" + s
    if s[:1] in ("\t", "\r"):
        return "'" + s
    return s


def sync_sheet_rows_to_csv(sheet_payload: dict, csv_path: Path) -> int:
    """Upsert rows from GET /api/sheet-rows into a local CSV tracker by Order ID."""
    columns = sheet_payload.get("columns") or []
    rows = sheet_payload.get("rows") or []
    if not columns:
        return 0
    existing: dict[str, dict] = {}
    if csv_path.exists():
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                oid = str(r.get("Order ID", "")).strip()
                if oid:
                    existing[oid] = r
    for r in rows:
        oid = str(r.get("Order ID", "")).strip()
        if oid:
            existing[oid] = {c: _safe_csv_value(r.get(c, "")) for c in columns}
    ordered = sorted(existing.values(), key=lambda x: int(x["Order ID"]) if str(x["Order ID"]).isdigit() else 0)
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(ordered)
    return len(ordered)


def create_app(backend_url: str | None = None) -> FastAPI:
    base = (backend_url or LIVE_BACKEND_URL).rstrip("/")
    api = FastAPI(title="Dot Agentic Workflow & Owner Inbox")
    customer_states: dict[str, dict] = {}

    def _state(user: str) -> dict:
        key = str(user or "guest").strip().lower()
        if key not in customer_states:
            customer_states[key] = guardrails.ensure_guard_fields({})
        return customer_states[key]

    @api.get("/logo.png")
    def logo():
        if LOGO_PATH.exists():
            return FileResponse(LOGO_PATH, media_type="image/png")
        return PlainTextResponse("logo not found", status_code=404)

    @api.get("/", response_class=HTMLResponse)
    def customer_page():
        return webchat.page(owner=False)

    @api.get("/owner", response_class=HTMLResponse)
    def owner_page():
        return webchat.page(owner=True)

    @api.post("/api/new-chat")
    async def new_chat(request: Request, body: dict):
        if _is_cross_origin(request):
            return PlainTextResponse("cross-origin write forbidden", status_code=403)
        user = str(body.get("user", ""))
        st = _state(user)
        guardrails.on_new_chat(st)
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                await client.post(f"{base}/api/new-chat", json={"user": user})
        except Exception:
            pass
        return {"ok": True, "muted": bool(st.get("muted"))}

    @api.post("/api/send")
    async def send(request: Request, body: dict):
        if _is_cross_origin(request):
            return PlainTextResponse("cross-origin write forbidden", status_code=403)
        user = str(body.get("user", ""))
        payload = dict(body)

        if user == "owner":
            if payload.get("choice"):
                payload["choice"] = normalize_owner_choice(str(payload["choice"]))
        else:
            st = _state(user)
            if payload.get("choice"):
                if st.get("muted"):
                    return {"ok": True, "suppressed": True, "reason": "muted"}
                if st.get("closed"):
                    return {"ok": True, "suppressed": True, "reason": "closed_after_thanks"}
                if str(payload["choice"]).startswith("slot:"):
                    guardrails.on_slot_picked(st)
            else:
                text = str(payload.get("text", ""))
                allowed, reason = guardrails.check_incoming(st, text)
                if not allowed:
                    return {"ok": True, "suppressed": True, "reason": reason}

        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(f"{base}/api/send", json=payload)
        return Response(content=r.content, status_code=r.status_code, media_type=r.headers.get("content-type", "application/json"))

    @api.post("/api/voice")
    async def voice(request: Request, user: str):
        if _is_cross_origin(request):
            return PlainTextResponse("cross-origin write forbidden", status_code=403)
        st = _state(user)
        if st.get("muted") or st.get("closed"):
            return {"ok": True, "suppressed": True}
        data = await request.body()
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(f"{base}/api/voice", params={"user": user}, content=data)
        return Response(content=r.content, status_code=r.status_code, media_type=r.headers.get("content-type", "application/json"))

    @api.get("/api/workflow/status")
    async def workflow_status():
        async with httpx.AsyncClient(timeout=15) as client:
            health_r = await client.get(f"{base}/health")
            orders_r = await client.get(f"{base}/api/orders")
            menu_r = await client.get(f"{base}/api/menu")
            sheet_r = await client.get(f"{base}/api/sheet-rows")
        orders = orders_r.json() if orders_r.status_code == 200 else []
        menu = menu_r.json() if menu_r.status_code == 200 else []
        sheet = sheet_r.json() if sheet_r.status_code == 200 else {"rows": []}
        counts: dict[str, int] = {}
        for o in orders:
            s = o.get("status", "unknown")
            counts[s] = counts.get(s, 0) + 1
        return {
            "backend": base,
            "health": health_r.json() if health_r.status_code == 200 else {"status": health_r.status_code},
            "menu_count": len(menu),
            "orders_total": len(orders),
            "counts": counts,
            "sheet_rows": len(sheet.get("rows", [])),
            "guardrails": {
                "spam_limit": guardrails.SPAM_LIMIT,
                "thank_you_stop": True,
                "grounded": True,
                "tracked_sessions": len(customer_states),
                "muted_sessions": sum(1 for s in customer_states.values() if s.get("muted")),
                "closed_sessions": sum(1 for s in customer_states.values() if s.get("closed")),
            },
        }

    @api.api_route("/api/{path:path}", methods=["GET", "POST"])
    async def proxy_api(path: str, request: Request):
        if path not in ALLOWED_PROXY_PATHS:
            return PlainTextResponse("not found", status_code=404)
        if request.method == "POST" and _is_cross_origin(request):
            return PlainTextResponse("cross-origin write forbidden", status_code=403)
        url = f"{base}/api/{path}"
        params = dict(request.query_params)
        async with httpx.AsyncClient(timeout=25) as client:
            if request.method == "GET":
                r = await client.get(url, params=params)
            else:
                body = await request.body()
                headers = {}
                if "content-type" in request.headers:
                    headers["content-type"] = request.headers["content-type"]
                r = await client.post(url, params=params, content=body, headers=headers)
        return Response(content=r.content, status_code=r.status_code, media_type=r.headers.get("content-type", "application/json"))

    @api.get("/health")
    async def health():
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(f"{base}/health")
        data = r.json() if r.status_code == 200 else {}
        return JSONResponse({"dot": "up", "backend": base, "upstream": data})

    return api


app = create_app()

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port)
