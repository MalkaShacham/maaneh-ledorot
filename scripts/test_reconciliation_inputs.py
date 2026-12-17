#!/usr/bin/env python3
import unittest

from reconciliation_inputs import identity_reference


class ReconciliationInputShapeTests(unittest.TestCase):
    def test_historical_integer_aid(self):
        self.assertEqual(identity_reference(528659), ("528659", None))

    def test_string_aid(self):
        self.assertEqual(identity_reference("528659"), ("528659", None))

    def test_structured_reference(self):
        self.assertEqual(
            identity_reference({"aid": 528659, "id": "hayom-yom-aid-528659"}),
            ("528659", "hayom-yom-aid-528659"),
        )

    def test_invalid_audit_value_is_ignored(self):
        self.assertEqual(identity_reference(None), ("", None))
        self.assertEqual(identity_reference([528659]), ("", None))
        self.assertEqual(identity_reference(True), ("", None))


if __name__ == "__main__":
    unittest.main()
