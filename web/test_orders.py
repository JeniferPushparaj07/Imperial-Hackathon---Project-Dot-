import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from web import app as browser
from web.orders import InvalidOrder, list_orders, parse_reply, price_order


@pytest.fixture
def draft():
    return {
        "customer_name": "Sam",
        "customer_contact": "not-verified",
        "items": [
            {"name": "butter croissant", "qty": 2, "unit_price": 0},
            {"name": "Cinnamon bun", "qty": 1, "unit_price": 3.25},
        ],
        "total": 3.25,
        "pickup_or_delivery": "pickup",
        "address": "",
        "time": "Friday at 10 am",
        "notes": "",
    }


def confirmation(draft):
    return "Thanks, Sam!\n\nORDER_CONFIRMED\n" + json.dumps(draft)


def test_separates_confirmation_from_reply(draft):
    reply, order = parse_reply(confirmation(draft))
    assert reply == "Thanks, Sam!"
    assert order.customer_name == "Sam"
    assert parse_reply("What time works for you?") == ("What time works for you?", None)


@pytest.mark.parametrize("payload", ["not JSON", "{}", '{"items": []}'])
def test_rejects_invalid_confirmation(payload):
    with pytest.raises(InvalidOrder, match="Malformed"):
        parse_reply("Thanks!\nORDER_CONFIRMED\n" + payload)


def test_reprices_using_only_configured_menu(draft):
    _, original = parse_reply(confirmation(draft))
    order, warnings = price_order(original, browser.BUSINESS)
    assert order["total"] == 8.25
    assert order["items"][0] == {"name": "Butter croissant", "qty": 2, "unit_price": 2.50}
    assert order["customer_contact"] == "web-demo"
    assert warnings == [
        "Unit price corrected for Butter croissant.",
        "Order total corrected from menu prices.",
    ]


def test_rejects_unknown_items_and_unsupported_delivery(draft):
    draft["items"][0]["name"] = "Birthday cake"
    _, order = parse_reply(confirmation(draft))
    with pytest.raises(InvalidOrder, match="Unknown menu item"):
        price_order(order, browser.BUSINESS)

    draft["pickup_or_delivery"] = "delivery"
    _, order = parse_reply(confirmation(draft))
    with pytest.raises(InvalidOrder, match="Unavailable fulfillment"):
        price_order(order, browser.BUSINESS)


def test_reports_missing_ai_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    client = TestClient(browser.app)
    assert client.get("/api/business").json()["ai_connected"] is False
    response = client.post("/api/chat", json={"messages": [{"role": "user", "content": "Hello"}]})
    assert response.status_code == 503
    assert response.json()["detail"] == "The AI key isn’t connected yet."


@pytest.mark.parametrize("workspace_id", [None, "wrkspc_example"])
def test_anthropic_workspace_and_safe_error_logging(monkeypatch, caplog, workspace_id):
    api_key = "fake-key-for-test"
    monkeypatch.setenv("ANTHROPIC_API_KEY", api_key)
    if workspace_id is None:
        monkeypatch.delenv("ANTHROPIC_WORKSPACE_ID", raising=False)
    else:
        monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", workspace_id)
    claude = MagicMock()
    claude.return_value.__enter__.return_value.messages.create.side_effect = browser.anthropic.APIError(
        f"must include the anthropic-workspace-id header (key: {api_key})",
        httpx.Request("POST", "https://api.anthropic.com/v1/messages"),
        body=None,
    )
    monkeypatch.setattr(browser.anthropic, "Anthropic", claude)

    response = TestClient(browser.app).post(
        "/api/chat", json={"messages": [{"role": "user", "content": "Hello"}]}
    )

    assert claude.call_args.kwargs["default_headers"] == (
        {"anthropic-workspace-id": workspace_id} if workspace_id else None
    )
    assert response.status_code == 502
    assert response.json()["detail"] == "The assistant is unavailable right now. Please try again."
    assert "must include the anthropic-workspace-id header (key: [REDACTED])" in caplog.text
    assert api_key not in caplog.text


def test_chat_accepts_long_history_and_suggests_reset_at_limit(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-for-test")
    claude = MagicMock()
    reply = claude.return_value.__enter__.return_value.messages.create
    reply.return_value = SimpleNamespace(
        content=[SimpleNamespace(type="text", text="What would you like to order?")],
        stop_reason="end_turn",
    )
    monkeypatch.setattr(browser.anthropic, "Anthropic", claude)
    client = TestClient(browser.app)
    messages = [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "What would you like to order?"},
    ] * 201 + [{"role": "user", "content": "Hello again"}]

    response = client.post("/api/chat", json={"messages": messages[2:]})
    assert response.status_code == 200
    reply.assert_called_once()
    assert len(reply.call_args.kwargs["messages"]) == 401

    response = client.post("/api/chat", json={"messages": messages})
    assert response.status_code == 413
    assert response.json()["detail"] == "This chat is too long. Select New chat to start again."
    reply.assert_called_once()


@pytest.mark.parametrize("incorrect_price,incorrect_total", [(True, False), (False, True), (True, True)])
def test_chat_saves_only_structured_confirmations(
    draft, monkeypatch, tmp_path, incorrect_price, incorrect_total
):
    db = tmp_path / "orders.db"
    monkeypatch.setattr(browser, "ORDERS_DB", db)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-for-test")
    draft["items"][0]["unit_price"] = 0 if incorrect_price else 2.50
    draft["total"] = 3.25 if incorrect_total else 8.25
    mismatched = confirmation(draft)
    draft["items"][0]["unit_price"] = 2.50
    draft["total"] = 8.25
    replies = iter([
        "Shall I confirm this order?", mismatched, confirmation(draft), "Thanks!\nORDER_CONFIRMED\n{}",
    ])

    class Claude:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        messages = SimpleNamespace(create=lambda **kwargs: model_reply(**kwargs))

    def model_reply(**kwargs):
        assert "Butter croissant - £2.50" in kwargs["system"]
        assert "[BUSINESS NAME]" not in kwargs["system"]
        assert kwargs["messages"][-1]["role"] == "user"
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=next(replies))],
            stop_reason="end_turn",
        )

    monkeypatch.setattr(browser.anthropic, "Anthropic", lambda **kwargs: Claude())
    client = TestClient(browser.app)
    messages = [{"role": "user", "content": "Two croissants and a bun, Sam, pickup Friday at 10 am"}]
    response = client.post("/api/chat", json={"messages": messages})
    assert response.json() == {"reply": "Shall I confirm this order?", "order": None}
    assert list_orders(db) == []

    messages += [
        {"role": "assistant", "content": response.json()["reply"]},
        {"role": "user", "content": "Yes"},
    ]
    response = client.post("/api/chat", json={"messages": messages})
    assert response.status_code == 200
    assert response.json() == {
        "reply": "The corrected total is £8.25. Shall I confirm this order?",
        "order": None,
    }
    assert list_orders(db) == []

    messages += [
        {"role": "assistant", "content": response.json()["reply"]},
        {"role": "user", "content": "Yes"},
    ]
    response = client.post("/api/chat", json={"messages": messages})
    assert response.status_code == 200
    assert response.json()["reply"] == "Thanks, Sam!"
    assert response.json()["order"]["total"] == 8.25
    records = list_orders(db)
    assert len(records) == 1
    assert records[0]["order"] == response.json()["order"]
    page = client.get("/orders")
    assert page.status_code == 200
    assert "£8.25" in page.text
    assert records[0]["warnings"] == []

    response = client.post("/api/chat", json={"messages": messages})
    assert response.status_code == 502
    assert list_orders(db) == records
