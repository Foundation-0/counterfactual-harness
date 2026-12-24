"""Negative fixtures for the verification pipeline itself."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import check_receipt
from counterfactual_harness.cli import main as cli_main
from counterfactual_harness.core import canonical_json
from verify import ROOT, source_digest


class FailClosed(unittest.TestCase):
    def test_failing_gate_exits_nonzero(self) -> None:
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli_main(["grade", str(ROOT / "examples" / "verdict_pass.json")]), 0)
            self.assertEqual(cli_main(["grade", str(ROOT / "examples" / "verdict_mirror_fail.json")]), 1)

    def test_negative_fixture_rejects_all_bad_receipts(self) -> None:
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(ROOT / "check_receipt.py"), "negative-fixture"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_three_identical_failure_receipts_are_rejected(self) -> None:
        receipt = {
            "schema": check_receipt.RECEIPT_SCHEMA,
            "source_sha256": source_digest(),
            "tests_run": 64,
            "tests_failed": 1,
            "tests_skipped": 0,
            "faults_planted": 13,
            "faults_rejected": 13,
            "all_passed": False,
        }
        raw = canonical_json(receipt).encode("utf-8")
        with tempfile.TemporaryDirectory(prefix="cfh_negative_") as directory:
            paths = []
            for index in range(3):
                path = Path(directory, f"failure_{index}.json")
                path.write_bytes(raw)
                paths.append(str(path))
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(ROOT / "check_receipt.py"), "same", *paths],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("all_passed", result.stderr)


if __name__ == "__main__":
    unittest.main()
