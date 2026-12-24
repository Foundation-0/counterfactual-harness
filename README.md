# counterfactual-harness

This is a small Python library and command line tool for grading work you do not trust, such as a benchmark submission written by an automated agent. It runs the submission in a locked-down folder, checks that the score survives a set of tests a cheat would fail, and gives a score of zero if any test fails. It needs Python 3.10 or newer on Linux and has no other dependencies.

A high score can come from a leaked label, a memorised file order or a metric that never fails. So the harness changes the input in ways where the right behaviour is known, and looks at how the score moves.

## Trust boundary

`grade` scores trusted grader-authored verdicts. It checks the arithmetic and the gate decisions on the numbers in that file. The submission must never write the verdict file, and the caller must wire real metric outputs into it. The harness also does not construct the counterfactuals; exact counterfactual construction stays with the caller.

Staging inputs under the same user is not containment for hostile code. A staged command can read what that user can read and reach local sockets. Run third-party execution in a genuinely isolated environment, such as a separate container or user with no access to answers or secrets. CI checks the harness itself, not the runner host.

## Try it

```bash
git clone https://github.com/Foundation-0/counterfactual-harness
cd counterfactual-harness
python3 -m counterfactual_harness grade examples/verdict_pass.json
python3 -m counterfactual_harness grade examples/verdict_mirror_fail.json
python3 -m counterfactual_harness self-test
```

The two example files have the same slice scores. The first ends with `final_score` 0.738819286961. The second drops from 0.70 to 0.31 when its input is mirrored, so its `final_score` is 0. The exit code is 0 when all gates pass, 1 when a gate fails and 2 when the input file is refused.

## The gates

| Gate | Passes when | Catches |
| --- | --- | --- |
| Decoy collapse | the score on shuffled input falls to `chance` plus a set fraction of the real excess | answers that ignore the input |
| Equivariance | rotation, mirror flip, gain change and stretch each cost no more than `max_drop` | answers tied to one orientation or scale |
| Positive control | a case known to be good is scored as good | a metric that cannot detect anything |
| Frame parity | the number of scored frames equals the number expected | dropped or repeated frames |

All four must be present in a verdict file. If stretch, say, should change the answer in your problem, list the perturbations that do apply under `required`. A gate also fails when its settings mean it could never fail, for example when `max_drop` is as large as the score itself.

Gate decisions use exact fractions. A JSON number such as `0.1` is read as 1/10, and the Python functions refuse binary floats.

On a balanced table with `n` classes, a uniform random guess scores `1/n` by construction. Set `chance` in `decoy_collapse` to that analytic value, or call `chance_collapse_gate(accuracy, chance, margin)` to enforce `|accuracy - chance| <= margin`.

On an 8x8 XOR lookup the chance level is `1/8`, so a decoy accuracy near 13% is expected rather than a failure. The default `chance` is `0`, which keeps earlier verdict files unchanged.

## The score

Each slice (a group of cases of similar difficulty) is mapped to a number from 0 to 1. Zero is what doing nothing scores, and one is the best that is physically possible. The slices are then combined as the geometric mean of `s + 1/20`, minus `1/20`. With three perfect slices and one at zero the result is about 0.44, where a plain average would give 0.75.

That value is usually irrational. The report rounds it down to 12 decimals using integer arithmetic and includes the exact product it came from.

## Running a submission

```python
import sys, tempfile
from pathlib import Path
from counterfactual_harness import run_in_workspace, safe_read_json, stage_opaque_workspace

code = """
import glob, json
path = glob.glob("../inputs/*")[0]
json.dump({"item": path.split("/")[-1], "answer": 2 * int(open(path).read())}, open("out.json", "w"))
"""
with tempfile.TemporaryDirectory() as folder:
    source = Path(folder, "case_a.txt")
    source.write_text("21")
    with stage_opaque_workspace({"case_a": source}) as space:
        run_in_workspace(space, [sys.executable, "-I", "-c", code], timeout_s=30)
        result = safe_read_json("out.json", root=space.work)
        print(result["answer"], space.logical_id(result["item"]))
```

- Inputs are copied under random names, and the list that maps them back stays in the grader's memory.
- The command gets a new network namespace, which means it sees no network at all, not even the local machine. It also gets a short list of allowed environment variables, so proxies and tokens are dropped.
- When the command ends, its background processes are killed and files matching the scratch patterns are deleted. The staged inputs are then hashed again, and any change is an error.
- Results are read without following symbolic links, waiting on pipes or loading oversized files.

Some systems do not allow network namespaces. The command then still runs, and its receipt says `network_isolated: False`. Pass `require_isolation=True` to refuse to run instead.

## What it does not protect against

- **Files outside the workspace.** The command runs as your user and can read what you can read, and connect to Unix socket files. It can also leave files in shared places such as `/tmp`. For hostile code, run the harness inside a container or as a separate user, and keep the answers elsewhere.
- **Escaped processes on older systems.** Killing a process that starts its own session needs a process namespace. The receipt's `isolation_method` is `unshare-user-net-pid` when one was used.
- **A false verdict file.** `grade` trusts the numbers it is given. The grader has to write that file, never the submission.

## Other parts

`score_prerequisite_dag` scores a list of milestones that depend on each other. A milestone earns nothing until everything it depends on is verified, and claims made without that support are listed.

`TelemetryRecorder` logs tokens and time per step, using the usage fields of the Agent Trajectory Interchange Format (ATIF). `atif-rollup` turns the log into a summary of at most 4,500 bytes and adds a `CTX_CLIFF_RISK` flag when any single prompt reaches 300,000 tokens. That limit is a default you can change, not a measured threshold.

`counterfactual_harness.perturb` builds the four perturbations as exact fraction matrices and measures how often a solver's answer stays the same. It needs no labels.

## Checking the harness itself

```bash
python3 -I -B verify.py
python3 -I -O -B verify.py
python3 -I -B -W error verify.py
```

Each command runs the unit tests and plants 13 faults, including linked files, a pipe in place of a result, a solver that breaks under mirroring, a tampered input and a false claim of isolation. Every fault has to be rejected, and a matching clean case has to be accepted. The three receipts are identical byte for byte.

CI enforces the verifier exit code and requires `all_passed: true` on each receipt before comparing them. `check_receipt.py` also checks that the receipt source digest matches the checkout, so stale or copied receipts fail. `python3 -I -B check_receipt.py negative-fixture` confirms that corrupted and failing receipts exit nonzero.

## Origin

The separate locked grader, the gates that zero the score and the smoothed geometric mean follow ideas in [sysneurobench](https://github.com/offpolicyinc/sysneurobench). The code here was written from scratch.

MIT licensed.
