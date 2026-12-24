import ast
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from counterfactual_harness.atif import TelemetryRecorder
from counterfactual_harness.cli import main
from counterfactual_harness.selftest import CHECKS

ROOT = Path(__file__).resolve().parent.parent
MODES = (("-I", "-B"), ("-I", "-O", "-B"), ("-I", "-B", "-W", "error"))
LAUNCH = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from counterfactual_harness.cli import main; sys.exit(main(sys.argv[2:]))"
)


def call(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class Cli(unittest.TestCase):
    def test_grade_examples(self) -> None:
        code, out, _ = call("grade", str(ROOT / "examples" / "verdict_pass.json"))
        self.assertEqual((code, json.loads(out)["final_score"]), (0, "0.738819286961"))
        code, out, _ = call("grade", str(ROOT / "examples" / "verdict_mirror_fail.json"))
        report = json.loads(out)
        self.assertEqual((code, report["final_score"]), (1, "0.000000000000"))
        self.assertEqual(report["ungated_score"], "0.738819286961")
        self.assertEqual(report["gates"]["equivariance"]["detail"], "violated by: mirror")

    def test_refused_input_has_its_own_exit_code(self) -> None:
        code, out, err = call("grade", "/dev/zero")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("NOT_REGULAR_FILE", err)

    def test_atif_rollup(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "log.jsonl"
            TelemetryRecorder(log, "r").record(input_tokens=1000, cached_tokens=750, output_tokens=1, wall_s=1)
            code, out, _ = call("atif-rollup", str(log), "--ctx-threshold", "1000")
        report = json.loads(out)
        self.assertEqual((code, report["cache_hit_ratio"], report["flags"]), (0, "0.7500", ["CTX_CLIFF_RISK"]))


class Readme(unittest.TestCase):
    def test_python_example_runs(self) -> None:
        blocks = (ROOT / "README.md").read_text().split("```python\n")[1:]
        self.assertEqual(len(blocks), 1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(blocks[0].split("```")[0], "README.md", "exec"), {"__name__": "readme"})
        self.assertEqual(out.getvalue(), "42 case_a\n")


class ThreeModes(unittest.TestCase):
    def test_receipts_are_identical_in_every_mode(self) -> None:
        commands = {
            "self-test": 0,
            "grade examples/verdict_pass.json": 0,
            "grade examples/verdict_mirror_fail.json": 1,
        }
        for command, expected in commands.items():
            receipts = set()
            running = [
                subprocess.Popen(
                    [sys.executable, *flags, "-c", LAUNCH, str(ROOT), *command.split()],
                    cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                for flags in MODES
            ]
            for flags, process in zip(MODES, running):
                with self.subTest(command=command, flags=flags):
                    out, err = process.communicate(timeout=300)
                    self.assertEqual(process.returncode, expected, err.decode())
                    self.assertNotIn(b"Warning", err)
                    receipts.add(out)
            self.assertEqual(len(receipts), 1)
            if command == "self-test":
                report = json.loads(receipts.pop())
                self.assertEqual(report["faults_planted"], len(CHECKS))
                self.assertEqual(report["faults_rejected"], len(CHECKS))


class SourceRules(unittest.TestCase):
    def test_no_assert_statements_and_only_stdlib_imports(self) -> None:
        files = [
            *(ROOT / "counterfactual_harness").glob("*.py"), *(ROOT / "tests").glob("*.py"),
            ROOT / "verify.py", ROOT / "check_receipt.py",
        ]
        self.assertGreater(len(files), 10)
        allowed = sys.stdlib_module_names | {"counterfactual_harness", "verify", "check_receipt"}
        for path in files:
            for node in ast.walk(ast.parse(path.read_text())):
                self.assertNotIsInstance(node, ast.Assert, path.name)
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or ""]
                else:
                    continue
                self.assertEqual([n for n in names if n.split(".")[0] not in allowed], [], path.name)


if __name__ == "__main__":
    unittest.main()
