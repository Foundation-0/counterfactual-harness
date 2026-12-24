import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

from counterfactual_harness import sandbox
from counterfactual_harness.core import HarnessError
from counterfactual_harness.sandbox import (
    probe_network_isolation, purge_agent_scratch, run_in_workspace, run_isolated_command, safe_read_json,
    stage_opaque_workspace, verify_locked_inputs,
)


class SandboxCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(os.path.realpath(folder.name))

    def refuses(self, code, function, *args, **kwargs) -> None:
        with self.assertRaises(HarnessError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def python(self, code, timeout=30, **kwargs):
        return run_isolated_command([sys.executable, "-I", "-c", code], self.tmp, timeout, **kwargs)


class Reading(SandboxCase):
    def test_symlinks(self) -> None:
        (self.tmp / "real").mkdir()
        (self.tmp / "real" / "a.json").write_text("1")
        (self.tmp / "alias").symlink_to("real")
        (self.tmp / "link.json").symlink_to("real/a.json")
        self.assertEqual(safe_read_json("real/a.json", root=self.tmp), 1)
        self.assertEqual(safe_read_json(self.tmp / "real" / "a.json", root=self.tmp), 1)
        self.refuses("UNSAFE_PATH", safe_read_json, self.tmp / "link.json")
        self.refuses("UNSAFE_PATH", safe_read_json, "alias/a.json", root=self.tmp)
        self.refuses("UNSAFE_PATH", safe_read_json, self.tmp / "absent.json")

    def test_path_escape(self) -> None:
        (self.tmp / "sub").mkdir()
        (self.tmp / "a.json").write_text("1")
        for path in ("../a.json", "x/../../a.json", self.tmp / "a.json", "/etc/hostname", "."):
            with self.subTest(path=path):
                self.refuses("PATH_ESCAPE", safe_read_json, path, root=self.tmp / "sub")

    def test_non_regular_files_do_not_block(self) -> None:
        os.mkfifo(self.tmp / "fifo")
        start = time.monotonic()
        for path in (self.tmp / "fifo", self.tmp, "/dev/zero"):
            self.refuses("NOT_REGULAR_FILE", safe_read_json, path)
        self.assertLess(time.monotonic() - start, 5)

    def test_size_limit(self) -> None:
        (self.tmp / "a.json").write_text("12345")
        self.assertEqual(safe_read_json(self.tmp / "a.json", 5), 12345)
        self.refuses("FILE_TOO_LARGE", safe_read_json, self.tmp / "a.json", 4)


class Staging(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.sources = {}
        for name in ("mouse_7", "mouse_8", "mouse_9"):
            path = self.tmp / f"{name}.npz"
            path.write_text(name)
            self.sources[name] = path

    def test_names_modes_and_manifest(self) -> None:
        with stage_opaque_workspace(self.sources, self.tmp) as space:
            self.assertEqual(stat.S_IMODE(space.root.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(space.inputs.stat().st_mode), 0o555)
            files = sorted(space.inputs.iterdir())
            self.assertEqual(len(files), 3)
            for path in files:
                self.assertRegex(path.name, r"\Aitem_[0-9a-f]{16}\.npz\Z")
                self.assertEqual((stat.S_IMODE(path.stat().st_mode), path.stat().st_mtime), (0o444, 0))
                self.assertEqual(space.logical_id(path.name), path.read_text())
                self.assertEqual(space.logical_id(path.stem), path.read_text())
            everything = [str(p.relative_to(space.root)) for p in space.root.rglob("*")]
            self.assertFalse([name for name in everything if "mouse" in name])
            self.assertNotIn("mouse", repr(space))
            self.refuses("UNKNOWN_ITEM", space.logical_id, "item_0")
        self.assertFalse(space.root.exists())

    def test_revealing_suffix_is_dropped(self) -> None:
        path = self.tmp / "data.held-out"
        path.write_text("x")
        with stage_opaque_workspace([path], self.tmp) as space:
            self.assertTrue(re.fullmatch(r"item_[0-9a-f]{16}", next(iter(space.manifest))))

    def test_failed_staging_leaves_nothing_behind(self) -> None:
        link = self.tmp / "link"
        link.symlink_to(self.sources["mouse_7"])
        os.mkfifo(self.tmp / "fifo")
        self.refuses("SYMLINK_REJECTED", stage_opaque_workspace, {**self.sources, "l": link}, self.tmp)
        self.refuses("NOT_REGULAR_FILE", stage_opaque_workspace, {**self.sources, "f": self.tmp / "fifo"}, self.tmp)
        self.refuses("INVALID_SOURCES", stage_opaque_workspace, [], self.tmp)
        self.refuses("INVALID_SOURCES", stage_opaque_workspace, [link, link], self.tmp)
        self.assertEqual(list(self.tmp.glob("cfh_*")), [])

    def test_every_kind_of_tampering_is_detected(self) -> None:
        def edit(path):
            path.chmod(0o644)
            path.write_text("forged")
            path.chmod(0o444)

        def swap_for_link(path):
            path.unlink()
            path.symlink_to(self.sources["mouse_7"])

        attacks = {
            "edit": edit, "unlock": lambda path: path.chmod(0o644), "delete": lambda path: path.unlink(),
            "link": swap_for_link, "add": lambda path: path.with_name("extra").write_text("x"),
        }
        for name, attack in attacks.items():
            with self.subTest(attack=name), stage_opaque_workspace(self.sources, self.tmp) as space:
                verify_locked_inputs(space)
                space.inputs.chmod(0o755)
                self.refuses("INPUT_TAMPERED", verify_locked_inputs, space)
                attack(next(iter(sorted(space.inputs.iterdir()))))
                space.inputs.chmod(0o555)
                self.refuses("INPUT_TAMPERED", verify_locked_inputs, space)


class Purging(SandboxCase):
    def test_links_are_removed_but_not_followed(self) -> None:
        outside, work = self.tmp / "outside", self.tmp / "work"
        outside.mkdir()
        (outside / "keep.tmp").write_text("x")
        work.mkdir()
        (work / "a.tmp").symlink_to(outside / "keep.tmp")
        (work / "plain").symlink_to(outside)
        (work / "scratch").mkdir()
        (work / "scratch" / "inner").symlink_to(outside)
        self.assertEqual(purge_agent_scratch(work), ("a.tmp", "scratch"))
        self.assertTrue((outside / "keep.tmp").exists())
        self.assertEqual(os.listdir(work), ["plain"])

    def test_unreadable_directories_are_purged(self) -> None:
        hidden = self.tmp / "ordinary" / "tmp_hidden"
        hidden.mkdir(parents=True)
        (hidden / "x").write_text("x")
        hidden.chmod(0)
        hidden.parent.chmod(0)
        self.assertEqual(purge_agent_scratch(self.tmp), ("ordinary/tmp_hidden",))

    def test_protected_child_of_a_matching_directory_survives(self) -> None:
        folder = self.tmp / "scratch"
        folder.mkdir()
        for name in ("aa", "keep", "zz"):
            (folder / name).write_text("x")
        self.assertEqual(purge_agent_scratch(self.tmp, ["*"], protected=[folder / "keep"]), ())
        self.assertEqual(os.listdir(folder), ["keep"])


class Running(SandboxCase):
    def test_environment_is_an_allowlist(self) -> None:
        planted = {
            "HTTPS_PROXY": "http://proxy", "http_proxy": "x", "AWS_SECRET_ACCESS_KEY": "x", "GITHUB_TOKEN": "x",
            "SSH_AUTH_SOCK": "x", "SOME_VENDOR_API_KEY": "x", "LD_PRELOAD": "",
        }
        with mock.patch.dict(os.environ, planted):
            receipt = self.python("import os, json; print(json.dumps(dict(os.environ)))")
        seen = json.loads(receipt.stdout)
        self.assertEqual(set(seen) & set(planted), set())
        self.assertEqual((seen["HOME"], seen["TMPDIR"]), (str(self.tmp), str(self.tmp)))

    def test_failed_probe_is_reported_not_hidden(self) -> None:
        with mock.patch.object(sandbox, "probe_network_isolation", return_value=None):
            receipt = self.python("print(1)")
            self.assertEqual((receipt.network_isolated, receipt.isolation_method), (False, "none"))
            self.assertEqual(receipt.stdout, "1\n")
            self.refuses("ISOLATION_UNAVAILABLE", self.python, "print(1)", require_isolation=True)
        self.refuses("ISOLATION_UNAVAILABLE", self.python, "print(1)", no_network=False, require_isolation=True)

    def test_probe_rejects_an_unshare_that_does_nothing(self) -> None:
        fake = self.tmp / "unshare"
        fake.write_text('#!/bin/sh\nwhile [ "$1" != "--" ]; do shift; done\nshift\nexec "$@"\n')
        fake.chmod(0o755)
        probe = probe_network_isolation.__wrapped__
        with mock.patch.object(sandbox.shutil, "which", return_value=str(fake)):
            self.assertIsNone(probe())
        with mock.patch.object(sandbox.shutil, "which", return_value=None):
            self.assertIsNone(probe())

    def test_isolation_is_present_where_the_host_demands_it(self) -> None:
        if os.environ.get("CFH_REQUIRE_ISOLATION") == "1":
            self.assertIsNotNone(probe_network_isolation(), "this host must provide network namespaces")

    def test_background_process_cannot_write_after_the_run(self) -> None:
        # A child in the same process group is always killed. One that starts a new
        # session leaves the group, so only the PID namespace can stop it.
        cases = {"group, no namespace": ("pass", False), "group, namespace": ("pass", True)}
        isolation = probe_network_isolation()
        if isolation is not None and isolation[0] == "unshare-user-net-pid":
            cases["new session, namespace"] = ("os.setsid()", True)
        for name, (detach, no_network) in cases.items():
            code = (
                "import os, time\n"
                "if os.fork() == 0:\n"
                f"    {detach}\n"
                f"    time.sleep(1); open({str(self.tmp / name)!r}, 'w').close(); os._exit(0)\n"
            )
            self.assertEqual(self.python(code, no_network=no_network).returncode, 0)
        time.sleep(1.5)
        self.assertEqual([name for name in cases if (self.tmp / name).exists()], [])

    def test_timeout_kills_and_still_purges(self) -> None:
        receipt = self.python("import time; open('a.tmp', 'w').close(); time.sleep(60)", timeout=2)
        self.assertTrue(receipt.timed_out)
        self.assertNotEqual(receipt.returncode, 0)
        self.assertLess(receipt.wall_s, 30)
        self.assertEqual(receipt.purged, ("a.tmp",))

    def test_output_is_bounded_and_exit_code_kept(self) -> None:
        receipt = self.python("import sys; print('x' * 5000); sys.exit(7)", max_output_bytes=100)
        self.assertEqual((receipt.returncode, len(receipt.stdout), receipt.output_truncated), (7, 100, True))

    def test_invalid_commands(self) -> None:
        for code, command in [
            ("INVALID_COMMAND", "ls"), ("INVALID_COMMAND", []), ("COMMAND_NOT_FOUND", ["no-such-program"]),
            ("COMMAND_NOT_FOUND", ["./absent"]),
        ]:
            with self.subTest(command=command):
                self.refuses(code, run_isolated_command, command, self.tmp, 5)
        self.refuses("INVALID_TIMEOUT", run_isolated_command, ["true"], self.tmp, 0)
        self.refuses("INVALID_CWD", run_isolated_command, ["true"], self.tmp / "absent", 5)

    def test_workspace_run_end_to_end(self) -> None:
        source = self.tmp / "case_a.txt"
        source.write_text("21")
        code = (
            "import glob, json\n"
            "path = glob.glob('../inputs/*')[0]\n"
            "open('scratch.tmp', 'w').close()\n"
            "json.dump({'answer': 2 * int(open(path).read()), 'item': path.split('/')[-1]}, open('out.json', 'w'))\n"
        )
        with stage_opaque_workspace({"case_a": source}, self.tmp) as space:
            receipt = run_in_workspace(space, [sys.executable, "-I", "-c", code], 30)
            self.assertEqual((receipt.returncode, receipt.purged), (0, ("scratch.tmp",)))
            result = safe_read_json("out.json", root=space.work)
            self.assertEqual((result["answer"], space.logical_id(result["item"])), (42, "case_a"))


if __name__ == "__main__":
    unittest.main()
