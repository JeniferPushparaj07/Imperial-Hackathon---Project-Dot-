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


def test_sentence_count_excludes_prices_and_order_json(draft):
    draft["notes"] = "First note. Second note! Third note? Fourth note."
    assert browser.sentence_count(confirmation(draft)) == 1
    assert browser.sentence_count("The total is £2.50. Pickup is at 10! Is that OK?\nThanks") == 4


def test_sentence_count_recognizes_japanese_punctuation_without_spaces():
    reply = "こんにちは！クロワッサンは£2.50です。お持ち帰りですね。お名前を教えていただけますか？"
    assert browser.sentence_count(reply) == 4


@pytest.mark.parametrize("rewrite_complies", [True, False])
def test_chat_retries_overlong_reply_once_and_preserves_order(draft, monkeypatch, tmp_path, rewrite_complies):
    db = tmp_path / "orders.db"
    monkeypatch.setattr(browser, "ORDERS_DB", db)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-for-test")
    draft["items"][0]["unit_price"] = 2.50
    draft["total"] = 8.25
    original = "Thanks! We have your order. It’s for pickup. See you soon.\n\nORDER_CONFIRMED\n" + json.dumps(draft)
    short_reply = "Thanks! See you at pickup."
    rewritten = short_reply if rewrite_complies else "Thanks. We received the order. It is for pickup. Have a good day."
    rewritten += "\n\nORDER_CONFIRMED\n{}"
    claude = MagicMock()
    create = claude.return_value.__enter__.return_value.messages.create
    create.side_effect = [
        SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason="end_turn")
        for text in (original, rewritten)
    ]
    monkeypatch.setattr(browser.anthropic, "Anthropic", claude)
    messages = [
        {"role": "user", "content": "Two croissants and a bun, Sam, pickup Friday at 10 am"},
        {"role": "assistant", "content": "Two croissants and a bun for £8.25. Shall I confirm this order?"},
        {"role": "user", "content": "Yes"},
    ]

    response = TestClient(browser.app).post("/api/chat", json={"messages": messages})

    assert create.call_count == 2
    first, retry = (call.kwargs for call in create.call_args_list)
    assert "Hard limit: every customer-facing reply is at most 3 short sentences." in first["system"]
    assert "Keep any question and any ORDER_CONFIRMED block intact." in retry["system"]
    assert retry["messages"][-2] == {"role": "assistant", "content": original}
    assert response.status_code == 200
    expected_reply = short_reply if rewrite_complies else original.split("\n\n", 1)[0]
    assert response.json()["reply"] == expected_reply
    assert response.json()["order"]["total"] == 8.25
    assert len(list_orders(db)) == 1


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


def test_anthropic_uses_scoped_key_and_logs_errors_safely(monkeypatch, caplog):
    api_key = "fake-key-for-test"
    monkeypatch.setenv("ANTHROPIC_API_KEY", api_key)
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "unused-legacy-workspace")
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

    claude.assert_called_once_with(api_key=api_key, timeout=30, max_retries=0)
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
