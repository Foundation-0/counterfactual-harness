from fractions import Fraction
import unittest

from counterfactual_harness.core import HarnessError
from counterfactual_harness.gates import (
    MAX_SLICES, STANDARD_PERTURBATIONS, VERDICT_SCHEMA, Slice, chance_collapse_gate, decoy_collapse_gate,
    equivariance_gate, frame_parity_gate, grade_verdict, integer_root, positive_control_gate,
    smoothed_slice_geomean,
)


def verdict() -> dict:
    return {
        "schema": VERDICT_SCHEMA,
        "slices": [{"id": "a", "raw": "0.8", "nop_floor": 0, "physical_ceiling": 1}],
        "gates": {
            "decoy_collapse": {"real_score": 1, "decoy_score": 0, "max_decoy_ratio": "0.1"},
            "equivariance": {
                "base_score": 1, "perturbed_scores": dict.fromkeys(STANDARD_PERTURBATIONS, 1), "max_drop": "0.01",
            },
            "positive_control": {"control_score": 1, "min_control": "0.9"},
            "frame_parity": {"expected_count": 5, "actual_count": 5},
        },
    }


class Gates(unittest.TestCase):
    def refuses(self, code, function, *args) -> None:
        with self.assertRaises(HarnessError) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code)

    def test_decoy(self) -> None:
        self.assertTrue(decoy_collapse_gate("0.3", "0.03", "0.1").passed)  # False in binary floats.
        self.assertFalse(decoy_collapse_gate("0.3", "0.030000000000000000001", "0.1").passed)
        self.assertFalse(decoy_collapse_gate("0.9", "-0.9", "0.1").passed)
        self.assertFalse(decoy_collapse_gate(0, 0, "0.1").passed)
        self.refuses("VACUOUS_THRESHOLD", decoy_collapse_gate, 1, 0, 1)

    def test_balanced_table_chance(self) -> None:
        """An exact 8x8 XOR lookup scores near 1/8 on a shuffled table by construction."""
        chance, margin = Fraction(1, 8), Fraction(1, 20)
        decoy = Fraction(1301, 10000)  # 13.01% on 8x8 XOR.
        self.assertFalse(chance_collapse_gate(decoy, 0, margin).passed)
        self.assertTrue(chance_collapse_gate(decoy, chance, margin).passed)
        self.assertFalse(chance_collapse_gate(chance + margin + Fraction(1, 1000), chance, margin).passed)
        self.assertFalse(decoy_collapse_gate(1, decoy, margin, chance=0).passed)
        self.assertTrue(decoy_collapse_gate(1, decoy, margin, chance=chance).passed)
        self.assertFalse(decoy_collapse_gate(1, Fraction(1, 5), margin, chance=chance).passed)
        self.refuses("INVALID_CHANCE", decoy_collapse_gate, 1, decoy, margin, 1)
        self.refuses("INVALID_CHANCE", chance_collapse_gate, decoy, 1, margin)
        self.refuses("VACUOUS_THRESHOLD", chance_collapse_gate, decoy, chance, 1 - chance)

    def test_equivariance(self) -> None:
        self.assertTrue(equivariance_gate("0.9", {"rotation": "0.8"}, "0.1").passed)
        gate = equivariance_gate("0.9", {"rotation": "0.9", "mirror": "0.7999999999999999999"}, "0.1")
        self.assertFalse(gate.passed)
        self.assertEqual(gate.detail, "violated by: mirror")
        missing = equivariance_gate("0.9", {"rotation": "0.9"}, "0.1", ["rotation", "mirror"])
        self.assertFalse(missing.passed)
        self.assertEqual(missing.detail, "missing: mirror")
        self.assertFalse(equivariance_gate("0.05", {"rotation": 0}, "0.1").passed)  # Vacuous.
        self.refuses("NO_PERTURBATIONS", equivariance_gate, 1, {}, 0)
        self.refuses("INVALID_THRESHOLD", equivariance_gate, 1, {"gain": 1}, "-0.1")

    def test_positive_control(self) -> None:
        self.assertTrue(positive_control_gate("0.5", "1/2").passed)
        self.assertFalse(positive_control_gate("0.4999999999999999999", "1/2").passed)
        self.refuses("VACUOUS_THRESHOLD", positive_control_gate, 1, 0)

    def test_frame_parity(self) -> None:
        self.assertTrue(frame_parity_gate(3, 3).passed)
        self.assertFalse(frame_parity_gate(3, 2).passed)
        self.assertFalse(frame_parity_gate(3, 4).passed)
        self.refuses("VACUOUS_THRESHOLD", frame_parity_gate, 0, 0)
        for bad in (True, -1, 2.0, "3"):
            self.refuses("INVALID_COUNT", frame_parity_gate, 3, bad)


class SliceGeomean(unittest.TestCase):
    def score(self, *raws, eps="1/20", places=12):
        return smoothed_slice_geomean([Slice(str(i), raw) for i, raw in enumerate(raws)], eps, places=places)

    def test_boundaries_are_exact(self) -> None:
        for eps in ("1/20", "1/3", "1"):
            for count in (1, 2, 5):
                with self.subTest(eps=eps, count=count):
                    self.assertEqual(self.score(*[0] * count, eps=eps).score, 0)
                    self.assertEqual(self.score(*[1] * count, eps=eps).score, 1)
                    self.assertTrue(self.score(*[1] * count, eps=eps).exact)

    def test_floor_and_ceiling_map_and_clamp(self) -> None:
        def one(raw):
            return smoothed_slice_geomean([Slice("s", raw, "0.2", "0.8")])

        self.assertEqual([one(raw).score for raw in ("-5", "0.2", "0.5", "0.8", "7")], [0, 0, Fraction(1, 2), 1, 1])
        self.assertEqual(one("0.8").above_ceiling, ())
        self.assertEqual(one("0.81").above_ceiling, ("s",))

    def test_score_encloses_the_irrational_value(self) -> None:
        result = self.score("0.3", "0.7", "0.9")
        self.assertFalse(result.exact)
        self.assertEqual(result.product, Fraction(35, 100) * Fraction(75, 100) * Fraction(95, 100))
        low, high = result.score + result.eps, result.score + result.eps + Fraction(1, 10**12)
        self.assertLess(low**3, result.product)
        self.assertGreater(high**3, result.product)

    def test_default_smoothing_is_one_twentieth(self) -> None:
        self.assertEqual(smoothed_slice_geomean([Slice("a", 0)]).eps, Fraction(1, 20))

    def test_monotone_in_every_slice(self) -> None:
        previous = Fraction(-1)
        for step in range(-2, 23):
            current = self.score("0.6", Fraction(step, 20), "0.9").score
            (self.assertGreater if 1 <= step <= 20 else self.assertGreaterEqual)(current, previous)
            previous = current

    def test_weak_slice_scores_below_arithmetic_mean(self) -> None:
        self.assertLess(self.score(1, 1, 1, 0).score, Fraction(1, 2))

    def test_any_failed_gate_zeroes(self) -> None:
        good, bad = frame_parity_gate(1, 1), frame_parity_gate(1, 2)
        rows = [Slice("a", 1)]
        self.assertEqual(smoothed_slice_geomean(rows, gates=[good, good]).final_score, 1)
        for gates in ([bad], [good, bad], [bad, good]):
            result = smoothed_slice_geomean(rows, gates=gates)
            self.assertEqual((result.final_score, result.score, result.gate_multiplier), (0, 1, 0))

    def test_refusals(self) -> None:
        one = Slice("a", 1)
        for rows, eps in [
            ([], "1/20"), ([one, one], "1/20"), ([Slice("a", 1, 1, 1)], "1/20"), ([Slice("a", 1, 2, 1)], "1/20"),
            ([Slice(str(i), 1) for i in range(MAX_SLICES + 1)], "1/20"), ([one], 0), ([one], 2), ([Slice("a", 0.5)], 1),
        ]:
            with self.subTest(count=len(rows), eps=eps), self.assertRaises(HarnessError):
                smoothed_slice_geomean(rows, eps)

    def test_integer_root(self) -> None:
        for degree in (1, 2, 3, 7, 40):
            for value in [*range(70), 10**40 - 1, 10**40, 10**40 + 1, 2**280 - 1, 2**280]:
                root = integer_root(value, degree)
                self.assertTrue(root**degree <= value < (root + 1) ** degree, (value, degree))


class GradeVerdict(unittest.TestCase):
    def test_clean_verdict(self) -> None:
        report = grade_verdict(verdict())
        self.assertTrue(report["all_gates_passed"])
        self.assertEqual(report["final_score"], "0.800000000000")

    def test_verdict_decoy_chance(self) -> None:
        payload = verdict()
        payload["gates"]["decoy_collapse"] = {
            "real_score": 1, "decoy_score": "0.1301", "max_decoy_ratio": "0.05", "chance": "1/8",
        }
        self.assertTrue(grade_verdict(payload)["all_gates_passed"])
        payload["gates"]["decoy_collapse"]["chance"] = 0
        self.assertFalse(grade_verdict(payload)["all_gates_passed"])

    def test_each_gate_alone_zeroes_the_score(self) -> None:
        edits = {
            "decoy_collapse": {"decoy_score": 1}, "positive_control": {"control_score": 0},
            "frame_parity": {"actual_count": 4},
        }
        cases = [(name, edit) for name, edit in edits.items()]
        for name in STANDARD_PERTURBATIONS:
            scores = {**dict.fromkeys(STANDARD_PERTURBATIONS, 1), name: "0.98"}
            cases.append(("equivariance", {"perturbed_scores": scores}))
            absent = {key: 1 for key in STANDARD_PERTURBATIONS if key != name}
            cases.append(("equivariance", {"perturbed_scores": absent}))
        self.assertEqual(len(cases), 11)
        for gate, edit in cases:
            with self.subTest(gate=gate, edit=edit):
                payload = verdict()
                payload["gates"][gate].update(edit)
                report = grade_verdict(payload)
                failed = [name for name, row in report["gates"].items() if not row["passed"]]
                self.assertEqual(failed, [gate])
                self.assertEqual(report["final_score"], "0.000000000000")
                self.assertEqual(report["ungated_score"], "0.800000000000")

    def test_malformed_verdicts_are_refused(self) -> None:
        def without_gate(v): del v["gates"]["decoy_collapse"]
        def unknown_key(v): v["gates"]["equivariance"]["max_dorp"] = 1
        def empty_required(v): v["gates"]["equivariance"]["required"] = []
        def list_of_scores(v): v["gates"]["equivariance"]["perturbed_scores"] = [1]
        def wrong_schema(v): v["schema"] = "v0"
        def no_slices(v): v["slices"] = []
        def float_score(v): v["slices"][0]["raw"] = 0.8
        def numeric_id(v): v["slices"][0]["id"] = 1

        edits = (
            without_gate, unknown_key, empty_required, list_of_scores, wrong_schema, no_slices, float_score, numeric_id,
        )
        for edit in edits:
            with self.subTest(edit=edit.__name__), self.assertRaises(HarnessError):
                payload = verdict()
                edit(payload)
                grade_verdict(payload)
        for payload in (None, [], "x"):
            with self.assertRaises(HarnessError):
                grade_verdict(payload)

    def test_very_long_products_still_print(self) -> None:
        payload = verdict()
        payload["slices"] = [
            {"id": str(i), "raw": "0." + "123456789" * 12, "nop_floor": 0, "physical_ceiling": 1} for i in range(200)
        ]
        self.assertTrue(grade_verdict(payload)["smoothed_product"].startswith("sha256-of-hex-ratio:"))


if __name__ == "__main__":
    unittest.main()
