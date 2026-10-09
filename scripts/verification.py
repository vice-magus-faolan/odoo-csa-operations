#!/usr/bin/env python3
"""Canonical bounded verifier. No implicit deployment Compose or retained DB.

All Docker effects are restricted to an explicitly named, owned test project.
Every Odoo process has a read-only, hash-checked source mount and resource caps.
Databases and volumes are retained; only this verifier's new containers stop.
"""
import argparse
import ast
from collections import Counter
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import time
import uuid

from check_modules import ROOT, ORIGINAL_DEPENDENCIES, approved_modules
from cumulative_evidence import pending_external, validate_contract, validate_evidence, validate_receipts

BASELINE = "840c5234064c6f815f67fc0eff71fd1cce1f854f"
LANE = "/srv/projects/kanban-worktrees/odoo-csa-operations/t_78e8666f-cycle-4-member-portal"
LANE_BRANCH = "feature/t_78e8666f-cycle-4-member-portal"
LANE_PROJECT = "odoo-csa-c4-78e8666f"
CANONICAL = "/srv/projects/odoo-csa-operations"
ADDONS_PATH = "/usr/lib/python3/dist-packages/odoo/addons,/mnt/extra-addons"
DATABASE_IMAGE = "postgres@sha256:f1c3376c26f2609ab9f29f71f824103fe2fcd8ee0346485cb6122a4f93df6f94"
DATABASE_SHM_BYTES = 512 * 1024 ** 2
DATABASE_SHM_FREE_BYTES = 128 * 1024 ** 2
ODOO_SHM_BYTES = 256 * 1024 ** 2


def database_identifier(name):
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", name):
        raise ValueError("Database must be a lowercase PostgreSQL identifier, at most 63 characters")
    return name


def require_new_database(name, existing):
    database_identifier(name)
    if name in existing:
        raise ValueError(f"Refusing retained database reuse: {name}")


def source_hash(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(str(path.relative_to(root)).encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()


def test_results(log, discovery):
    """Native Odoo start identities + final aggregate, with zero retries/skips.

    Exact-version result.py emits Starting from startTest; suite teardown precedes
    the global result. A zero-error global result and complete selected identities
    establish passes, not merely a textual inventory. No success is inferred from
    an absent summary. Subtest/class setup errors fail through the native aggregate.
    """
    selected = sum(discovery["selected"].values(), [])
    starts = re.findall(r"odoo\.addons\.(csa_\w+)\.tests\.(\w+): Starting (\w+)\.(test\w+) \.\.\.", log)
    executed = [f"odoo.addons.{module}.tests.{file}.{cls}.{method}" for module, file, cls, method in starts]
    totals = re.findall(r"(\d+) failed, (\d+) error\(s\) of (\d+) tests", log)
    if not selected or not totals:
        raise ValueError("Missing required discovery or native Odoo final result")
    failed, errored, count = map(int, totals[-1])
    if failed or errored or count != len(executed):
        raise ValueError(f"Native result/count mismatch: {totals[-1]}, executed={len(executed)}")
    if Counter(selected) != Counter(executed) or len(set(selected)) != len(selected):
        raise ValueError("Imported/selected/executed identity mismatch (or retry)")
    if re.search(r"\bskipped\b|Retrying a failed test|Test suite halted", log, re.I):
        raise ValueError("Required test skipped, retried or suite halted")
    return {"imported": discovery["imported"], "selected": discovery["selected"],
            "executed": executed, "passed": executed, "failed": [], "errored": [], "skipped": [],
            "count": count}


def assert_mounts(info, source, scripts, project):
    labels = info["Config"]["Labels"]
    if labels.get("com.docker.compose.project") != project:
        raise ValueError("Wrong Compose project")
    if labels.get("com.docker.compose.service") != "odoo":
        raise ValueError("Wrong Odoo service identity")
    binds = {item["Destination"]: item for item in info["Mounts"] if item["Type"] == "bind"}
    for target, expected in (("/mnt/extra-addons", source), ("/mnt/verify", scripts)):
        mount = binds.get(target)
        if not mount or mount["Source"] != str(expected) or mount["RW"]:
            raise ValueError(f"Wrong or writable source mount at {target}")
    host = info["HostConfig"]
    if host["Memory"] != 2 * 1024 ** 3 or host["NanoCpus"] != 1500000000:
        raise ValueError("Missing Odoo resource bounds")
    if host.get("ShmSize") != ODOO_SHM_BYTES:
        raise ValueError("Wrong Odoo shared-memory bound")
    for item in info["Mounts"]:
        if item["Type"] == "volume" and not item["Name"].startswith(project + "_"):
            raise ValueError("External/shared volume forbidden")


def marker(output, prefix):
    lines = [line[len(prefix):] for line in output.splitlines() if line.startswith(prefix)]
    if len(lines) != 1:
        raise ValueError(f"Missing or duplicate evidence signal {prefix}")
    return json.loads(lines[0])


def database_shared_memory(output):
    """Check real tmpfs capacity, not merely Docker's configured ceiling."""
    rows = output.splitlines()
    if len(rows) != 2 or rows[0].split() != ["1B-blocks", "Avail"]:
        raise ValueError("Missing database shared-memory filesystem evidence")
    size, available = map(int, rows[1].split())
    if size != DATABASE_SHM_BYTES or not DATABASE_SHM_FREE_BYTES <= available <= size:
        raise ValueError("Insufficient or unexpected database shared-memory capacity")
    return {"size_bytes": size, "available_bytes": available,
            "minimum_available_bytes": DATABASE_SHM_FREE_BYTES}


class Verifier:
    def __init__(self, stack=False, five=False):
        self.stack = stack
        self.five = five
        self.token = uuid.uuid4().hex[:16]
        self.root = ROOT.resolve()
        if str(self.root) not in {LANE, CANONICAL}:
            raise ValueError("Only the registered lane or canonical delivery source is approved")
        self.project = LANE_PROJECT if str(self.root) == LANE else "odoo-csa-verify-" + self.token
        self.artifacts = self.root / "artifacts" / "cycle4" / self.token
        self.artifacts.mkdir(parents=True)
        self.commands = []
        self.checks = {}
        self.env = dict(os.environ)
        self.env.update(CSA_TEST_SOURCE=str(self.root / "addons"), CSA_TEST_SCRIPTS=str(self.root / "scripts"))
        self.compose = ["docker", "compose", "--project-name", self.project,
                        "--project-directory", str(self.root), "--env-file", "/dev/null",
                        "--file", str(self.root / "scripts/compose.verify.yml")]
        self.started = False
        self.image = None
        self.containers = []

    def run(self, name, argv, input_text=None, env=None):
        result = subprocess.run(argv, cwd=self.root, env=env or self.env, input=input_text,
                                text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        path = self.artifacts / (name + ".log")
        path.write_text(result.stdout)
        self.commands.append({"id": name, "argv": argv, "exit_status": result.returncode,
                              "log": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        print(f"{name}: exit={result.returncode} log={path}", flush=True)
        if result.returncode:
            raise RuntimeError(f"{name} failed; inspect {path}")
        return result.stdout

    def compose_run(self, name, args, input_text=None):
        return self.run(name, self.compose + args, input_text)

    def inspect(self, name, target):
        raw = json.loads(subprocess.check_output(["docker", "inspect", target], text=True))[0]
        config = raw.get("Config", {})
        safe = {key: raw[key] for key in ("Id", "Image", "State", "Mounts", "HostConfig") if key in raw}
        safe["Config"] = {key: config[key] for key in ("Labels", "User", "Image") if key in config}
        (self.artifacts / (name + ".json")).write_text(json.dumps(safe, indent=2))
        return safe

    def source_preflight(self):
        self.head = self.run("head", ["git", "rev-parse", "HEAD"]).strip()
        self.branch = self.run("branch", ["git", "branch", "--show-current"]).strip()
        if self.run("clean", ["git", "status", "--porcelain=v1"]).strip():
            raise ValueError("Canonical verification requires committed clean tracked/untracked source")
        if str(self.root) == LANE and self.branch != LANE_BRANCH:
            raise ValueError("Registered lane branch mismatch")
        if str(self.root) == CANONICAL and self.branch != "main":
            raise ValueError("Canonical delivery requires main, not another source lane")
        self.run("base", ["git", "merge-base", "--is-ancestor", BASELINE, "HEAD"])
        registered = self.run("worktrees", ["git", "worktree", "list", "--porcelain"])
        if f"worktree {self.root}\nHEAD {self.head}\nbranch refs/heads/{self.branch}\n" not in registered:
            raise ValueError("Source is not a registered branch worktree")
        self.modules = list(approved_modules())
        if self.five:
            self.modules = list(ORIGINAL_DEPENDENCIES)
        else:
            self.mapping_contract()

    def static_preflight(self):
        self.run("diff", ["git", "diff", "--check"])
        self.run("structure", ["python3", "scripts/check_repo.py"])
        self.run("dependencies", ["python3", "scripts/check_modules.py"])
        self.run("complexity", ["python3", "scripts/check_complexity.py"])
        for folder in ("addons", "scripts"):
            for path in (self.root / folder).rglob("*.py"):
                compile(path.read_text(), str(path), "exec")
        self.run("negative", ["python3", "-m", "unittest", "discover", "-s", "scripts/tests", "-v"])
        self.checks["structure"] = {"passed": True, "evidence_output": "dependencies.log"}
        self.checks["negative"] = {"passed": True, "evidence_output": "negative.log"}

    def capacity_preflight(self):
        available = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
        memory_bytes = int(available["MemAvailable"].split()[0]) * 1024
        disk_bytes = shutil.disk_usage(self.root).free
        if memory_bytes < 4 * 1024 ** 3 or disk_bytes < 10 * 1024 ** 3:
            raise ValueError("Insufficient capacity: require 4 GiB available RAM and 10 GiB disk")
        self.checks["capacity"] = {"passed": True, "available_memory_bytes": memory_bytes,
                                   "free_disk_bytes": disk_bytes}

    def preflight(self):
        self.source_preflight()
        self.static_preflight()
        self.capacity_preflight()
        self.legacy_before = self.existing_service_identity()
        collision = self.run("project-containers", ["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project={self.project}", "--format", "{{.ID}}"])
        if collision.strip():
            # Existing approved lane DB is permitted only with matching owner/path
            # labels and exclusively stopped processes. Never take over a live UI.
            self.require_retained_project()
        self.build_image()
        self.env["CSA_TEST_IMAGE"] = self.image
        config = json.loads(subprocess.check_output(self.compose + ["config", "--format", "json"], cwd=self.root, env=self.env, text=True))
        (self.artifacts / "compose-volumes.json").write_text(json.dumps(config["volumes"], indent=2))
        for volume in config["volumes"].values():
            if volume.get("external") or not volume["name"].startswith(self.project + "_"):
                raise ValueError("Shared/legacy volume in test config")
        self.started = True
        self.compose_run("db-start", ["up", "--detach", "--wait", "--wait-timeout", "180", "db"])
        self.db_id = self.compose_run("db-id", ["ps", "-q", "db"]).strip()
        db = self.inspect("db-identity", self.db_id)
        self.validate_database_container(db)
        self.database_capacity_probe(db)
        self.sql("database-list", "postgres", "SELECT datname FROM pg_database ORDER BY datname")
        self.checks["runtime"] = {"passed": False}

    def validate_database_container(self, info):
        labels = info["Config"]["Labels"]
        host = info["HostConfig"]
        if labels.get("com.docker.compose.project") != self.project or labels.get("com.docker.compose.service") != "db":
            raise ValueError("Wrong database project/service")
        if info["State"]["Health"]["Status"] != "healthy" or host["PortBindings"]:
            raise ValueError("Database health/network identity mismatch")
        if host["Memory"] != 768 * 1024 ** 2 or host["NanoCpus"] != 750000000:
            raise ValueError("Missing database resource bounds")
        if host.get("ShmSize") != DATABASE_SHM_BYTES or info["Config"].get("Image") != DATABASE_IMAGE:
            raise ValueError("Wrong database shared-memory bound or pinned image")
        volumes = [item["Name"] for item in info["Mounts"] if item["Type"] == "volume"]
        if volumes != [self.project + "_postgres-data"]:
            raise ValueError("Unexpected database volume")

    def database_capacity_probe(self, info):
        output = self.compose_run("db-shared-memory", ["exec", "--no-TTY", "db",
                                  "df", "--block-size=1", "--output=size,avail", "/dev/shm"])
        self.checks["database-runtime"] = {
            "passed": True, "evidence_output": "db-shared-memory.log",
            "container": info["Id"], "image": info["Image"], "image_reference": DATABASE_IMAGE,
            "memory_limit_bytes": info["HostConfig"]["Memory"],
            "shared_memory": database_shared_memory(output),
        }

    def existing_service_identity(self):
        ids = subprocess.check_output(["docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=odoo-csa-cycle1"], text=True).split()
        if not ids:
            return []
        data = json.loads(subprocess.check_output(["docker", "inspect", *ids], text=True))
        return [{"id": info["Id"], "started_at": info["State"]["StartedAt"], "image": info["Image"],
                 "mounts": info["Mounts"], "ports": info["HostConfig"]["PortBindings"]} for info in data]

    def require_retained_project(self):
        if self.project != LANE_PROJECT:
            raise ValueError("Unexpected verification project collision")
        ids = subprocess.check_output(["docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project={self.project}"], text=True).split()
        infos = json.loads(subprocess.check_output(["docker", "inspect", *ids], text=True))
        for info in infos:
            labels = info["Config"]["Labels"]
            if labels.get("com.docker.compose.project.working_dir") != str(self.root):
                raise ValueError("Existing project belongs to another source")
            if info["State"]["Running"]:
                raise ValueError("Existing approved project must be stopped before canonical verification")
            if labels.get("com.docker.compose.service") not in {"db", "odoo"}:
                raise ValueError("Unknown retained service")

    def build_image(self):
        recipe = self.root / "scripts/test-runtime.Dockerfile"
        tag = "odoo-csa-test-" + hashlib.sha256(recipe.read_bytes()).hexdigest()[:16]
        # Pin the executed image by immutable ID, never by the build tag.
        self.run("build", ["docker", "build", "--memory=2g", "--cpu-quota=150000",
                           "--tag", tag, "--file", str(recipe), str(self.root / "scripts")],
                 env={**self.env, "DOCKER_BUILDKIT": "0"})
        identity = json.loads(subprocess.check_output(["docker", "image", "inspect", tag], text=True))[0]
        self.image = identity["Id"]
        self.image_identity = {"id": self.image, "repo_digests": identity["RepoDigests"],
                               "recipe_sha256": hashlib.sha256(recipe.read_bytes()).hexdigest(),
                               "base_digest": "odoo@sha256:144175ec0039d52daff1d79f7e51c9281ca3c98b96c830feb49d09764a9f5d7c"}

    def sql(self, name, database, statement):
        database_identifier(database)
        return self.compose_run(name, ["exec", "--no-TTY", "db", "psql", "-v", "ON_ERROR_STOP=1", "-U", "odoo", "-d", database, "-Atc", statement])

    def fresh(self, suffix, explicit=None):
        name = database_identifier(explicit or f"csa_c4_{self.token}_{suffix}")
        existing = self.sql(suffix + "-existing", "postgres", "SELECT datname FROM pg_database").splitlines()
        require_new_database(name, existing)
        # Atomic CREATE DATABASE: even a racing creator fails instead of allowing reuse.
        self.compose_run(suffix + "-create", ["exec", "--no-TTY", "db", "createdb", "-U", "odoo", "--template=template0", "--encoding=UTF8", name])
        return name

    def odoo(self, name, database, args, extra_env=None, input_text=None, shell=False):
        container = self.project + "-" + self.token + "-" + name
        command = ["run", "--detach", "--no-deps", "--name", container]
        if shell:
            command = ["run", "--no-TTY", "--no-deps", "--name", container]
        for key, value in (extra_env or {}).items():
            command += ["--env", key + "=" + value]
        command += ["odoo"]
        if shell:
            command += ["odoo", "shell"]
        command += ["--addons-path=" + ADDONS_PATH, "--http-interface=127.0.0.1", "--workers=0", "--max-cron-threads=0", "--limit-time-real=1200", "--limit-time-cpu=1200", "-d", database] + args
        self.containers.append(container)
        output = self.compose_run(name + "-launch", command, input_text)
        info = self.inspect(name + "-identity", container)
        assert_mounts(info, Path(self.env["CSA_TEST_SOURCE"]), self.root / "scripts", self.project)
        if info["Image"] != self.image:
            raise ValueError("Executed Odoo image differs from pinned candidate")
        if shell:
            if info["State"]["ExitCode"]:
                raise RuntimeError("Odoo shell failed")
            return output
        status = self.run(name + "-wait", ["docker", "wait", container]).strip()
        output = self.run(name, ["docker", "logs", container])
        if status != "0":
            raise RuntimeError(f"Odoo {name} failed with status {status}")
        return output

    def shell(self, name, database, script, variables=None, modules=None):
        command = f"exec(compile(open('/mnt/verify/{script}').read(), '{script}', 'exec'))\n"
        tags = ",".join("/" + module for module in (modules or self.modules))
        return self.odoo(name, database, ["--no-http"], {**(variables or {}), "CSA_DISCOVERY_TAGS": tags}, command, shell=True)

    def installed(self, name, database, modules):
        rows = self.sql(name + "-modules", database, "SELECT name || ':' || state FROM ir_module_module WHERE name LIKE 'csa_%' ORDER BY name").splitlines()
        expected = sorted(module + ":installed" for module in modules)
        installed = sorted(row for row in rows if row.endswith(":installed"))
        if installed != expected:
            raise ValueError(f"Wrong installed module identity: {rows}")
        return rows

    def install_test(self, name, database, modules, update=False):
        init = "--update" if update else "--init"
        args = [init, ",".join(modules), "--without-demo=True", "--stop-after-init", "--test-enable",
                "--test-tags=" + ",".join("/" + module for module in modules), "--log-handler=odoo.tests.stats:DEBUG"]
        if update and "csa_portal" in modules:
            args += ["--init=csa_portal"]
        log = self.odoo(name, database, args)
        self.installed(name, database, modules)
        output = self.shell(name + "-discovery", database, "test_discovery.py", {"CSA_DISCOVERY_MODULES": ",".join(modules)}, modules)
        discovery = marker(output, "CSA_DISCOVERY_JSON=")
        results = test_results(log, discovery)
        stage = json.loads((self.root / "scripts/cycle4_verification_contract.json").read_text())["stage"]
        if "csa_portal" in modules and stage != "preparation":
            signals = ["CSA_READONLY_BROWSER_OK", "CSA_PEER_BROWSER_OK"]
            if stage in {"actions", "cumulative"}:
                signals.append("CSA_ACTION_BROWSER_OK")
            if any(signal not in log for signal in signals):
                raise ValueError("Required member browser success signal absent")
            results["browser_signals"] = signals
        path = self.artifacts / (name + ".json")
        path.write_text(json.dumps(results, indent=2))
        self.checks[name] = {"passed": True, "evidence_output": path.name, "database": database, "results": results}

    def member_concurrency(self, database):
        output = self.shell("member-concurrency", database, "member_concurrency.py")
        result = marker(output, "CSA_CONCURRENCY_JSON=")
        required = {
            "request_first_duplicate_busy_replay_lock_snapshot",
            "request_first_parallel_member_lock_busy_then_snapshot",
            "conflicting_parallel_dispositions", "parallel_different_date_membership_quota",
            "lock_first_stale_RR", "membership_cancel_first", "distribution_cancel_first",
            "ownership_change_first", "policy_edit_first", "native_fulfillment_first",
            "generation_stale_eligible_count", "cutoff_crosses_retry",
            "independent_transaction_fault_rollback", "native_whole_request_retry_exhaustion_no_success",
            "site_company_writer_first_skip", "site_company_request_first_skip",
            "site_company_writer_first_donation_intent", "site_company_request_first_donation_intent",
        }
        cases = result.get("cases", [])
        if (not all(result.get(key) is True for key in ("passed", "independent_cursors", "native_locks_not_mocked", "framework_retrying"))
                or len(cases) != len(required) or {case["case"] for case in cases} != required
                or any(case.get("passed") is not True for case in cases)):
            raise ValueError("Required independent transaction proof absent or failed")
        path = self.artifacts / "member-concurrency.json"
        path.write_text(json.dumps(result, indent=2))
        self.checks["member-concurrency"] = {"passed": True, "evidence_output": path.name, "database": database, "results": result}

    def probe(self):
        container = self.project + "-" + self.token + "-probe"
        self.containers.append(container)
        output = self.compose_run("runtime-probe", ["run", "--no-TTY", "--no-deps", "--name", container,
                                                    "--entrypoint", "python3", "odoo", "/mnt/verify/runtime_probe.py"])
        info = self.inspect("probe-identity", container)
        assert_mounts(info, self.root / "addons", self.root / "scripts", self.project)
        result = marker(output, "CSA_PROBE_JSON=")
        if result["source_sha256"] != source_hash(self.root / "addons") or result["uid"] == 0:
            raise ValueError("Unreadable/wrong source or root Odoo user")
        if abs(time.time() - result["utc_epoch"]) > 10:
            raise ValueError("Container/host UTC disagreement (not a synchronization guarantee)")
        self.checks["runtime"] = {"passed": True, "evidence_output": "runtime-probe.log", "probe": result,
                                  "project": self.project, "image": self.image_identity}

    def upgrade(self):
        archive = self.artifacts / "baseline.tar"
        with archive.open("wb") as stream:
            subprocess.run(["git", "archive", BASELINE, "addons"], cwd=self.root, stdout=stream, check=True)
        baseline = self.artifacts / "baseline"
        baseline.mkdir()
        with tarfile.open(archive) as stream:
            stream.extractall(baseline, filter="data")
        self.env["CSA_TEST_SOURCE"] = str(baseline / "addons")
        database = self.fresh("upgrade")
        originals = list(ORIGINAL_DEPENDENCIES)
        self.odoo("baseline-install", database, ["--init=" + ",".join(originals), "--without-demo=True", "--stop-after-init"])
        self.installed("baseline", database, originals)
        baseline_discovery = marker(self.shell("baseline-discovery", database, "test_discovery.py", {"CSA_DISCOVERY_MODULES": ",".join(originals)}, originals), "CSA_DISCOVERY_JSON=")
        baseline_cases = set(sum(baseline_discovery["selected"].values(), []))
        if not baseline_cases or not baseline_cases.issubset(self.checks["install-six"]["results"]["passed"]):
            raise ValueError("Candidate omitted original named baseline coverage")
        (self.artifacts / "baseline-discovery.json").write_text(json.dumps(baseline_discovery, indent=2))
        before = marker(self.shell("baseline-fixture", database, "upgrade_fixture.py", {"CSA_FIXTURE_PHASE": "create"}), "CSA_FIXTURE_JSON=")
        (self.artifacts / "baseline-fixture.json").write_text(json.dumps(before, indent=2))
        # Each one-off process has exited before source is changed. No live mounted
        # branch is switched, canonical main remains untouched.
        self.env["CSA_TEST_SOURCE"] = str(self.root / "addons")
        self.install_test("upgrade-tests", database, self.modules, update=True)
        after = marker(self.shell("upgrade-compare", database, "upgrade_fixture.py", {
            "CSA_FIXTURE_PHASE": "compare", "CSA_BASELINE_SNAPSHOT": json.dumps(before, default=str),
        }), "CSA_FIXTURE_JSON=")
        (self.artifacts / "upgrade.json").write_text(json.dumps(after, indent=2))
        self.checks["upgrade"] = {"passed": after["preserved"], "evidence_output": "upgrade.json",
                                  "database": database, "baseline": BASELINE,
                                  "baseline_archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                                  "baseline_source_sha256": source_hash(baseline / "addons"), "comparison": after}

    def stack_probe(self, database):
        # Published UI only in the explicitly approved lane; canonical policy runs
        # nonpublished ephemeral test containers, never owns legacy listeners.
        if str(self.root) != LANE:
            raise ValueError("Persistent localhost application probe is authorized only for the registered lane")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 8089))
        override = self.artifacts / "compose.app.json"
        override.write_text(json.dumps({"services": {"odoo": {
            "ports": ["127.0.0.1:8089:8069"],
            "healthcheck": {"test": ["CMD-SHELL", "python3 -c \"from urllib.request import urlopen; assert urlopen('http://127.0.0.1:8069/web/login', timeout=5).status == 200\""], "interval": "5s", "timeout": "10s", "retries": 36, "start_period": "10s"},
            "command": ["--addons-path=" + ADDONS_PATH, "--http-interface=0.0.0.0", "--workers=0", "--max-cron-threads=0", "-d", database, "--db-filter=^" + database + "$"],
        }}}))
        compose = self.compose + ["--file", str(override)]
        self.run("app-start", compose + ["up", "--detach", "--wait", "--wait-timeout", "180", "odoo"])
        app = self.compose_run("app-id", ["ps", "-q", "odoo"]).strip()
        info = self.inspect("app-identity", app)
        assert_mounts(info, self.root / "addons", self.root / "scripts", self.project)
        if info["State"]["Health"]["Status"] != "healthy" or info["HostConfig"]["PortBindings"] != {"8069/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8089"}]}:
            raise ValueError("Application health/listener mismatch")
        self.run("app-http", ["curl", "--fail", "--show-error", "http://127.0.0.1:8089/web/login"])
        # Installation state plus ORM probe is the CSA application proof, not the
        # generic database selector or a claim of unimplemented member behavior.
        self.checks["runtime"]["app"] = {"container": app, "database": database, "port": "127.0.0.1:8089", "health": "healthy"}

    def mapping_contract(self):
        mapping = json.loads((self.root / "scripts/cycle4_verification_contract.json").read_text())
        requirements = json.loads((self.root / "scripts/cycle4_acceptance_contract.json").read_text())["requirements"]
        validate_contract(mapping, requirements, BASELINE)
        return mapping

    def cumulative_evidence(self):
        (self.artifacts / "current-commands.json").write_text(json.dumps(self.commands, indent=2))
        self.run("cumulative-evidence", ["python3", "scripts/cumulative_evidence.py", str(self.artifacts), self.head])
        evidence = json.loads((self.artifacts / "cumulative-evidence.json").read_text())
        validate_evidence(evidence, self.head)
        self.checks["cumulative-evidence"] = {"passed": True, "evidence_output": "cumulative-evidence.json"}

    def validate_mapping(self):
        if self.five:
            return  # Explicit optionality mode is never full canonical delivery.
        mapping = self.mapping_contract()
        outcomes = {}
        for item in mapping["requirements"]:
            for check in item["checks"]:
                self.validate_check(check)
            requirement = item["requirement_id"]
            gate = pending_external(self.head).get(requirement)
            outcomes[requirement] = {"runtime": "executed_passed", "external": gate,
                                     "state": "pending_external" if gate else "runtime_passed_review_separate"}
        self.requirements = outcomes

    def validate_check(self, check):
        result = self.checks.get(check["id"])
        if not result or not result["passed"] or result["evidence_output"] != check["evidence_output"]:
            raise ValueError(f"Missing/failed required evidence {check}")
        path = self.artifacts / check["evidence_output"]
        if path.parent != self.artifacts or not path.is_file() or not path.stat().st_size:
            raise ValueError("Missing/empty/escaping evidence artifact")
        if check["kind"] not in {"odoo_test", "browser_test", "isolated_harness", "command"}:
            raise ValueError("Unknown requirement check kind")
        if check["id"] == "cumulative-evidence":
            evidence = json.loads(path.read_text())
            validate_evidence(evidence, self.head)
            validate_receipts(evidence, self.root, self.artifacts)
        if check["kind"] in {"odoo_test", "browser_test"}:
            identity = check["test_id"]
            if identity not in result["results"]["passed"] or identity not in result["results"]["selected"][check["phase"]]:
                raise ValueError(f"Required named test did not execute: {identity}")

    def stop(self):
        if not self.started:
            return
        errors = []
        states = ""
        try:
            self.compose_run("stop", ["stop", "--timeout", "30"])
            states = self.compose_run("stopped-state", ["ps", "--all", "--format", "json"])
        except RuntimeError as error:
            errors.append(str(error))
        # One-off and service containers remain as identity evidence; stop only
        # explicit names owned by this invocation if an exception interrupted one.
        for name in self.containers:
            try:
                info = self.inspect("stop-identity-" + name, name)
                if info["Config"]["Labels"].get("com.docker.compose.project") != self.project:
                    raise ValueError("Refusing stop of foreign container")
                if info["State"]["Running"]:
                    self.run("stop-" + name, ["docker", "stop", "--time", "30", name])
                    if self.inspect("stopped-identity-" + name, name)["State"]["Running"]:
                        raise ValueError("Test container remained running")
            except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
                errors.append(str(error))
        self.checks["recovery"] = {"passed": not errors, "evidence_output": "stopped-state.log", "volumes_retained": True, "states": states, "errors": errors}
        if self.existing_service_identity() != self.legacy_before:
            raise ValueError("Legacy service identity changed during isolated verification")
        if errors:
            raise RuntimeError("Recovery incomplete: " + "; ".join(errors))

    def execute(self):
        success = False
        try:
            self.preflight()
            self.probe()
            candidate = self.fresh("six", os.environ.get("VERIFY_TEST_DATABASE"))
            self.install_test("install-six", candidate, self.modules)
            if not self.five:
                stage = json.loads((self.root / "scripts/cycle4_verification_contract.json").read_text())["stage"]
                if stage in {"actions", "cumulative"}:
                    concurrency = self.fresh("concurrency")
                    self.odoo("concurrency-install", concurrency, ["--init=" + ",".join(self.modules), "--without-demo=True", "--stop-after-init"])
                    self.installed("concurrency-install", concurrency, self.modules)
                    self.member_concurrency(concurrency)
                optional = self.fresh("five")
                self.install_test("optional-five", optional, list(ORIGINAL_DEPENDENCIES))
                self.upgrade()
            if self.stack:
                self.stack_probe(candidate)
            if self.run("final-head", ["git", "rev-parse", "HEAD"]).strip() != self.head or self.run("final-clean", ["git", "status", "--porcelain=v1"]).strip():
                raise ValueError("Source writer/drift during verification")
            self.stop()
            if not self.five:
                self.cumulative_evidence()
            self.validate_mapping()
            success = True
        finally:
            if not success:
                try:
                    self.stop()
                except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
                    self.checks["recovery_error"] = {"passed": False, "error": str(error)}
            report = {"passed": success, "runtime_passed": success, "acceptance_passed": False,
                      "external_gates": pending_external(getattr(self, "head", None)) if not self.five else {},
                      "canonical_full": success and not self.five, "head": getattr(self, "head", None),
                      "branch": getattr(self, "branch", None), "worktree": str(self.root), "project": self.project,
                      "checks": self.checks, "requirements": getattr(self, "requirements", {}), "commands": self.commands,
                      "legacy_unchanged": hasattr(self, "legacy_before") and self.existing_service_identity() == self.legacy_before,
                      "limits": {"farm_activation": False, "customer_outcome_observed": False,
                                 "member_business_tests": not self.five and bool(self.checks.get("install-six", {}).get("results", {}).get("browser_signals"))}}
            (self.artifacts / "report.json").write_text(json.dumps(report, indent=2))
            print(f"VERIFICATION_REPORT={self.artifacts / 'report.json'}", flush=True)
        return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stack", action="store_true", help="also verify the approved lane's temporary localhost UI")
    parser.add_argument("--five-only", action="store_true", help="separate original-five proof, NOT full delivery")
    args = parser.parse_args()
    # Caller environment cannot redirect our test project/source/image/Compose.
    forbidden = ("COMPOSE_PROJECT_NAME", "COMPOSE_FILE", "CSA_TEST_SOURCE", "CSA_TEST_IMAGE", "CSA_TEST_SCRIPTS")
    if any(key in os.environ for key in forbidden):
        raise ValueError("Caller-selected Compose/source/image overrides are forbidden")
    lock_path = ROOT / "artifacts" / "cycle4-verifier.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return Verifier(args.stack, args.five_only).execute()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"Verification failed closed: {error}", file=sys.stderr)
        sys.exit(1)
