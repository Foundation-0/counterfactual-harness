from decimal import Decimal
from fractions import Fraction
import unittest

from counterfactual_harness.core import HarnessError, canonical_json, fraction_text, parse_strict_json, to_fraction


class ToFraction(unittest.TestCase):
    def test_exact_forms(self) -> None:
        for value, expected in [
            ("0.1", Fraction(1, 10)), ("1/20", Fraction(1, 20)), ("-2.5e-1", Fraction(-1, 4)), (3, Fraction(3)),
            (Decimal("0.3"), Fraction(3, 10)), (Fraction(2, 7), Fraction(2, 7)),
        ]:
            with self.subTest(value=value):
                self.assertEqual(to_fraction(value), expected)

    def test_refused_forms(self) -> None:
        cases = [
            (0.1, "FLOAT_FORBIDDEN"), (True, "NOT_A_NUMBER"), (None, "NOT_A_NUMBER"), ("nan", "NOT_A_NUMBER"),
            ("inf", "NOT_A_NUMBER"), ("1/0", "NOT_A_NUMBER"), ("", "NOT_A_NUMBER"), ("1\n", "NOT_A_NUMBER"),
            ("1_000", "NOT_A_NUMBER"), ("\u0661", "NOT_A_NUMBER"), (Decimal("NaN"), "NOT_A_NUMBER"),
            ("1e999999999", "NOT_A_NUMBER"), ("9" * 401, "NOT_A_NUMBER"),
        ]
        for value, code in cases:
            with self.subTest(value=str(value)[:20]):
                with self.assertRaises(HarnessError) as caught:
                    to_fraction(value)  # type: ignore[arg-type]
                self.assertEqual(caught.exception.code, code)

    def test_huge_fraction_text_is_a_digest(self) -> None:
        self.assertEqual(fraction_text(Fraction(1, 3)), "1/3")
        self.assertRegex(fraction_text(Fraction(1, 3**20_000)), r"\Asha256-of-hex-ratio:[0-9a-f]{64}\Z")


class StrictJson(unittest.TestCase):
    def test_exact_literals(self) -> None:
        self.assertEqual(parse_strict_json(b'{"a": 0.1, "b": 2}', exact=True), {"a": Fraction(1, 10), "b": 2})

    def test_refusals(self) -> None:
        cases = [
            (b'{"a": 1, "a": 2}', "DUPLICATE_KEY"), (b'{"x": {"a": 1, "a": 1}}', "DUPLICATE_KEY"),
            (b"NaN", "NON_FINITE_JSON"), (b"[-Infinity]", "NON_FINITE_JSON"), (b"1e999", "NON_FINITE_JSON"),
            (b"", "INVALID_JSON"), (b"{", "INVALID_JSON"), (b"\xff", "INVALID_JSON"),
            (b"[" * 200_000, "INVALID_JSON"), (b"9" * 5_000, "INVALID_JSON"),
        ]
        for raw, code in cases:
            with self.subTest(raw=raw[:20]):
                with self.assertRaises(HarnessError) as caught:
                    parse_strict_json(raw)
                self.assertEqual(caught.exception.code, code)

    def test_canonical_text_ignores_insertion_order(self) -> None:
        self.assertEqual(canonical_json({"b": 1, "a": 2}), canonical_json({"a": 2, "b": 1}))


if __name__ == "__main__":
    unittest.main()
