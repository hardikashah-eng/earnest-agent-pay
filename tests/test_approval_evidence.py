import contextlib
import io
import json
import importlib
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from earnest.cli import main
from earnest.gateway import Gateway
from earnest.models import ValidationError


MANDATE = {"id": "test-m", "user_id": "u", "intent": "test", "task_type": "software",
           "budget": {"max": 100, "currency": "USD"}, "approval": "always"}
PARTS = {"item_cents": 2500, "tax_cents": 100, "shipping_cents": 200, "discount_cents": 300}
REQUEST = {"agent_id": "a", "mandate_id": "test-m", "amount": 25, "merchant": "amazon.com",
           "category": "software", "reason": "synthetic example", "receipt_breakdown": PARTS}


class ApprovalEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.gw = Gateway()
        self.gw.add_mandate(MANDATE)

    def test_totals_are_checked_before_even_a_mock_approval(self):
        denied = self.gw.request_spend({**REQUEST, "amount": 25.01, "ask_first": True})
        self.assertEqual(denied.to_dict()["reason_details"][0]["code"], "receipt_total_mismatch")
        self.assertIsNone(denied.credential)
        self.assertEqual(self.gw.pending("u"), [])
        with self.assertRaises(ValidationError):
            self.gw.resolve(denied.request_id, True)
        with self.assertRaises(ValidationError):
            self.gw.request_spend({**REQUEST, "receipt_breakdown": {**PARTS, "tax_cents": True}})

    def test_preview_and_approval_keep_the_same_breakdown(self):
        decision = self.gw.request_spend(REQUEST)
        self.assertEqual(decision.status, "escalated")
        self.assertEqual(self.gw.pending("u")[0]["receipt_breakdown"], PARTS)
        self.assertEqual(self.gw.resolve(decision.request_id, True).to_dict()["receipt_breakdown"], PARTS)

    def test_pending_projection_is_read_only_and_updates_when_declined(self):
        first = self.gw.request_spend(REQUEST)
        self.gw.resolve(first.request_id, True)
        pending = self.gw.request_spend(REQUEST)
        projected = self.gw.mandate_projection("u", "test-m")
        self.assertEqual((projected["approved_amount"], projected["pending_amount"],
                          projected["remaining_after_pending"]), (25, 25, 50))
        with self.assertRaises(ValidationError):
            self.gw.mandate_projection("other-user", "test-m")
        self.gw.resolve(pending.request_id, False)
        updated = self.gw.mandate_projection("u", "test-m")
        self.assertEqual((updated["approved_amount"], updated["pending_count"],
                          updated["remaining_after_pending"]), (25, 0, 75))

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "install the MCP extra for interface parity")
    def test_cli_and_mcp_have_identical_reason_export(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"EARNEST_DB": ":memory:"}):
            module = importlib.import_module("earnest.mcp_server")
            values = {**REQUEST, "amount": 25.01}
            request_file = Path(tmp, "request.json")
            request_file.write_text(json.dumps(values), encoding="utf-8")
            mandate_file = Path(tmp, "mandate.json")
            mandate_file.write_text(json.dumps(MANDATE), encoding="utf-8")
            db = ["--db", str(Path(tmp, "test.sqlite"))]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main([*db, "mandate", str(mandate_file)]), 0)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main([*db, "request", str(request_file)]), 0)
            del values["agent_id"]
            with patch.object(module, "_gateway", self.gw), patch.object(module, "AGENT_ID", "a"):
                decision = module.request_spend(**values)
            self.assertEqual(json.loads(out.getvalue())["reason_details"], decision["reason_details"])

    def test_pending_carries_across_standing_window_until_resolved(self):
        from datetime import datetime, timedelta, timezone

        now = datetime(2026, 1, 31, 23, 59, tzinfo=timezone.utc)
        gateway = Gateway(clock=lambda: now)
        gateway.add_mandate({**MANDATE, "standing": {
            "item": "Filter kit", "max_unit_price": 30, "min_interval_days": 1}})
        request = gateway.request_spend({**REQUEST, "item": "Filter kit"})
        self.assertEqual(request.status, "escalated")
        now += timedelta(days=1)
        self.assertEqual(gateway.mandate_projection("u", "test-m")["carried_pending_count"], 0)
        now += timedelta(seconds=1)
        forecast = gateway.mandate_projection("u", "test-m")
        self.assertEqual((forecast["pending_amount"], forecast["carried_pending_amount"],
                          forecast["carried_pending_count"], forecast["remaining_after_pending"]),
                         (25, 25, 1, 75))
        gateway.resolve(request.request_id, False)
        self.assertEqual(gateway.mandate_projection("u", "test-m")["carried_pending_count"], 0)

    def test_mock_estimate_and_checkout_evidence_never_claim_settlement(self):
        without_receipt = self.gw.request_spend({**REQUEST, "receipt_breakdown": None})
        self.gw.resolve(without_receipt.request_id, True)
        estimate = self.gw.mock_amount_evidence("u", without_receipt.request_id)
        self.assertEqual(estimate["request_state"], "approved")
        self.assertEqual(estimate["estimate_amount"], 25)
        self.assertIsNone(estimate["reported_checkout_cents"])
        self.assertIsNone(estimate["settled_amount"])
        self.assertEqual(estimate["settlement_state"], "not_observed")

        with_receipt = self.gw.request_spend(REQUEST)
        reported = self.gw.mock_amount_evidence("u", with_receipt.request_id, agent_id="a")
        self.assertEqual(reported["reported_checkout_cents"], 2500)
        self.assertIsNone(reported["settled_amount"])
        with self.assertRaisesRegex(ValidationError, "unknown request"):
            self.gw.mock_amount_evidence("u", with_receipt.request_id, agent_id="other-agent")
        with self.assertRaisesRegex(ValidationError, "mock-only"):
            Gateway(self.gw.ledger, backend=object()).mock_amount_evidence("u", with_receipt.request_id)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "install the MCP extra for interface parity")
    def test_localization_keys_and_amount_comparison_at_cli_and_mcp(self):
        from earnest.approval_evidence import _MESSAGES
        from earnest.ledger import Ledger

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "EARNEST_DB": ":memory:", "EARNEST_BACKEND": "mock"
        }, clear=True):
            module = importlib.import_module("earnest.mcp_server")
            path = str(Path(tmp, "test.sqlite"))
            ledger = Ledger(path)
            gateway = Gateway(ledger)
            gateway.add_mandate(MANDATE)
            gateway.set_profile({"user_id": "u", "hard_rules": ["no_subscriptions"]})

            def cli(*args):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(main(["--db", path, *args]), 0)
                return json.loads(out.getvalue())

            values = {**REQUEST, "recurring": True}
            request_file = Path(tmp, "request.json")
            request_file.write_text(json.dumps(values), encoding="utf-8")
            original = cli("request", str(request_file))
            with patch.object(module, "_gateway", gateway), patch.object(module, "AGENT_ID", "a"), \
                    patch.object(module, "USER_ID", "u"):
                with patch.dict(_MESSAGES, {"hard_rule": "Règle de dépense."}):
                    translated = module.request_spend(**{k: v for k, v in values.items() if k != "agent_id"})
                expected = cli("mock-amount-evidence", "--user", "u", original["request_id"])
                self.assertEqual(module.get_mock_amount_evidence(original["request_id"]), expected)
                with patch.object(module, "AGENT_ID", "other"):
                    self.assertEqual(module.get_mock_amount_evidence(original["request_id"])["status"], "invalid")
            self.assertIn("hard_rule:no_subscriptions", original["reasons"])
            before = {item["code"]: item["message"] for item in original["reason_details"]}
            after = {item["code"]: item["message"] for item in translated["reason_details"]}
            self.assertEqual(before.keys(), after.keys())
            self.assertNotEqual(before["hard_rule"], after["hard_rule"])
            self.assertNotIn("hard_rule:no_subscriptions", after)
            ledger.db.close()
