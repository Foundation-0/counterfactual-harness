"""Run the unit tests and the planted faults, then print one JSON receipt.

The receipt has no timings or paths, so runs in different interpreter modes compare
byte for byte. Works from a clone: ``python3 -I -B verify.py``.
"""
import hashlib
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from counterfactual_harness.core import canonical_json  # noqa: E402
from counterfactual_harness.selftest import run_self_test  # noqa: E402


def source_digest() -> str:
    digest = hashlib.sha256()
    files = [ROOT / "verify.py", ROOT / "check_receipt.py"]
    for folder, pattern in (("counterfactual_harness", "*.py"), ("tests", "*.py"), ("examples", "*.json")):
        files.extend((ROOT / folder).glob(pattern))
    for path in sorted(files):
        name = path.relative_to(ROOT).as_posix()
        digest.update(f"{name} {hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode())
    return digest.hexdigest()


def main() -> int:
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(suite)
    faults = run_self_test()
    passed = result.wasSuccessful() and result.testsRun > 0 and not result.skipped and faults["all_passed"]
    receipt = {
        "schema": "counterfactual_harness.verify.v1",
        "source_sha256": source_digest(),
        "tests_run": result.testsRun,
        "tests_failed": len(result.failures) + len(result.errors),
        "tests_skipped": len(result.skipped),
        "faults_planted": faults["faults_planted"],
        "faults_rejected": faults["faults_rejected"],
        "all_passed": passed,
    }
    sys.stdout.write(canonical_json(receipt))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
