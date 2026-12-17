#!/usr/bin/env python3
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RecheckReconciliationTest(unittest.TestCase):
    def test_batch_169_is_canonical_and_count_neutral(self):
        batch = json.loads((ROOT / "data/items/content-recheck-batch-169-2026-12-13.json").read_text())
        self.assertEqual(batch["reconciliation_status"], "reconciled_no_metric_delta")
        self.assertEqual(batch["reviewed_item_count"], 8)
        self.assertEqual(batch["source_bodies_inspected"], 8)
        self.assertEqual(batch["new_source_identities"], 0)
        self.assertEqual(batch["new_response_propositions"], 0)
        self.assertEqual(len(batch["canonical_identity_audit"]), 8)
        self.assertTrue(all(x["answer_eligible"] and x["has_content_evidence"] for x in batch["canonical_identity_audit"]))
        self.assertEqual(batch["metrics_actual_before"], batch["metrics_actual_after"])
        self.assertTrue(all(value == 0 for value in batch["metrics_delta_actual"].values()))


if __name__ == "__main__":
    unittest.main()
