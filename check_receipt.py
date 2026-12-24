"""Fail-closed checks for verify.py receipts.

Byte comparison alone lets three identical failure receipts pass. Every receipt
must report full success against the current sources before receipts are compared.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from counterfactual_harness.core import canonical_json  # noqa: E402
from verify import source_digest  # noqa: E402

RECEIPT_SCHEMA = "counterfactual_harness.verify.v1"
RECEIPT_KEYS = frozenset({
    "schema", "source_sha256", "tests_run", "tests_failed", "tests_skipped",
    "faults_planted", "faults_rejected", "all_passed",
})


def _non_negative_int(value: object) -> bool:
    return type(value) is int and value >= 0


def validate(raw: bytes, expected_digest: str | None = None) -> dict:
    """Return the receipt only when it reports full success against current sources."""
    try:
        receipt = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("receipt is not valid UTF-8 JSON") from exc
    if not isinstance(receipt, dict):
        raise ValueError("receipt is not an object")
    if set(receipt) != RECEIPT_KEYS:
        raise ValueError("receipt keys do not match the expected schema")
    if receipt["schema"] != RECEIPT_SCHEMA:
        raise ValueError("receipt schema mismatch")
    if receipt["all_passed"] is not True:
        raise ValueError("all_passed is not boolean true")
    if not _non_negative_int(receipt["tests_run"]) or receipt["tests_run"] <= 0:
        raise ValueError("tests_run must be a positive integer")
    if receipt["tests_failed"] != 0 or receipt["tests_skipped"] != 0:
        raise ValueError("receipt reports failed or skipped tests")
    if not _non_negative_int(receipt["faults_planted"]) or receipt["faults_planted"] <= 0:
        raise ValueError("faults_planted must be a positive integer")
    if receipt["faults_rejected"] != receipt["faults_planted"]:
        raise ValueError("not every planted fault was rejected")
    digest = receipt["source_sha256"]
    if not isinstance(digest, str) or (expected_digest is not None and digest != expected_digest):
        raise ValueError("receipt source digest does not match the checkout")
    return receipt


def load_checked(path: str | Path, expected_digest: str | None = None) -> bytes:
    """Read a receipt and reject it unless it reports full success."""
    raw = Path(path).read_bytes()
    validate(raw, expected_digest)
    return raw


def all_identical(raws: list[bytes]) -> bool:
    return bool(raws) and all(raw == raws[0] for raw in raws[1:])


def _success_fixture() -> bytes:
    receipt = {
        "schema": RECEIPT_SCHEMA,
        "source_sha256": source_digest(),
        "tests_run": 62,
        "tests_failed": 0,
        "tests_skipped": 0,
        "faults_planted": 13,
        "faults_rejected": 13,
        "all_passed": True,
    }
    return canonical_json(receipt).encode("utf-8")


def negative_fixture() -> bool:
    """Confirm that failing or corrupted receipts exit nonzero and a clean one passes."""
    clean = _success_fixture()
    digest = source_digest()
    variants: list[tuple[str, bytes]] = []

    def variant(name: str, **edits: object) -> None:
        receipt = json.loads(clean.decode("utf-8"))
        receipt.update(edits)
        variants.append((name, canonical_json(receipt).encode("utf-8")))

    variant("all_passed_false", all_passed=False)
    variant("all_passed_string", all_passed="true")
    variant("all_passed_one", all_passed=1)
    variant("tests_failed", tests_failed=1)
    variant("faults_unrejected", faults_rejected=12)
    variant("stale_source", source_sha256="0" * 64)
    variants.append(("corrupted_json", clean[:-3]))
    variants.append(("wrong_schema", b'{"schema": "other"}'))

    ok = True
    with tempfile.TemporaryDirectory(prefix="cfh_receipt_fixture_") as directory:
        root = Path(directory)
        good = root / "clean.json"
        good.write_bytes(clean)
        try:
            load_checked(good, digest)
            if main(["same", str(good), str(good), str(good)]) != 0:
                print("negative fixture rejected a clean success receipt", file=sys.stderr)
                ok = False
        except (OSError, ValueError):
            print("negative fixture rejected a clean success receipt", file=sys.stderr)
            ok = False

        for name, raw in variants:
            bad = root / "bad.json"
            bad.write_bytes(raw)
            check_exit = main(["check", str(bad)])
            same_exit = main(["same", str(bad), str(bad), str(bad)])
            if check_exit == 0 or same_exit == 0:
                print(f"negative fixture accepted a bad receipt: {name}", file=sys.stderr)
                ok = False

        other = root / "other.json"
        other.write_bytes(clean[:-1])
        if main(["same", str(good), str(other)]) == 0:
            print("negative fixture accepted differing receipts", file=sys.stderr)
            ok = False
    return ok


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: check_receipt.py check|same <receipt.json>... | negative-fixture", file=sys.stderr)
        return 2
    mode, paths = argv[0], argv[1:]
    digest = source_digest()
    if mode == "negative-fixture":
        return 0 if negative_fixture() else 1
    if mode not in ("check", "same") or not paths:
        print("usage: check_receipt.py check|same <receipt.json>... | negative-fixture", file=sys.stderr)
        return 2
    raws: list[bytes] = []
    for path in paths:
        try:
            raws.append(load_checked(path, digest))
        except (OSError, ValueError) as exc:
            print(f"receipt rejected ({path}): {exc}", file=sys.stderr)
            return 1
    if mode == "same" and not all_identical(raws):
        print("receipts differ", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
