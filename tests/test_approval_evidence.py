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
