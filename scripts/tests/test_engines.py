"""Offline tests for engine selection, host refusal and Podman lifecycle commands."""

from contextlib import contextmanager
import fcntl
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import engines
import verification as verify

COMPOSE = (Path(__file__).resolve().parents[1] / "compose.verify.yml").read_text()
V1_HOST = {"serviceIsRemote": False, "security": {"rootless": True}, "networkBackend": "netavark",
           "cgroupVersion": "v1", "cgroupControllers": []}
V2_HOST = dict(V1_HOST, cgroupVersion="v2", cgroupControllers=["cpuset", "cpu", "io", "memory", "pids"])


def podman_host(version="4.3.1", **host):
    """Patch capture() with a fake local Podman CLI."""
    answers = {"version": version, "info": json.dumps(dict(V2_HOST, **host))}
    return patch.object(engines, "capture", side_effect=lambda argv: answers[argv[1]])


class SelectionTests(unittest.TestCase):
    def test_docker_is_default_and_podman_is_explicit(self):
        self.assertEqual(engines.select_runtime({}).name, "docker")
        self.assertEqual(engines.select_runtime({"VERIFY_RUNTIME": ""}).name, "docker")
        self.assertEqual(engines.select_runtime({"VERIFY_RUNTIME": "podman"}).name, "podman")

    def test_invalid_selection_and_podman_options_without_podman_are_rejected(self):
        for environ, kwargs, message in (
            ({"VERIFY_RUNTIME": "Podman"}, {}, "not 'Podman'"),
            ({"VERIFY_RUNTIME": "docker-compose"}, {}, "must be docker or podman"),
            ({}, {"allow_uncapped": True}, "require VERIFY_RUNTIME=podman"),
            ({"VERIFY_RUNTIME": "docker"}, {"init_path": "/bin/true"}, "require VERIFY_RUNTIME=podman"),
            ({"VERIFY_RUNTIME": "podman"}, {"init_path": "bin/true"}, "absolute executable"),
            ({"VERIFY_RUNTIME": "podman"}, {"init_path": "/nonexistent/catatonit"}, "absolute executable"),
            ({"VERIFY_RUNTIME": "podman"}, {"init_path": str(Path(__file__))}, "absolute executable"),
        ):
            with self.subTest(environ=environ, kwargs=kwargs), self.assertRaisesRegex(ValueError, message):
                engines.select_runtime(environ, **kwargs)

    def test_cli_rejects_invalid_runtime_and_static_with_engine_options(self):
        script = str(Path(__file__).resolve().parents[1] / "verification.py")
        for environ, args, message in (({"VERIFY_RUNTIME": "bogus"}, ["--static"], "must be docker or podman"),
                                       ({"VERIFY_RUNTIME": "podman"}, ["--static", "--allow-uncapped-podman"],
                                        "--static must be used alone")):
            with self.subTest(args=args):
                proc = subprocess.run([sys.executable, "-B", script, *args], env=dict(os.environ, **environ),
                                      stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
                self.assertEqual(proc.returncode, 2)
                self.assertIn(message, proc.stderr)


class ComposeSettingsTests(unittest.TestCase):
    def test_committed_compose_is_the_single_source_of_pins_limits_and_environment(self):
        settings = engines.compose_settings(COMPOSE)
        self.assertRegex(settings["db"]["image"], r"^docker\.io/library/postgres@sha256:[0-9a-f]{64}$")
        self.assertEqual({key: settings["db"][key] for key in ("mem_limit", "cpus", "shm_size")},
                         {"mem_limit": "768m", "cpus": "0.75", "shm_size": "512m"})
        self.assertEqual({key: settings["odoo"][key] for key in ("mem_limit", "cpus", "shm_size", "init")},
                         {"mem_limit": "2g", "cpus": "1.5", "shm_size": "256m", "init": "true"})
        self.assertEqual(verify.DB_SHM, 512 * 1024**2)
        self.assertEqual(verify.ODOO_SHM, 256 * 1024**2)
        self.assertEqual(settings["odoo"]["environment"]["HOST"], "db")
        self.assertEqual(settings["odoo"]["environment"]["PORT"], "5432")
        self.assertEqual(settings["odoo"]["environment"]["ODOO_TEST_FAILURE_RETRIES"], "0")
        self.assertEqual(settings["db"]["environment"]["POSTGRES_USER"], "odoo")
        self.assertEqual(settings["odoo"]["tmpfs"], "[/mnt/extra-addons]")
        self.assertIn("internal: true", COMPOSE)
        self.assertNotIn("ports", COMPOSE)

    def test_unpinned_missing_or_duplicate_settings_are_refused(self):
        for text, message in (
            (COMPOSE.replace("docker.io/library/postgres@", "postgres@"), "db.image"),
            (re.sub(r"@sha256:[0-9a-f]{64}", ":16", COMPOSE), "db.image"),
            (COMPOSE.replace("    cpus: 0.75\n", ""), "db.cpus"),
            (COMPOSE.replace("    shm_size: 256m\n", ""), "odoo.shm_size"),
            (COMPOSE.replace("    mem_limit: 2g\n", "    mem_limit: 2g\n    mem_limit: 9g\n"), "Duplicate"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                engines.compose_settings(text)


class HostCheckTests(unittest.TestCase):
    podman = engines.Runtime("podman")

    def test_unsupported_remote_rootful_or_cni_podman_is_refused(self):
        for version, host, message in (("4.2.1", {}, "4.2.1 is unsupported"), ("dev", {}, "dev is unsupported"),
                                       ("4.3.1", {"serviceIsRemote": True}, "local rootless"),
                                       ("4.3.1", {"security": {"rootless": False}}, "local rootless"),
                                       ("4.3.1", {"networkBackend": "cni"}, "netavark")):
            with self.subTest(message=message), podman_host(version, **host), \
                    self.assertRaisesRegex(RuntimeError, message):
                engines.check_host(self.podman, COMPOSE)

    def test_caps_are_required_by_default_and_never_silently_dropped(self):
        for host in ({"cgroupVersion": "v1", "cgroupControllers": []},
                     {"cgroupVersion": "v1", "cgroupControllers": ["cpu", "memory"]},
                     {"cgroupControllers": ["memory", "pids"]}):
            with self.subTest(host=host), podman_host(**host), \
                    self.assertRaisesRegex(RuntimeError, "cannot enforce .* --allow-uncapped-podman"):
                engines.check_host(self.podman, COMPOSE)
        with podman_host("5.0.0"):
            runtime = engines.check_host(self.podman, COMPOSE)
        self.assertEqual(runtime.controllers, {"cpu", "memory"})
        self.assertEqual(runtime.uncapped, [])

    def test_explicit_opt_in_warns_and_keeps_every_enforceable_cap(self):
        allowed = engines.Runtime("podman", allow_uncapped=True)
        for host, enforced in (({"cgroupVersion": "v1"}, set()), ({"cgroupControllers": ["memory"]}, {"memory"})):
            stderr = io.StringIO()
            with self.subTest(host=host), podman_host(**host), patch.object(sys, "stderr", stderr):
                runtime = engines.check_host(allowed, COMPOSE)
                self.assertEqual(runtime.controllers, enforced)
                self.assertIn("WARNING: UNCAPPED PODMAN VERIFICATION", stderr.getvalue())
                self.assertIn("one CSA Podman verification", stderr.getvalue())
        with podman_host(), patch.object(sys, "stderr", io.StringIO()) as quiet:
            self.assertEqual(engines.check_host(allowed, COMPOSE).uncapped, [])
        self.assertEqual(quiet.getvalue(), "")

    def test_docker_served_by_podman_is_refused(self):
        answers = iter(["Podman Engine;Conmon;", ""])
        with patch.object(engines, "capture", side_effect=lambda argv: next(answers)), \
                self.assertRaisesRegex(RuntimeError, "served by Podman"):
            engines.check_host(engines.Runtime("docker"), COMPOSE)
        answers = iter(["Engine;containerd;runc;docker-init;", "Docker Compose version v2.29"])
        with patch.object(engines, "capture", side_effect=lambda argv: next(answers)) as capture:
            engines.check_host(engines.Runtime("docker"), COMPOSE)
        self.assertEqual(capture.call_args.args[0], ["docker", "compose", "version"])


class PodmanCommandTests(unittest.TestCase):
    def engine(self, controllers=engines.CAP_CONTROLLERS, init_path=None):
        runtime = engines.Runtime("podman", init_path=init_path, controllers=frozenset(controllers),
                                  services=engines.compose_settings(COMPOSE))
        engine = engines.PodmanEngine(runtime, "proj", Path("/logs"))
        engine.image = "sha256:" + "a" * 64
        return engine

    def test_odoo_runs_exact_image_isolated_with_init_caps_and_private_storage(self):
        argv = self.engine(init_path="/opt/tools/catatonit").odoo_run(["python3", "-c", "raise SystemExit(37)"])
        self.assertEqual(argv[:3], ["podman", "run", "--rm"])
        self.assertEqual(argv[-4:], ["sha256:" + "a" * 64, "python3", "-c", "raise SystemExit(37)"])
        joined = " ".join(argv)
        for expected in ("--init --init-path /opt/tools/catatonit", "--pull never", "--network proj_default",
                         "--label csa.verify.project=proj", "--image-volume ignore", "--shm-size 256m",
                         "--memory 2g", "--cpus 1.5", "--tmpfs /mnt/extra-addons",
                         "--volume proj_odoo-data:/var/lib/odoo:U", "--env HOST=db", "--env PORT=5432"):
            self.assertIn(expected, joined)
        for forbidden in ("--interactive", "--publish", "-p ", "--privileged", "docker.sock", "--network host"):
            self.assertNotIn(forbidden, joined)
        self.assertIn("--interactive", self.engine().odoo_run(["odoo", "shell"], interactive=True))
        self.assertEqual(self.engine().odoo_run(["true"]).count("--init"), 1)

    def test_uncapped_runs_omit_only_unenforceable_limits(self):
        for controllers, present, absent in (((), (), ("--memory", "--cpus")),
                                             (("memory",), ("--memory",), ("--cpus",))):
            argv = self.engine(controllers).odoo_run(["true"])
            with self.subTest(controllers=controllers):
                self.assertIn("--shm-size", argv)
                for flag in present:
                    self.assertIn(flag, argv)
                for flag in absent:
                    self.assertNotIn(flag, argv)

    def test_database_is_labelled_internal_pinned_and_sized_like_compose(self):
        verifier = MagicMock(logs=Path("/logs"), env={})
        engine = self.engine()
        with patch.object(engine, "wait_for_db") as wait:
            engine.start_db(verifier)
        argv = verifier.run.call_args.args[1]
        joined = " ".join(argv)
        for expected in ("--detach --name proj-db", "--network proj_default", "--network-alias db",
                         "--shm-size 512m", "--memory 768m", "--cpus 0.75", "--label csa.verify.project=proj",
                         "--volume proj_postgres-data:/var/lib/postgresql/data"):
            self.assertIn(expected, joined)
        self.assertRegex(argv[-1], r"^docker\.io/library/postgres@sha256:[0-9a-f]{64}$")
        wait.assert_called_once_with(Path("/logs/db-readiness.log"), {})

    def test_prepare_creates_only_labelled_internal_resources(self):
        steps = dict(self.engine().prepare())
        self.assertEqual(steps["network-create"],
                         ["podman", "network", "create", "--internal", "--label", "csa.verify.project=proj",
                          "proj_default"])
        self.assertEqual(sorted(steps), ["network-create", "volume-create-odoo-data", "volume-create-postgres-data"])

    def test_build_uses_docker_format_and_immutable_id_file(self):
        self.assertEqual(self.engine().build("/logs/image-id", "/ctx/Dockerfile", "/ctx"),
                         ["podman", "build", "--format", "docker", "--iidfile", "/logs/image-id",
                          "--file", "/ctx/Dockerfile", "/ctx"])

    def test_bounded_readiness_requires_final_tcp_server_and_fails_if_db_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.engine()
            with patch.object(engines, "probe", side_effect=["", "true", "1"]) as probe, \
                    patch.object(engines.time, "sleep"):
                engine.wait_for_db(Path(tmp) / "ready.log", {})
            self.assertIn("127.0.0.1", probe.call_args_list[0].args[0])
            with patch.object(engines, "probe", side_effect=["", "false"]), patch.object(engines.time, "sleep"), \
                    self.assertRaisesRegex(RuntimeError, "did not accept TCP"):
                engine.wait_for_db(Path(tmp) / "exited.log", {})
            with patch.object(engines, "probe", return_value=""), \
                    self.assertRaisesRegex(RuntimeError, "within 0s"):
                engine.wait_for_db(Path(tmp) / "deadline.log", {}, seconds=0)

    def test_teardown_removes_each_owned_kind_and_reports_partial_failure(self):
        verifier = MagicMock()
        verifier.run.side_effect = ["c1\nc2\n", "", "v1\n", subprocess.CalledProcessError(1, ["rm"]), "n1\n", ""]
        with self.assertRaisesRegex(RuntimeError, "volumes"):
            self.engine().teardown(verifier)
        calls = [record.args[1] for record in verifier.run.call_args_list]
        self.assertEqual(calls[1], ["podman", "container", "rm", "--force", "--time", "30", "--volumes", "c1", "c2"])
        self.assertEqual(calls[3], ["podman", "volume", "rm", "v1"])
        self.assertEqual(calls[5], ["podman", "network", "rm", "n1"])

    def test_partial_start_failure_still_tears_down_created_resources(self):
        verifier = verify.Verifier.__new__(verify.Verifier)
        verifier.engine, verifier.logs, verifier.started = self.engine(), Path("/logs"), False
        verifier.project = "proj"
        verifier.build = MagicMock()
        listed = {"preflight": "", "teardown-list-networks": "proj_default\n"}

        def run(step, argv, **_):
            if step == "volume-create-odoo-data":
                raise subprocess.CalledProcessError(125, argv)
            return listed.get(step, listed.get(step.split("-")[0], ""))
        verifier.run = MagicMock(side_effect=run)
        with self.assertRaises(subprocess.CalledProcessError), verifier.stack():
            self.fail("must not verify a partially started stack")
        steps = [record.args[0] for record in verifier.run.call_args_list]
        self.assertIn("remove-networks", steps)
        self.assertEqual(steps[-3:], ["teardown-containers", "teardown-volumes", "teardown-networks"])


def podman_inventory(**found):
    """Patch capture() with label-filtered Podman listings; any other command fails the test."""
    commands = []

    def capture(argv):
        commands.append(argv)
        kind = {"container": "containers", "volume": "volumes", "network": "networks"}[argv[1]]
        answer = found.get(kind, "")
        if isinstance(answer, Exception):
            raise answer
        return answer
    return patch.object(engines, "capture", side_effect=capture), commands


class SerializationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        lock = patch.object(engines, "lock_path", return_value=Path(tmp.name) / "nested" / "verify.lock")
        lock.start()
        self.addCleanup(lock.stop)

    def test_podman_runs_hold_one_user_lock_and_reject_concurrent_runs(self):
        inventory, commands = podman_inventory()
        with inventory:
            with engines.serialized(engines.Runtime("podman")) as path:
                self.assertEqual(path.read_text(), f"{os.getpid()}\n")
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                with self.assertRaisesRegex(RuntimeError, f"pid {os.getpid()}.*serialized"):
                    with engines.serialized(engines.Runtime("podman")):
                        self.fail("a second run must not start")
            with engines.serialized(engines.Runtime("podman")):
                pass
            admitted = len(commands)
            with engines.serialized(engines.Runtime("docker")) as path:
                self.assertIsNone(path)
        self.assertEqual(admitted, 2 * len(engines.RESOURCE_LISTS))  # the refused run listed nothing
        self.assertEqual(len(commands), admitted)  # Docker keeps its unchanged Compose path

    def test_surviving_csa_workload_from_any_project_blocks_admission_under_the_lock(self):
        survivors = {"containers": "3f2a1b\n"}, {"volumes": "odoo-csa-verify-other_postgres-data\n"}, \
            {"networks": "odoo-csa-verify-other_default\n"}
        for found in survivors:
            inventory, commands = podman_inventory(**found)
            with self.subTest(found=found), inventory:
                with self.assertRaisesRegex(RuntimeError, "Earlier CSA verification resources still exist"
                                            ".*remove only that project's resources"):
                    with engines.serialized(engines.Runtime("podman")):
                        self.fail("must not overlap a surviving CSA workload")
                with self.lock_released():
                    pass
            # Read-only, label-filtered inventory of every kind; nothing is removed or pruned.
            self.assertEqual(commands, [["podman", *listing, "--filter", "label=csa.verify.project"]
                                        for listing in engines.RESOURCE_LISTS.values()])

    def test_uncertain_inventory_fails_closed(self):
        for failure in (RuntimeError("podman container ls failed: cannot connect"),
                        RuntimeError("podman preflight failed: timed out")):
            for kind in engines.RESOURCE_LISTS:
                inventory, commands = podman_inventory(**{kind: failure})
                with self.subTest(kind=kind, failure=failure), inventory, \
                        self.assertRaisesRegex(RuntimeError, f"Cannot establish safe Podman admission: "
                                               f"listing labelled {kind} failed"):
                    with engines.serialized(engines.Runtime("podman")):
                        self.fail("must not start without a trustworthy inventory")
                self.assertEqual({argv[2] for argv in commands}, {"ls"})  # listings only

    def test_retry_is_admitted_once_the_owned_workload_is_gone(self):
        inventory, _ = podman_inventory(containers="3f2a1b\n")
        with inventory, self.assertRaisesRegex(RuntimeError, "still exist"):
            with engines.serialized(engines.Runtime("podman")):
                self.fail("must not start")
        inventory, commands = podman_inventory()
        with inventory, engines.serialized(engines.Runtime("podman")) as path:
            self.assertEqual(path.read_text(), f"{os.getpid()}\n")
        self.assertEqual(len(commands), len(engines.RESOURCE_LISTS))

    @contextmanager
    def lock_released(self):
        """The refused run must not keep the account lock."""
        descriptor = os.open(engines.lock_path(), os.O_RDWR)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(descriptor)


class LockPathTests(unittest.TestCase):
    def test_lock_is_scoped_to_the_account_not_the_worktree_or_home_variable(self):
        account = MagicMock(pw_dir="/home/account")
        with patch.dict(os.environ, {"HOME": "/tmp/elsewhere"}), \
                patch.object(engines.pwd, "getpwuid", return_value=account) as getpwuid:
            path = engines.lock_path()
        getpwuid.assert_called_once_with(os.getuid())
        self.assertEqual(path, Path("/home/account/.cache/odoo-csa-operations/verify-podman.lock"))
        with patch.object(engines.pwd, "getpwuid", side_effect=KeyError("uid")), \
                self.assertRaisesRegex(RuntimeError, "No account entry"):
            engines.lock_path()
