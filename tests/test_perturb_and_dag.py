from fractions import Fraction
import unittest

from counterfactual_harness.core import HarnessError
from counterfactual_harness.perturb import (
    apply, determinant, gain, invariance_scores, mirror, rotation, standard_suite, stretch,
)
from counterfactual_harness.prereq_dag import Milestone, score_prerequisite_dag


class Perturb(unittest.TestCase):
    def test_determinants(self) -> None:
        for dimension in (2, 3, 5):
            suite = standard_suite(dimension)
            found = {name: determinant(matrix) for name, matrix in suite.items()}
            expected = {"rotation": 1, "mirror": -1, "gain": 3**dimension, "stretch": Fraction(13, 10)}
            self.assertEqual(found, expected)

    def test_determinant_with_row_swaps(self) -> None:
        swap = ((Fraction(0), Fraction(1)), (Fraction(1), Fraction(0)))
        self.assertEqual(determinant(swap), -1)
        self.assertEqual(determinant(((Fraction(1), Fraction(2)), (Fraction(2), Fraction(4)))), 0)

    def test_rotation_and_mirror_preserve_length_exactly(self) -> None:
        point = (Fraction(2, 7), Fraction(-5, 3), Fraction(11))
        for matrix in (rotation(3, (0, 2), (5, 12, 13)), mirror(3, 1)):
            (moved,) = apply(matrix, (point,))
            self.assertNotEqual(moved, point)
            self.assertEqual(sum(x * x for x in moved), sum(x * x for x in point))

    def test_refusals(self) -> None:
        for action in (
            lambda: rotation(2, (0, 1), (1, 2, 3)), lambda: rotation(2, (0, 0)), lambda: mirror(2, 2),
            lambda: stretch([1, 0]), lambda: stretch([]), lambda: apply(gain(2, 3), ((Fraction(1),),)),
            lambda: invariance_scores(len, [], standard_suite(2)),
        ):
            with self.assertRaises(HarnessError):
                action()


class PrerequisiteDag(unittest.TestCase):
    def test_failure_blocks_everything_downstream_only(self) -> None:
        result = score_prerequisite_dag([
            Milestone("final", 1, ("left", "right"), weight=4), Milestone("left", 1, ("root",)),
            Milestone("right", 0, ("root",)), Milestone("root", 1), Milestone("after", 1, ("final",)),
        ])
        self.assertEqual(result.credit, {"final": 0, "left": 1, "right": 0, "root": 1, "after": 0})
        self.assertEqual(result.total, Fraction(2, 8))
        self.assertEqual(result.blocked_by, {"final": ("right",), "after": ("final",)})
        self.assertEqual(result.ungrounded, ("after", "final"))
        self.assertEqual(result.verified, {"left", "root"})

    def test_partial_credit_does_not_verify(self) -> None:
        def total(mark):
            nodes = [Milestone("a", "0.9", pass_mark=mark), Milestone("b", 1, ("a",))]
            return score_prerequisite_dag(nodes).total

        self.assertEqual(total(1), Fraction(9, 20))
        self.assertEqual(total("0.9"), Fraction(19, 20))

    def test_long_chain_does_not_recurse(self) -> None:
        chain = [Milestone("0", 1)] + [Milestone(str(i), 1, (str(i - 1),)) for i in range(1, 5_000)]
        self.assertEqual(score_prerequisite_dag(reversed(chain)).total, 1)

    def test_refusals(self) -> None:
        cases = {
            "CYCLIC_DAG": [Milestone("a", 1, ("b",)), Milestone("b", 1, ("a",))],
            "DUPLICATE_MILESTONE": [Milestone("a", 1), Milestone("a", 0)],
            "INVALID_PREREQUISITE": [Milestone("a", 1, ("ghost",))],
            "INVALID_MILESTONE": [Milestone("a", 2)],
            "EMPTY_DAG": [],
        }
        for code, nodes in cases.items():
            with self.subTest(code=code), self.assertRaises(HarnessError) as caught:
                score_prerequisite_dag(nodes)
            self.assertEqual(caught.exception.code, code)
        for node in (Milestone("a", 1, ("a",)), Milestone("a", 1, "a"), Milestone("a", 1, weight=0),
                     Milestone("a", 0, pass_mark=0)):
            with self.assertRaises(HarnessError):
                score_prerequisite_dag([node])


if __name__ == "__main__":
    unittest.main()
