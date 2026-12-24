import os
from pathlib import Path
import stat
import tempfile
import unittest

from counterfactual_harness.atif import (
    CTX_CLIFF_RISK, MAX_ROLLUP_BYTES, StepRecord, TelemetryRecorder, load_steps, rollup,
)
from counterfactual_harness.core import HarnessError, canonical_json


class Atif(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.log = Path(folder.name) / "steps.jsonl"

    def test_round_trip_and_totals(self) -> None:
        recorder = TelemetryRecorder(self.log, "run-1")
        recorder.record(input_tokens=100, cached_tokens=0, output_tokens=5, wall_s=0.5)
        recorder.record(input_tokens=300, cached_tokens=100, output_tokens=7, wall_s=1.25)
        self.assertEqual(stat.S_IMODE(os.stat(self.log).st_mode), 0o600)
        summary = rollup(load_steps(self.log))
        expected = {
            "steps": 2, "input_tokens": 400, "cached_tokens": 100, "output_tokens": 12, "wall_s": "1.750",
            "cache_hit_ratio": "0.2500", "peak_context_tokens": 300, "flags": [], "run_count": 1, "runs_omitted": 0,
        }
        self.assertEqual({key: summary[key] for key in expected}, expected)

    def test_cliff_uses_the_peak_step_not_the_total(self) -> None:
        def flags(threshold, *prompts):
            return rollup([StepRecord("r", i, p, 0, 0, 0) for i, p in enumerate(prompts)], threshold)["flags"]

        self.assertEqual(flags(300_000, 200_000, 200_000), [])
        self.assertEqual(flags(300_000, 299_999), [])
        self.assertEqual(flags(300_000, 300_000, 10), [CTX_CLIFF_RISK])
        self.assertEqual(flags(50, 50), [CTX_CLIFF_RISK])

    def test_rollup_stays_small_and_counts_what_it_omits(self) -> None:
        steps = [StepRecord(f"{i:064d}", 0, 10**14 + i, 10**13, 10**14, 10**14) for i in range(500)]
        summary = rollup(steps)
        self.assertLessEqual(len(canonical_json(summary)), MAX_ROLLUP_BYTES)
        self.assertGreater(len(summary["runs"]), 0)
        self.assertEqual(len(summary["runs"]) + summary["runs_omitted"], 500)
        self.assertEqual((summary["steps"], summary["runs_flagged"]), (500, 500))
        self.assertEqual(summary["runs"][0]["run_id"], f"{499:064d}")

    def test_malformed_logs_are_refused_with_a_line_number(self) -> None:
        TelemetryRecorder(self.log, "r").record(input_tokens=1, cached_tokens=1, output_tokens=1, wall_s=0)
        good = self.log.read_text()
        edits = (
            ('"step":0', '"step":-1'), ('"step":0', '"step":0,"extra":1'),
            ('"cached_tokens":1', '"cached_tokens":2'), ("atif_step.v1", "atif_step.v2"),
        )
        for bad in ("{", "[]", *(good.replace(old, new) for old, new in edits)):
            with self.subTest(bad=bad[:40]), self.assertRaises(HarnessError) as caught:
                self.log.write_text(good + bad)
                load_steps(self.log)
            self.assertEqual(caught.exception.code, "INVALID_LOG")
            self.assertIn("line 2", str(caught.exception))
        with self.assertRaises(HarnessError):
            rollup([])

    def test_recorder_refuses_symlink_fifo_and_bad_values(self) -> None:
        target = self.log.with_name("target")
        target.write_text("")
        self.log.symlink_to(target)
        fifo = self.log.with_name("fifo")
        os.mkfifo(fifo)
        for path in (self.log, fifo):
            with self.subTest(path=path.name), self.assertRaises(HarnessError):
                TelemetryRecorder(path, "r").record(input_tokens=1, cached_tokens=0, output_tokens=0, wall_s=0)
        self.assertEqual(target.read_text(), "")
        for wall in (float("nan"), float("inf"), -1.0):
            with self.assertRaises(HarnessError):
                TelemetryRecorder(target, "r").record(input_tokens=1, cached_tokens=0, output_tokens=0, wall_s=wall)
        with self.assertRaises(HarnessError):
            StepRecord("bad id", 0, 0, 0, 0, 0)


if __name__ == "__main__":
    unittest.main()
