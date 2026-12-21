"""Offline tests for verifier decisions; no Docker or Odoo is started here."""

from contextlib import contextmanager
import copy
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import engines
import verification as verify
from check_modules import ORIGINAL_DEPENDENCIES, PORTAL_DEPENDENCIES, approved_modules, check_manifest


@contextmanager
def stop_handlers():
    """Install the verifier's real stop handlers for one test, then restore the runner's."""
    previous = {number: signal.getsignal(number) for number in verify.STOP_SIGNALS}
    signal.signal(signal.SIGINT, signal.default_int_handler)
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, verify.on_stop)
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


class SelectionTests(unittest.TestCase):
    def test_changed_addon_expands_transitively_not_to_unrelated_addons(self):
        selected = set(verify.affected_modules(["addons/csa_distribution/models/x.py"]))
        self.assertEqual(selected, {"csa_distribution", "csa_sale", "csa_allocation", "csa_stock", "csa_portal"})
        self.assertEqual(verify.affected_modules(["addons/csa_stock/tests/x.py"]), ("csa_stock",))

    def test_shared_and_unknown_paths_fail_open_to_full_verification(self):
        for path in ("scripts/verification.py", "scripts/engines.py", ".github/workflows/ci.yml",
                     "addons/unknown/a.py"):
            with self.subTest(path=path):
                self.assertEqual(verify.affected_modules([path]), tuple(verify.DEPENDENCIES))

    def test_only_documentation_skips_native_tests(self):
        self.assertEqual(verify.affected_modules(["README.md", "docs/guide.md"]), ())
        self.assertEqual(verify.select_modules(None, "irrelevant"), tuple(verify.DEPENDENCIES))
        with self.assertRaises(ValueError):
            verify.select_modules("--help", "irrelevant")

    def test_pr_selection_uses_merge_base_and_considers_both_sides_of_moves(self):
        with patch.object(verify, "git", side_effect=[b"ancestor\n", b"addons/csa_core/old.py\0docs/new.md\0"]) as git:
            self.assertEqual(verify.select_modules("a" * 40, "head"), tuple(verify.DEPENDENCIES))
        git.assert_any_call("diff", "--name-only", "--no-renames", "-z", "ancestor", "head", "--")


class NativeEvidenceTests(unittest.TestCase):
    case = "odoo.addons.csa_core.tests.test_core.TestCore.test_example"
    start = "odoo.addons.csa_core.tests.test_core: Starting TestCore.test_example ...\n"
    totals = "0 failed, 0 error(s) of 1 tests\n"

    def setUp(self):
        self.discovery = {"imported": [self.case], "selected": {"at_install": [self.case], "post_install": []}}

    def test_selected_test_matches_native_execution(self):
        self.assertEqual(verify.test_results(self.start + self.totals, self.discovery, ["csa_core"]), [self.case])

    def test_default_addon_path_warning_is_not_a_skipped_test(self):
        warning = ("2026-12-11 18:14:37,421 7 WARNING ? odoo.tools.config: option addons_path, "
                   "invalid addons directory '/mnt/extra-addons', skipped \n")
        log = warning * 2 + self.start + self.totals
        self.assertEqual(verify.test_results(log, self.discovery, ["csa_core"]), [self.case])
        for bad_log in (
            log + "odoo.addons.csa_core.tests.test_core: skipped TestCore.test_example\n",
            log.replace("/mnt/extra-addons", "/opt/csa/addons"),
            log.replace("odoo.tools.config:", "odoo.tests.result:"),
            log.replace(", skipped \n", ", skipped TestCore.test_example\n"),
        ):
            with self.subTest(log=bad_log), self.assertRaisesRegex(ValueError, "Required test skipped"):
                verify.test_results(bad_log, self.discovery, ["csa_core"])

    def test_missing_skipped_retried_failed_or_duplicate_results_cannot_pass(self):
        log = self.start + self.totals
        invalid = ("", self.start, "0 failed, 0 error(s) of 0 tests\n",
                   log + "skipped TestCore.test_example", log + "Retrying a failed test",
                   log.replace("0 failed", "1 failed"), log.replace("0 error", "1 error"),
                   self.start + self.start + self.totals.replace("1 tests", "2 tests"))
        for output in invalid:
            with self.subTest(log=output), self.assertRaises(ValueError):
                verify.test_results(output, self.discovery, ["csa_core"])

    def test_wrong_executed_identity_and_absent_discovery_cannot_pass(self):
        invalid = copy.deepcopy(self.discovery)
        invalid["imported"] = []
        with self.assertRaisesRegex(ValueError, "not imported"):
            verify.test_results(self.start + self.totals, invalid, ["csa_core"])
        with self.assertRaisesRegex(ValueError, "identity mismatch"):
            verify.test_results(self.start.replace("test_example", "test_other") + self.totals,
                                self.discovery, ["csa_core"])
        with self.assertRaisesRegex(ValueError, "Missing native test discovery"):
            verify.test_results(self.start + self.totals, self.discovery, ["csa_core", "csa_portal"])

    def test_portal_requires_all_real_browser_markers(self):
        case = self.case.replace("csa_core", "csa_portal")
        discovery = {"imported": [case], "selected": {"post_install": [case]}}
        log = self.start.replace("csa_core", "csa_portal") + self.totals
        for missing in verify.BROWSER_SIGNALS:
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "browser success signal"):
                verify.test_results(log + "\n".join(set(verify.BROWSER_SIGNALS) - {missing}), discovery, ["csa_portal"])
        self.assertEqual(verify.test_results(log + "\n".join(verify.BROWSER_SIGNALS), discovery, ["csa_portal"]), [case])

    def test_database_capacity_evidence_is_required(self):
        verify.require_shm("1B-blocks Avail\n536870912 134217728\n", verify.DB_SHM, "database")
        for data in ("", "wrong header\n536870912 134217728", "1B-blocks Avail\n536870912 134217727",
                     "1B-blocks Avail\n67108864 67108864", "1B-blocks Avail\n536870912 536870913"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                verify.require_shm(data, verify.DB_SHM, "database")

    def test_engine_progress_may_precede_but_not_follow_or_repeat_df_output(self):
        progress = (" Volume p_odoo-data Creating\n Volume p_odoo-data Created\n"
                    " Container p-odoo-run-353cde015bb3 Created\n")
        verify.require_shm(progress + "1B-blocks     Avail\n268435456 268435456\n", verify.ODOO_SHM, "Odoo")
        for data in (progress + "1B-blocks Avail\n268435456 268435456\ntrailing\n",
                     "1B-blocks Avail\n1 1\n1B-blocks Avail\n268435456 268435456\n", progress):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, "Missing Odoo"):
                verify.require_shm(data, verify.ODOO_SHM, "Odoo")

    def test_odoo_shared_memory_must_be_exactly_256_mib(self):
        verify.require_shm("1B-blocks Avail\n268435456 268435456\n", verify.ODOO_SHM, "Odoo")
        for data in ("1B-blocks Avail\n67108864 67108864", "1B-blocks Avail\n536870912 536870912",
                     "1B-blocks Avail\n268435456 67108863"):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, "Odoo shared-memory"):
                verify.require_shm(data, verify.ODOO_SHM, "Odoo")

    def test_every_named_concurrency_case_and_runtime_contract_is_required(self):
        verifier = verify.Verifier.__new__(verify.Verifier)
        verifier.database = MagicMock(return_value="synthetic")
        verifier.odoo = MagicMock()
        verifier.check_installed = MagicMock()
        verifier.shell = MagicMock()
        result = dict(passed=True, independent_cursors=True, native_locks_not_mocked=True, framework_retrying=True)
        cases = [{"case": name, "passed": True} for name in sorted(verify.CONCURRENCY_CASES)]
        verifier.shell.return_value = "CSA_CONCURRENCY_JSON=" + json.dumps(dict(result, cases=cases))
        verifier.concurrency()
        for index in range(len(cases)):
            verifier.shell.return_value = "CSA_CONCURRENCY_JSON=" + json.dumps(dict(result, cases=cases[:index] + cases[index+1:]))
            with self.subTest(missing=cases[index]), self.assertRaisesRegex(ValueError, "coverage incomplete"):
                verifier.concurrency()
        verifier.shell.return_value = "CSA_CONCURRENCY_JSON=" + json.dumps(dict(result, framework_retrying=False, cases=cases))
        with self.assertRaisesRegex(ValueError, "coverage incomplete"):
            verifier.concurrency()


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.verifier = verify.Verifier.__new__(verify.Verifier)
        self.verifier.start = MagicMock()
        self.verifier.cleanup = MagicMock()
        self.verifier.logs = Path("synthetic-logs")

    def test_success_calls_cleanup_and_cleanup_error_is_not_accepted(self):
        with self.verifier.stack():
            pass
        self.verifier.cleanup.assert_called_once_with()
        self.verifier.cleanup.side_effect = RuntimeError("resources left")
        with self.assertRaisesRegex(RuntimeError, "resources left"), self.verifier.stack():
            pass

    def test_failure_preserves_producer_error_even_when_cleanup_fails(self):
        self.verifier.cleanup.side_effect = RuntimeError("resources left")
        producer = subprocess.CalledProcessError(37, ["producer"])
        with self.assertRaises(subprocess.CalledProcessError) as captured, self.verifier.stack():
            raise producer
        self.assertIs(captured.exception, producer)
        self.verifier.cleanup.assert_called_once_with()

    def test_failed_start_also_enters_cleanup(self):
        self.verifier.start.side_effect = RuntimeError("partial start")
        with self.assertRaisesRegex(RuntimeError, "partial start"), self.verifier.stack():
            self.fail("must not verify a partially started stack")
        self.verifier.cleanup.assert_called_once_with()

    def test_stop_signal_is_preserved_and_cannot_interrupt_teardown(self):
        observed = []

        def cleanup():
            observed.extend(signal.getsignal(number) for number in verify.STOP_SIGNALS)
            for number in verify.STOP_SIGNALS:  # repeated stops during teardown
                signal.raise_signal(number)
            observed.append("finished")
        self.verifier.cleanup.side_effect = cleanup
        with stop_handlers(), patch.object(sys, "stderr", io.StringIO()):
            with self.assertRaises(SystemExit) as captured, self.verifier.stack():
                signal.raise_signal(signal.SIGTERM)
            self.assertEqual(captured.exception.code, 128 + signal.SIGTERM)
            self.assertEqual(observed[-1], "finished")
            for handler in observed[:-1]:  # neither the raising handler nor a discarding SIG_IGN
                self.assertNotIn(handler, (verify.on_stop, signal.SIG_IGN, signal.SIG_DFL,
                                           signal.default_int_handler))
            self.assertIs(signal.getsignal(signal.SIGTERM), verify.on_stop)

    def test_first_stop_during_successful_teardown_ends_the_invocation_after_cleanup(self):
        for number in verify.STOP_SIGNALS:
            finished = []

            def cleanup():
                signal.raise_signal(number)
                signal.raise_signal(signal.SIGTERM)  # a later, different stop must not win
                finished.append(True)
            self.verifier.cleanup.side_effect = cleanup
            stderr = io.StringIO()
            with self.subTest(signal=number), stop_handlers(), patch.object(sys, "stderr", stderr):
                with self.assertRaises(SystemExit) as captured:
                    with self.verifier.stack():
                        pass
                    self.fail("success must not be reported after a stop")
                self.assertEqual(captured.exception.code, 128 + number)
                self.assertEqual(finished, [True])
                self.assertIn(f"Stop signal {number} received during teardown", stderr.getvalue())

    def test_stop_during_teardown_keeps_earlier_failure_and_cleanup_diagnostics(self):
        producer = subprocess.CalledProcessError(37, ["producer"])

        def cleanup():
            signal.raise_signal(signal.SIGHUP)
            raise RuntimeError("volumes still present: synthetic")
        self.verifier.cleanup.side_effect = cleanup
        stderr = io.StringIO()
        with stop_handlers(), patch.object(sys, "stderr", stderr):
            with self.assertRaises(SystemExit) as captured, self.verifier.stack():
                raise producer
        self.assertEqual(captured.exception.code, 128 + signal.SIGHUP)
        self.assertIsInstance(captured.exception.__cause__, RuntimeError)
        self.assertIs(captured.exception.__context__, producer)
        self.assertIn("Cleanup also failed: volumes still present: synthetic", stderr.getvalue())
        self.assertIn("Earlier failure: CalledProcessError(37", stderr.getvalue())

    def test_stop_during_controlled_failure_teardown_is_not_accepted_as_success(self):
        def cleanup():
            signal.raise_signal(signal.SIGTERM)
            self.verifier.cleaned = True
        self.verifier.cleanup.side_effect = cleanup
        self.verifier.odoo_run = MagicMock(side_effect=subprocess.CalledProcessError(
            37, ["podman", "run", "python3", "-c", "raise SystemExit(37)"]))
        with stop_handlers(), patch.object(sys, "stderr", io.StringIO()), \
                patch.object(verify, "Verifier", return_value=self.verifier), \
                self.assertRaises(SystemExit) as captured:
            verify.verify_failure_cleanup("a" * 40, engines.Runtime("docker"))
        self.assertEqual(captured.exception.code, 128 + signal.SIGTERM)

    def test_stop_during_first_teardown_starts_no_further_project_or_success(self):
        self.verifier.cleanup.side_effect = lambda: signal.raise_signal(signal.SIGTERM)
        self.verifier.verify = MagicMock()
        args = MagicMock(static=False, pr_base=None, check_failure_cleanup=True)
        runtime = engines.Runtime("docker")
        stdout = io.StringIO()
        with stop_handlers(), patch.object(sys, "stderr", io.StringIO()), patch.object(sys, "stdout", stdout), \
                patch.object(verify, "parse_args", return_value=(args, runtime)), \
                patch.object(verify, "require_clean_source"), patch.object(verify, "static_checks"), \
                patch.object(verify, "git", return_value=b"a" * 40), \
                patch.object(engines, "check_host", return_value=runtime), \
                patch.object(verify, "Verifier", return_value=self.verifier), \
                patch.object(verify, "verify_failure_cleanup") as second, \
                self.assertRaises(SystemExit) as captured:
            verify.main()
        self.assertEqual(captured.exception.code, 128 + signal.SIGTERM)
        self.verifier.verify.assert_called_once()
        second.assert_not_called()
        self.assertNotIn("Verification passed", stdout.getvalue())

    def test_normal_teardown_of_both_engines_completes_through_repeated_stops(self):
        for runtime in ("docker", "podman"):
            verifier = verify.Verifier.__new__(verify.Verifier)
            verifier.engine = engines.engine_for(engines.Runtime(runtime), "proj", Path("x"))
            verifier.logs, verifier.project, verifier.started, verifier.cleaned = Path("x"), "proj", True, False
            verifier.start = MagicMock()
            steps, sessions = [], []
            listed = {"teardown-list-containers": "c1\n", "teardown-list-volumes": "v1\n",
                      "teardown-list-networks": "n1\n"}

            def run(step, _argv, **_):
                steps.append(step)
                sessions.append(verifier.tearing_down)
                signal.raise_signal(signal.SIGTERM if len(steps) % 2 else signal.SIGINT)
                return listed.get(step, "")
            verifier.run = MagicMock(side_effect=run)
            with self.subTest(runtime=runtime), stop_handlers(), patch.object(sys, "stderr", io.StringIO()), \
                    patch.object(sys, "stdout", io.StringIO()):
                with self.assertRaises(SystemExit) as captured, verifier.stack():
                    pass
                self.assertEqual(captured.exception.code, 128 + signal.SIGTERM)
                self.assertTrue(verifier.cleaned)
                self.assertEqual(steps[-3:], ["teardown-containers", "teardown-volumes", "teardown-networks"])
                self.assertTrue(all(sessions))
                self.assertFalse(verifier.tearing_down)
                if runtime == "podman":
                    self.assertEqual([step for step in steps if step.startswith("remove-")],
                                     ["remove-containers", "remove-volumes", "remove-networks"])
                else:
                    self.assertEqual(steps[0], "teardown")

    def test_teardown_commands_run_in_their_own_session_and_others_do_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            verifier = verify.Verifier.__new__(verify.Verifier)
            verifier.logs, verifier.env = Path(tmp), {}
            done = subprocess.CompletedProcess([], 0)
            with patch.object(verify.subprocess, "run", return_value=done) as run, \
                    patch.object(sys, "stdout", io.StringIO()):
                verifier.run("ordinary", ["true"])
                verifier.tearing_down = True
                verifier.run("teardown-step", ["true"])
            self.assertEqual([record.kwargs["start_new_session"] for record in run.call_args_list], [False, True])

    def test_teardown_queries_each_owned_resource_type_and_rejects_any_residue(self):
        for runtime, label in (("docker", "com.docker.compose.project"), ("podman", "csa.verify.project")):
            with self.subTest(runtime=runtime):
                self.verifier.engine = engines.engine_for(engines.Runtime(runtime), "current-owned-project", Path("x"))
                self.verifier.run = MagicMock(side_effect=["leftover\n", "", ""])
                with self.assertRaisesRegex(RuntimeError, "leftover"):
                    self.verifier.require_empty_project("teardown")
                self.assertEqual(self.verifier.run.call_count, 3)
                for record in self.verifier.run.call_args_list:
                    self.assertEqual(record.args[1][0], runtime)
                    self.assertEqual(record.args[1][-2:], ["--filter", f"label={label}=current-owned-project"])
                self.assertIn("-aq", self.verifier.run.call_args_list[0].args[1])  # stopped containers too


class SourceMaterializationTests(unittest.TestCase):
    @staticmethod
    def archive(*members):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            for info, data in members:
                archive.addfile(info, io.BytesIO(data) if data is not None else None)
        return buffer.getvalue()

    @staticmethod
    def member(name, kind=tarfile.REGTYPE, data=b"", mode=0o644, linkname=""):
        info = tarfile.TarInfo(name)
        info.type, info.mode, info.size, info.linkname = kind, mode, len(data), linkname
        return info, data

    def test_regular_files_and_modes_only_from_committed_archive(self):
        payload = self.archive(self.member("addons/", tarfile.DIRTYPE, mode=0o775),
                               self.member("addons/a.py", data=b"x = 1\n", mode=0o664),
                               self.member("scripts/run.sh", data=b"#!/bin/sh\n", mode=0o775))
        previous = os.umask(0o077)  # A private caller umask must not hide add-ons from Odoo.
        try:
            with tempfile.TemporaryDirectory() as tmp, patch.object(verify, "git", return_value=payload) as git:
                Path(tmp).chmod(0o2770)
                verify.archive_source("a" * 40, tmp, "addons", "scripts")
                root = Path(tmp)
                self.assertEqual((root / "addons/a.py").read_bytes(), b"x = 1\n")
                self.assertEqual((root / "addons/a.py").stat().st_mode & 0o777, 0o644)
                self.assertEqual((root / "scripts/run.sh").stat().st_mode & 0o777, 0o755)
                for directory in ("addons", "scripts"):  # explicit and implicit members
                    self.assertEqual((root / directory).stat().st_mode & 0o7777, 0o755)
        finally:
            os.umask(previous)
        git.assert_called_once_with("archive", "a" * 40, "addons", "scripts")

    def test_links_devices_and_escaping_names_are_refused(self):
        invalid = (self.member("addons/link", tarfile.SYMTYPE, linkname="/etc/passwd"),
                   self.member("addons/hard", tarfile.LNKTYPE, linkname="addons/a.py"),
                   self.member("addons/fifo", tarfile.FIFOTYPE),
                   self.member("../escape.py", data=b"x"), self.member("/abs.py", data=b"x"),
                   self.member("addons/../../escape.py", data=b"x"))
        for member in invalid:
            # A test-owned parent holds an unrelated sibling named like the escape target;
            # only the test's own outer directory is inspected for escaped writes.
            with self.subTest(name=member[0].name), tempfile.TemporaryDirectory() as parent:
                sibling = Path(parent) / "escape.py"
                sibling.write_bytes(b"unrelated")
                outer = Path(parent) / "outer"
                root = outer / "extract"
                root.mkdir(parents=True)
                with patch.object(verify, "git", return_value=self.archive(member)), self.assertRaises(ValueError):
                    verify.archive_source("a" * 40, root, "addons")
                self.assertEqual(sorted(outer.rglob("*")), [root])
                self.assertEqual(sibling.read_bytes(), b"unrelated")

    def test_existing_file_is_never_overwritten(self):
        payload = self.archive(self.member("a.py", data=b"one"), self.member("a.py", data=b"two"))
        with tempfile.TemporaryDirectory() as tmp, patch.object(verify, "git", return_value=payload):
            with self.assertRaises(FileExistsError):
                verify.archive_source("a" * 40, tmp, "a.py")
            self.assertEqual((Path(tmp) / "a.py").read_bytes(), b"one")


class AddonBoundaryTests(unittest.TestCase):
    def test_optional_portal_and_unknown_addon_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            addons = root / "addons"
            for name in ORIGINAL_DEPENDENCIES:
                (addons / name).mkdir(parents=True)
            self.assertEqual(approved_modules(root), ORIGINAL_DEPENDENCIES)
            (addons / "csa_portal").mkdir()
            self.assertEqual(approved_modules(root)["csa_portal"], PORTAL_DEPENDENCIES)
            (addons / "unapproved").mkdir()
            with self.assertRaisesRegex(ValueError, "expected add-ons"):
                approved_modules(root)

    def test_manifest_dependency_drift_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            module = Path(tmp) / "csa_core"
            for name in ("__init__.py", "__manifest__.py", "models/__init__.py", "security/ir.model.access.csv", "views/.gitkeep"):
                target = module / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch()
            (module / "__manifest__.py").write_text(repr({"depends": ["base", "portal"]}))
            with self.assertRaisesRegex(ValueError, "exact dependencies"):
                check_manifest(module, ["base"])
