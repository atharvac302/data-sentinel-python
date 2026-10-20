import unittest

import pandas as pd

from sentinel.analysis import AnalysisError, analyze
from sentinel.config import settings


class AnalysisTests(unittest.TestCase):
    def test_profiles_and_finds_missing_and_duplicate_rows(self):
        frame = pd.DataFrame({"order_id": [1, 2, 2], "amount": [10.0, None, None]})
        result = analyze(frame, "orders.csv", use_ml=False)

        checks = {finding["check_id"] for finding in result["findings"]}
        self.assertEqual(result["row_count"], 3)
        self.assertIn("missing_values", checks)
        self.assertIn("duplicate_rows", checks)
        self.assertEqual(result["columns"][1]["missing_count"], 2)

    def test_applies_configured_validity_and_uniqueness_rules(self):
        frame = pd.DataFrame({"id": [1, 1, 3], "status": ["open", "bad", "closed"]})
        result = analyze(frame, "rules.csv", use_ml=False, unique_columns=["id"],
                         allowed_values={"status": ["open", "closed"]},
                         numeric_ranges={"id": [1, 2]})

        checks = {finding["check_id"] for finding in result["findings"]}
        self.assertTrue({"duplicate_key", "allowed_values", "numeric_range"}.issubset(checks))

    def test_detects_schema_drift(self):
        result = analyze(pd.DataFrame({"amount": [1, 2]}), "drift.csv", use_ml=False,
                         baseline_schema={"amount": "float64", "date": "datetime64[ns]"})
        drift = [f for f in result["findings"] if f["check_id"] == "schema_drift"]
        self.assertEqual(len(drift), 2)

    def test_rejects_rules_for_unknown_columns(self):
        with self.assertRaises(AnalysisError):
            analyze(pd.DataFrame({"id": [1]}), "bad.csv", unique_columns=["missing"])

    def test_rejects_unsafe_regular_expression(self):
        with self.assertRaisesRegex(AnalysisError, "Groups and alternation"):
            analyze(pd.DataFrame({"value": ["aaaa"]}), "pattern.csv",
                    regex_patterns={"value": "(a+)+$"})
        with self.assertRaisesRegex(AnalysisError, "too complex"):
            analyze(pd.DataFrame({"value": ["aaaa"]}), "pattern.csv",
                    regex_patterns={"value": "a{1,}a{1,}$"})

    def test_redacts_sensitive_profile_and_finding_samples(self):
        prior = settings.redacted_columns
        settings.redacted_columns = "email"
        try:
            result = analyze(pd.DataFrame({"email": ["person@example.com", "invalid"]}),
                             "sensitive.csv", use_ml=False,
                             regex_patterns={"email": "[a-z]{1,30}@[a-z]{1,30}\\.[a-z]{2,5}"})
        finally:
            settings.redacted_columns = prior
        self.assertTrue(result["columns"][0]["redacted"])
        self.assertNotIn("top_values", result["columns"][0])
        finding = next(f for f in result["findings"] if f["check_id"] == "regex_pattern")
        self.assertEqual(finding["samples"], ["[redacted]"])

    def test_handles_nullable_and_unhashable_cells(self):
        frame = pd.DataFrame({"value": [pd.NA, {"key": "value"}, {"key": "value"}]})
        result = analyze(frame, "objects.csv", use_ml=False)
        self.assertEqual(result["row_count"], 3)
        self.assertGreaterEqual(result["columns"][0]["distinct_count"], 1)


if __name__ == "__main__":
    unittest.main()
