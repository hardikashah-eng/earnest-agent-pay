import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from earnest import Gateway, ValidationError
from earnest.backends.mock import MockBackend
from earnest.calibration import value_calibration
from earnest.cli import main
from earnest.insights import TransactionStore
from earnest.ledger import Ledger
from earnest.simulate import FakeClock
from test_shadow import CARD, tx

NOW = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)


def at(day):
    return (NOW + timedelta(days=day)).isoformat()


def request(amount=20, **kwargs):
    return {"agent_id": "agent", "mandate_id": "m1", "amount": amount, "merchant": "target.com",
            "category": "household", "reason": "fixture", **kwargs}


def seed(gw, cap, approval="auto"):
    gw.set_profile({"user_id": "u", "novelty": 1, "min_confidence": 0})
    gw.add_mandate({"id": "m1", "user_id": "u", "intent": "household supplies",
                    "task_type": "shopping", "budget": {"max": cap}, "approval": approval})
    gw.ledger.add_points("u", "agent", "shopping", "seed", 60, None, NOW)


class ReviewControls(unittest.TestCase):
    def test_preview_cli_compares_without_provider_or_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "data.db")
            gw = Gateway(Ledger(db), clock=lambda: NOW)
            seed(gw, 100)
            store = TransactionStore(gw.ledger.db)
            store.add("u", [tx(1, NOW.date(), amount=10.0)], "manual", CARD)
            before = "\n".join(gw.ledger.db.iterdump())
            candidate = Path(tmp) / "policy.json"
            candidate.write_text('{"hard_rules":["no_new_merchants"]}')
            out = io.StringIO()
            with redirect_stdout(out), patch("earnest.cli._backend_from_env", side_effect=AssertionError):
                self.assertEqual(main(["--db", db, "shadow", "preview", "--user", "u", "--card", CARD,
                                       "--candidate", str(candidate)]), 0)
            result = json.loads(out.getvalue())
            self.assertEqual(result["transitions"]["approved"]["denied"], 1)
            self.assertEqual(sum(result["baseline"].values()), result["purchases"])
            self.assertEqual(sum(result["candidate"].values()), result["purchases"])
            self.assertEqual("\n".join(gw.ledger.db.iterdump()), before)
            with self.assertRaises(ValidationError):
                gw.shadow_replay("u", CARD, candidate={"autonomy": float("nan")})

    def test_preview_rejects_unknown_hard_rule_names(self):
        gw = Gateway(clock=lambda: NOW)
        seed(gw, 100)
        for rules in (["no_new_merchant"], ["no_new_merchants", "no_internationl"]):
            with self.subTest(rules=rules), self.assertRaisesRegex(ValidationError, "hard_rules has unknown values"):
                gw.shadow_replay("u", CARD, candidate={"hard_rules": rules})
        TransactionStore(gw.ledger.db).add("u", [tx(1, NOW.date(), amount=10.0)], "manual", CARD)
        with self.assertRaisesRegex(ValidationError, "no_new_merchant"):
            gw.shadow_replay("u", CARD, candidate={"hard_rules": ["no_new_merchant"]})
        self.assertTrue(gw.shadow_replay("u", CARD, candidate={"hard_rules": []})["preview_only"])

    def test_non_mock_approval_rechecks_remaining_mandate_budget(self):
        class SimulatedProvider(MockBackend):
            name = "simulated-provider"

        backend = SimulatedProvider()  # Different backend type; never contacts a payment service.
        gw = Gateway(backend=backend, clock=lambda: NOW)
        seed(gw, 30, "always")
        first, second = [gw.request_spend(request()).request_id for _ in range(2)]
        self.assertEqual(gw.resolve(first, approve=True).status, "approved")
        with self.assertRaisesRegex(ValidationError, "remaining mandate budget"):
            gw.resolve(second, approve=True)
        self.assertEqual(gw.ledger.get_request(second)["status"], "escalated")
        self.assertFalse(gw.ledger.approvals(second))
        self.assertEqual(len(backend.cards), 1)
        self.assertEqual(gw.ledger.spent_on_mandate("m1"), 20)
        self.assertEqual(gw.resolve(second, approve=False).status, "denied")

    def test_chronological_calibration_excludes_late_reviews_and_hides_thin_scores(self):
        def row(day, review, category="home", forecast=8, actual=6):
            return dict(category=category, purchased_at=at(day), forecast_at=at(day),
                        reviewed_at=at(review) if review is not None else None, forecast=forecast, review=actual)
        rows = [row(0, 1), row(2, 3), row(4, 9, actual=2), row(6, 7), row(7, 8),
                row(8, 22), row(7, 8, "travel")]
        out = value_calibration(rows, at(5), at(20), 2)
        home, travel = out["cohorts"]
        self.assertEqual((home["train_pairs"], home["test_pairs"], home["test_purchases"]), (2, 2, 3))
        self.assertEqual(home["held_out_bias"], 2)
        self.assertEqual(home["adjusted_held_out_mae"], 0)
        self.assertEqual(travel["status"], "thin_cohort")
        self.assertNotIn("held_out_bias", travel)

    def test_calibration_cli_reads_actual_ledger_reviews(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "data.db")
            clock = FakeClock(NOW)
            gw = Gateway(Ledger(db), clock=clock)
            seed(gw, 100)
            purchase = gw.request_spend(request(evaluation={"solves": 8}))
            self.assertEqual(purchase.status, "approved")
            clock.now += timedelta(days=1)
            gw.review_purchase(purchase.request_id, {"solves": 7})
            out = io.StringIO()
            with redirect_stdout(out), patch("earnest.cli._backend_from_env", side_effect=AssertionError):
                self.assertEqual(main(["--db", db, "eval", "calibration", "--user", "u", "--agent", "agent",
                                       "--cutoff", at(-1), "--as-of", at(5)]), 0)
            self.assertEqual(json.loads(out.getvalue())["cohorts"][0]["test_purchases"], 1)

    def test_simultaneous_mock_requests_reserve_at_most_mandate_cap(self):
        self._race(manual=False)

    def test_simultaneous_mock_approvals_recheck_mandate_balance(self):
        self._race(manual=True)

    def _race(self, manual):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "data.db")
            workers = [Gateway(Ledger(db), clock=lambda: NOW) for _ in range(2)]
            seed(workers[0], 30, "always" if manual else "auto")
            if manual:
                pending = [gw.request_spend(request()).request_id for gw in workers]
            barrier = Barrier(2, timeout=5)

            def run(i):
                barrier.wait()
                try:
                    return (workers[i].resolve(pending[i], approve=True) if manual
                            else workers[i].request_spend(request())).status
                except ValidationError as exc:
                    self.assertIn("remaining mandate budget", str(exc))
                    return "denied_budget"
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(run, range(2)))
            self.assertEqual(results.count("approved"), 1)
            self.assertEqual(sum(len(w.backend.cards) for w in workers), 1)
            self.assertEqual(workers[0].ledger.spent_on_mandate("m1"), 20)

    def test_duplicate_outcome_does_not_duplicate_hold_or_points(self):
        gw = Gateway(clock=lambda: NOW)
        seed(gw, 100)
        gw.open_account("u", "agent", allowance=50)
        d = gw.request_spend(request())
        record = {"request_id": d.request_id, "verdict": "accepted"}
        self.assertEqual(d.status, "approved")
        gw.report_outcome(record)
        score = gw.limits("u", "agent", "shopping")["score"]
        with self.assertRaisesRegex(ValidationError, "already reported"):
            gw.report_outcome(record)
        self.assertEqual(gw.limits("u", "agent", "shopping")["score"], score)
        holds = [e for e in gw.ledger.entries_for_request(d.request_id) if e["kind"] == "hold"]
        self.assertEqual([e["amount"] for e in holds], [-20])
