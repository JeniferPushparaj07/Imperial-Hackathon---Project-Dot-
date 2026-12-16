import hmac
import os
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import anthropic
import httpx
from fastapi.testclient import TestClient

import app
import brain
import shop


OWNER = "100"
CUSTOMER = "200"
SHEET_URL = "https://sheet.example/orders"
ORDER = {
    "id": 12, "phone": CUSTOMER, "status": "NEW", "items": [{"name": "Roses", "qty": 2}],
    "total": 120, "slot": "11:00", "notes": "Leave a card", "fulfillment_type": "delivery",
}


class OwnerParserTests(unittest.TestCase):
    def test_common_commands_need_no_model(self):
        with patch.object(brain, "_get_client") as client:
            for text, action, order_id, reason in (
                ("accept 12", "accept", 12, None), ("OK 12", "accept", 12, None),
                ("yes 12", "accept", 12, None), ("ready 12", "ready", 12, None),
                ("done 12", "done", 12, None), ("collected 12", "done", 12, None),
                ("reject 12 sold out", "reject", 12, "sold out"),
                ("orders", "orders", None, None), ("what’s open?", "orders", None, None),
                ("summary", "summary", None, None), ("how's today?", "summary", None, None),
                ("Please change the price of order 12", "edit_order", None, None),
                ("ready", "ready", None, None), ("reject #12", "reject", 12, None),
                ("please accept order #12.", "accept", 12, None),
                ("", "unclear", None, None),
            ):
                with self.subTest(text=text):
                    self.assertEqual(
                        brain.parse_owner_command(text),
                        {"action": action, "order_id": order_id, "reason": reason},
                    )
            client.assert_not_called()

    @patch.object(brain, "_get_client")
    def test_casual_commands_cannot_guess_order_or_reason(self, client):
        parse = client.return_value.messages.parse
        parse.return_value = SimpleNamespace(
            stop_reason="end_turn", parsed_output=brain.OwnerCommand(action="ready", order_id=12),
        )
        for text, expected in (
            ("Would you let them know order #12 is good to go?", 12),
            ("Will it be ready in 12 minutes?", None),
            ("Could you mark #13 ready?", None),
            ("Ready for #12 and #13?", None),
        ):
            with self.subTest(text=text):
                parse.return_value.parsed_output.order_id = 12
                self.assertEqual(brain.parse_owner_command(text)["order_id"], expected)
        parse.return_value.parsed_output = brain.OwnerCommand(action="reject", order_id=12, reason="sold out")
        self.assertIsNone(brain.parse_owner_command("Please turn down order 12")["reason"])
        parse.return_value.parsed_output = None
        self.assertEqual(brain.parse_owner_command("Hello")["action"], "unclear")
        parse.side_effect = anthropic.APIConnectionError(request=httpx.Request("POST", "https://example.com"))
        self.assertEqual(brain.parse_owner_command("Can you hear me?")["action"], "unclear")


class AppTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"OWNER_PHONE": OWNER, "BUSINESS_NAME": "Dot Co", "SHEET_MANAGER_URL": SHEET_URL})
        env.start()
        self.addCleanup(env.stop)

    def test_new_alert_exact_text(self):
        self.assertEqual(
            app.format_new_order_alert(ORDER, {"name": "Sam"}, ["Very large first order"]),
            '🛒 NEW ORDER #12\n2× Roses\nTotal: £120.00\nCustomer: Sam (200)\n'
            'delivery at 11:00\nNotes: Leave a card\nReply "accept 12" or "reject 12 reason"\n'
            '⚠️ Suspicious: Very large first order',
        )

    def test_alert_without_notes_or_flags(self):
        alert = app.format_new_order_alert({**ORDER, "notes": "  ", "fulfillment_type": None}, {})
        self.assertNotIn("Notes:", alert)
        self.assertNotIn("Suspicious:", alert)
        self.assertIn("Customer: Unknown (200)\npickup at 11:00", alert)

    def test_customer_status_templates(self):
        expected = {
            "ACCEPTED": "✅ Your order #12 has been accepted and is being prepared.",
            "READY": "🎉 Your order #12 is ready for delivery!",
            "DONE": "Thanks for ordering from Dot Co! See you soon.",
            "REJECTED": "Sorry, we can't fulfil order #12 (sold out). Please message us if you'd like to change it.",
        }
        for status, message in expected.items():
            with self.subTest(status=status):
                self.assertEqual(app.customer_status_message(ORDER, status, "sold out"), message)
        self.assertEqual(
            app.customer_status_message({"id": 12}, "READY"), "🎉 Your order #12 is ready for pickup!",
        )

    @patch.object(app.httpx, "post")
    def test_sheet_manager_payload(self, post):
        payload = {"order_id": 12, "status": "ACCEPTED"}
        self.assertEqual(app.notify_sheet_manager(12, "ACCEPTED"), payload)
        post.assert_called_once_with(SHEET_URL, json=payload, timeout=20)
        post.return_value.raise_for_status.assert_called_once_with()

    @patch.object(app, "send_text")
    @patch.object(app, "notify_sheet_manager")
    @patch.object(shop, "set_status", return_value=True)
    @patch.object(shop, "get_order", return_value=ORDER)
    def test_status_change_sends_notifications_in_order(self, get_order, update, sheet, send):
        events = Mock()
        for name, mocked in (("get", get_order), ("update", update), ("sheet", sheet), ("send", send)):
            events.attach_mock(mocked, name)
        app.apply_status_change(12, "REJECTED", "sold out")
        self.assertEqual(events.mock_calls, [
            call.get(12), call.update(12, "REJECTED", "sold out"), call.sheet(12, "REJECTED"),
            call.send(CUSTOMER, app.customer_status_message(ORDER, "REJECTED", "sold out")),
            call.send(OWNER, "Order #12 -> REJECTED. Customer notified."),
        ])

    @patch.object(app, "send_text")
    @patch.object(app, "notify_sheet_manager")
    @patch.object(shop, "set_status", return_value=True)
    @patch.object(shop, "get_order")
    def test_status_change_failure_replies(self, get_order, update, sheet, send):
        get_order.return_value = None
        app.apply_status_change(12, "READY")
        send.assert_called_once_with(OWNER, "Order #12 not found.")
        update.assert_not_called()
        sheet.assert_not_called()

        get_order.return_value = ORDER
        send.reset_mock()
        app.apply_status_change(12, "NEW")
        send.assert_called_once_with(OWNER, "Order #12 is already NEW.")
        update.assert_not_called()

        send.reset_mock()
        with patch.dict(os.environ, {"SHEET_MANAGER_URL": ""}):
            app.apply_status_change(12, "READY")
        send.assert_called_once_with(OWNER, "No status change: the sheet manager isn't configured.")
        update.assert_not_called()

        send.reset_mock()
        sheet.side_effect = httpx.ConnectError("offline")
        app.apply_status_change(12, "READY")
        send.assert_called_once_with(OWNER, "Order #12 -> READY. Sheet update failed; customer not notified.")

        send.reset_mock()
        sheet.side_effect = None
        send.side_effect = [httpx.ConnectError("offline"), None]
        app.apply_status_change(12, "READY")
        self.assertEqual(send.call_args_list[-1], call(OWNER, "Order #12 -> READY. Customer notification failed."))

    @patch.object(app, "send_text")
    @patch.object(app, "apply_status_change")
    def test_owner_status_commands_and_clarification(self, update, send):
        for text, status, reason in (
            ("accept 12", "ACCEPTED", None), ("ready 12", "READY", None),
            ("collected 12", "DONE", None), ("reject 12 sold out", "REJECTED", "sold out"),
        ):
            app.handle_owner_message(text)
            update.assert_called_with(12, status, reason)
        update.reset_mock()
        for text, message in (
            ("accept", "Which order? Please include the order number."),
            ("reject 12", "Why reject order #12? Please include a reason."),
            ("Edit the price", "I can't change prices or order contents. Please edit the sheet or ask the customer to reorder."),
            ("", "I didn't catch that. What would you like me to do?"),
        ):
            app.handle_owner_message(text)
            send.assert_called_with(OWNER, message)
        update.assert_not_called()

    @patch.object(app, "send_text")
    @patch.object(shop, "list_open_orders")
    @patch.object(shop, "daily_summary")
    def test_owner_list_and_summary(self, summary, orders, send):
        orders.return_value = [
            {"id": 12, "status": "NEW"}, {"id": 14, "status": "ACCEPTED"}, {"id": 17, "status": "READY"},
        ]
        app.handle_owner_message("what's open?")
        send.assert_called_with(OWNER, "#12 · NEW\n#14 · ACCEPTED\n#17 · READY")
        orders.return_value = []
        app.handle_owner_message("orders")
        send.assert_called_with(OWNER, "No open orders.")
        summary.return_value = {"order_count": 5, "revenue": 150, "best_seller": "Roses", "open_orders": 3}
        app.handle_owner_message("how's today?")
        send.assert_called_with(OWNER, "Today: 5 orders · £150.00 revenue\nBest seller: Roses · Open: 3")

    @patch.object(app, "send_text")
    @patch.object(shop, "check_suspicious", return_value=["Very large first order"])
    @patch.object(shop, "get_customer", return_value={"name": None})
    @patch.object(shop, "set_slot")
    def test_slot_reply_alerts_owner_only_for_valid_new_order(self, set_slot, customer, flags, send):
        message = {
            "from": CUSTOMER, "type": "interactive", "contact_name": "Sam",
            "interactive": {"list_reply": {"id": "slot:12:11:00"}},
        }
        set_slot.side_effect = [ORDER, None]
        app.process_message.local(message)
        set_slot.assert_called_once_with(12, "11:00", CUSTOMER)
        flags.assert_called_once_with(ORDER, {"name": "Sam"})
        expected = [
            call(CUSTOMER, "Got it, 11:00 it is! Waiting for the shop to confirm 💌"),
            call(OWNER, app.format_new_order_alert(ORDER, {"name": "Sam"}, flags.return_value)),
        ]
        self.assertEqual(send.call_args_list, expected)
        send.reset_mock()
        app.process_message.local(message)
        send.assert_not_called()

        set_slot.side_effect = None
        set_slot.return_value = ORDER
        send.side_effect = [None, httpx.ConnectError("Owner alert failed")]
        with self.assertRaises(httpx.ConnectError):
            app.process_message.local(message)
        self.assertEqual(send.call_args_list, expected)

    @patch.object(app, "handle_owner_message")
    @patch.object(app, "download_media", return_value=b"audio")
    @patch.object(app, "Transcriber")
    def test_owner_text_and_voice_dispatch(self, transcriber, download, handle):
        transcriber.return_value.transcribe.remote.return_value = "done 12"
        app.process_message.local({"from": OWNER, "type": "text", "text": {"body": "yes 12"}})
        app.process_message.local({"from": OWNER, "type": "audio", "audio": {"id": "voice"}})
        download.assert_called_once_with("voice")
        self.assertEqual(handle.call_args_list, [call("yes 12"), call("done 12")])

    @patch.object(shop, "get_menu")
    @patch.object(app, "send_text")
    @patch.object(app, "apply_status_change")
    def test_only_owner_can_use_status_commands_or_legacy_buttons(self, update, send, menu):
        for text in ("accept 12", "ok 12", "yes 12", "ready 12", "done 12", "collected 12", "reject 12 sold out"):
            app.process_message.local({"from": CUSTOMER, "type": "text", "text": {"body": text}})
        for reply in ("ok:12", "no:12"):
            message = {"type": "interactive", "interactive": {"button_reply": {"id": reply}}}
            app.process_message.local({**message, "from": CUSTOMER})
        update.assert_not_called()
        send.assert_not_called()
        menu.assert_not_called()
        for reply in ("ok:12", "no:12"):
            app.process_message.local({
                "from": OWNER, "type": "interactive", "interactive": {"button_reply": {"id": reply}},
            })
        self.assertEqual(update.call_args_list, [call(12, "ACCEPTED"), call(12, "REJECTED", "unavailable")])

    @patch.object(app.process_message, "spawn")
    def test_webhook_authenticates_before_dispatch_and_forwards_contact_name(self, spawn):
        client = TestClient(app.web.local())
        body = (
            b'{"entry":[{"changes":[{"value":{"contacts":[{"wa_id":"100","profile":{"name":"Sam"}}],'
            b'"messages":[{"from":"100","type":"text","text":{"body":"accept 12"}}]}}]}]}'
        )
        with patch.dict(os.environ, {"WHATSAPP_APP_SECRET": ""}):
            self.assertEqual(client.post("/webhook", content=body).status_code, 503)
        with patch.dict(os.environ, {"WHATSAPP_APP_SECRET": "test-secret"}):
            self.assertEqual(client.post("/webhook", content=body).status_code, 403)
            digest = hmac.digest(b"test-secret", body, "sha256").hex()
            headers = {"X-Hub-Signature-256": f"sha256={digest}"}
            self.assertEqual(client.post("/webhook", content=body + b" ", headers=headers).status_code, 403)
            spawn.assert_not_called()
            self.assertEqual(client.post("/webhook", content=body, headers=headers).status_code, 200)
        spawn.assert_called_once_with({"from": OWNER, "type": "text", "text": {"body": "accept 12"}, "contact_name": "Sam"})


class ShopTests(unittest.TestCase):
    def setUp(self):
        table_patch = patch.object(shop, "_sb")
        self.db = table_patch.start().return_value
        self.addCleanup(table_patch.stop)
        self.orders = Mock()
        self.customers = Mock()
        self.db.table.side_effect = {"orders": self.orders, "customers": self.customers}.__getitem__

    def test_slot_change_is_bound_to_contact_and_unfinished_order(self):
        query = self.orders.update.return_value
        result = query.eq.return_value.eq.return_value.eq.return_value.execute.return_value
        result.data = [ORDER]
        self.assertEqual(shop.set_slot(12, "11:00", CUSTOMER), ORDER)
        self.orders.update.assert_called_once_with({"slot": "11:00", "status": "NEW"})
        query.eq.assert_called_once_with("id", 12)
        query.eq.return_value.eq.assert_called_once_with("phone", CUSTOMER)
        query.eq.return_value.eq.return_value.eq.assert_called_once_with("status", "awaiting_slot")
        result.data = []
        self.assertIsNone(shop.set_slot(12, "11:00", CUSTOMER))

    def test_accept_counts_once_and_rejection_persists_reason(self):
        update = self.orders.update.return_value.eq.return_value.in_
        result = update.return_value.execute.return_value
        result.data = [ORDER]
        with patch.object(shop, "get_customer", return_value={"orders_count": 2}):
            self.assertTrue(shop.set_status(12, "ACCEPTED"))
            result.data = []
            self.assertFalse(shop.set_status(12, "ACCEPTED"))
        update.assert_called_with("status", ("NEW",))
        self.customers.update.assert_called_once()
        fields = self.customers.update.call_args.args[0]
        self.assertEqual(fields["orders_count"], 3)
        self.assertIsNotNone(datetime.fromisoformat(fields["last_order_at"]).tzinfo)
        self.customers.update.return_value.eq.assert_called_once_with("phone", CUSTOMER)
        result.data = [ORDER]
        self.assertTrue(shop.set_status(12, "REJECTED", "sold out"))
        self.orders.update.assert_called_with({"status": "REJECTED", "rejection_reason": "sold out"})

    def test_status_changes_reject_invalid_transitions(self):
        def filtered_update(column, allowed):
            self.assertEqual(column, "status")
            rows = [ORDER] if source in allowed else []
            return Mock(execute=Mock(return_value=SimpleNamespace(data=rows)))

        self.assertFalse(shop.set_status(12, "NEW"))
        self.orders.update.assert_not_called()
        self.orders.update.return_value.eq.return_value.in_.side_effect = filtered_update
        for source, target in (
            ("awaiting_slot", "ACCEPTED"),
            ("DONE", "ACCEPTED"),
            ("DONE", "REJECTED"),
            ("REJECTED", "READY"),
            ("NEW", "DONE"),
        ):
            with self.subTest(source=source, target=target):
                self.assertFalse(shop.set_status(12, target))
        self.customers.update.assert_not_called()

    def test_get_order_and_list_open(self):
        select = self.orders.select.return_value
        row = select.eq.return_value.execute.return_value
        row.data = []
        self.assertIsNone(shop.get_order(12))
        row.data = [ORDER]
        self.assertEqual(shop.get_order(12), ORDER)
        open_query = select.in_.return_value
        open_query.order.return_value.execute.return_value.data = [ORDER]
        self.assertEqual(shop.list_open_orders(), [ORDER])
        select.in_.assert_called_once_with("status", ("NEW", "ACCEPTED", "READY"))
        open_query.order.assert_called_once_with("id")

    @patch.object(shop, "datetime", wraps=datetime)
    def test_daily_summary_uses_utc_and_excludes_rejected_sales(self, clock):
        clock.now.return_value = datetime(2026, 1, 2, 14, 30, tzinfo=timezone.utc)
        select = self.orders.select.return_value
        query = select.gte.return_value.lt.return_value.neq
        result = query.return_value.execute.return_value
        result.data = [
            ORDER,
            {**ORDER, "status": "DONE", "total": 20, "items": [{"name": "Card", "qty": 1}]},
            {**ORDER, "status": "REJECTED", "total": 400, "items": [{"name": "Tulips", "qty": 50}]},
        ]
        self.assertEqual(shop.daily_summary(), {"order_count": 3, "revenue": 140, "best_seller": "Roses", "open_orders": 1})
        select.gte.assert_called_once_with("created_at", "2026-01-02T00:00:00+00:00")
        select.gte.return_value.lt.assert_called_once_with("created_at", "2026-01-03T00:00:00+00:00")
        query.assert_called_once_with("status", "awaiting_slot")
        result.data = []
        self.assertEqual(shop.daily_summary(), {"order_count": 0, "revenue": 0.0, "best_seller": None, "open_orders": 0})

    @patch.dict(os.environ, {
        "SUSPICIOUS_WINDOW_MINUTES": "5", "SUSPICIOUS_ORDER_COUNT": "2", "SUSPICIOUS_FIRST_ORDER_TOTAL": "120",
    })
    def test_suspicious_order_thresholds_and_ordinary_order(self):
        select = self.orders.select.return_value
        result = select.eq.return_value.gte.return_value.neq.return_value.execute.return_value
        result.count = 2
        self.assertEqual(
            shop.check_suspicious(ORDER, {"orders_count": 0}),
            ["2 orders from this contact in 5 minutes", "Very large first order"],
        )
        self.orders.select.assert_called_once_with("id", count="exact", head=True)
        select.eq.assert_called_once_with("phone", CUSTOMER)
        result.count = 1
        self.assertEqual(shop.check_suspicious(ORDER, {"orders_count": 1}), [])
