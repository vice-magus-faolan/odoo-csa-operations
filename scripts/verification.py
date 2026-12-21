"""Run native Odoo 19 verification in a disposable Docker Compose or rootless Podman project."""

import argparse
from collections import Counter
from contextlib import contextmanager
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import uuid

from check_modules import ORIGINAL_DEPENDENCIES, PORTAL_DEPENDENCIES, ROOT
import engines

BASELINE = "840c5234064c6f815f67fc0eff71fd1cce1f854f"
PORTAL = "csa_portal"
DEPENDENCIES = {**ORIGINAL_DEPENDENCIES, PORTAL: PORTAL_DEPENDENCIES}
ODOO_ADDONS = "/usr/lib/python3/dist-packages/odoo/addons"
COMPOSE_FILE = "scripts/compose.verify.yml"
RUNTIME_FILES = (
    "scripts/test-runtime.Dockerfile", "scripts/chrome-package.sha256",
    COMPOSE_FILE, "scripts/test_discovery.py",
    "scripts/upgrade_fixture.py", "scripts/member_concurrency.py",
)
BROWSER_SIGNALS = ("CSA_READONLY_BROWSER_OK", "CSA_PEER_BROWSER_OK", "CSA_ACTION_BROWSER_OK")
CONCURRENCY_CASES = {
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
# Shared-memory sizes required in both engines (compose.verify.yml shm_size).
DB_SHM = 512 * 1024**2
ODOO_SHM = 256 * 1024**2
SHM_COMMAND = ("df", "--block-size=1", "--output=size,avail", "/dev/shm")
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
# The base image's unused default add-on path can warn before any tests run.
DEFAULT_ADDON_PATH_WARNING = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} \d+ WARNING \? odoo\.tools\.config: "
    r"option addons_path, invalid addons directory '/mnt/extra-addons', skipped[ \t]*$",
    re.MULTILINE,
)


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], timeout=60)


def affected_modules(paths):
    """Expand changed add-ons through reverse dependencies; unknown paths mean full."""
    selected = set()
    for path in paths:
        parts = path.split("/")
        if len(parts) >= 3 and parts[0] == "addons" and parts[1] in DEPENDENCIES:
            selected.add(parts[1])
        elif path in {"README.md", "CONTRIBUTING.md", "SECURITY.md"} or (
            parts[0] == "docs" and path.endswith(".md")
        ):
            continue
        else:
            return tuple(DEPENDENCIES)
    while True:
        expanded = selected | {module for module, deps in DEPENDENCIES.items()
                               if selected.intersection(deps)}
        if expanded == selected:
            return tuple(module for module in DEPENDENCIES if module in selected)
        selected = expanded


def select_modules(base, head):
    if not base:
        return tuple(DEPENDENCIES)
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        raise ValueError("PR base must be a full Git commit SHA")
    ancestor = git("merge-base", base, head).decode().strip()
    # No rename detection: both old and new paths matter for cross-addon moves.
    changed = git("diff", "--name-only", "--no-renames", "-z", ancestor, head, "--")
    return affected_modules(os.fsdecode(raw) for raw in changed.split(b"\0") if raw)


def test_results(log, discovery, modules):
    """Require native start identities and the final Odoo result, without skips."""
    selected = sum(discovery["selected"].values(), [])
    if not selected or {case.split(".")[2] for case in selected} != set(modules):
        raise ValueError("Missing native test discovery for a selected add-on")
    if not set(selected).issubset(discovery["imported"]):
        raise ValueError("Selected tests were not imported by the native loader")
    starts = re.findall(r"odoo\.addons\.(csa_\w+)\.tests\.(\w+): Starting (\w+)\.(test\w+) \.\.\.", log)
    executed = [f"odoo.addons.{module}.tests.{file}.{cls}.{method}" for module, file, cls, method in starts]
    totals = re.findall(r"(\d+) failed, (\d+) error\(s\) of (\d+) tests", log)
    if not totals or tuple(map(int, totals[-1])) != (0, 0, len(executed)):
        raise ValueError("Missing or unsuccessful final native Odoo result")
    if Counter(selected) != Counter(executed) or len(set(selected)) != len(selected):
        raise ValueError("Selected/executed test identity mismatch or retry")
    test_log = DEFAULT_ADDON_PATH_WARNING.sub("", log)
    if re.search(r"\bskipped\b|Retrying a failed test|Test suite halted", test_log, re.I):
        raise ValueError("Required test skipped, retried or suite halted")
    if PORTAL in modules and not all(mark in log for mark in BROWSER_SIGNALS):
        raise ValueError("Required member browser success signal absent")
    return executed


def marker(output, prefix):
    values = [line.removeprefix(prefix) for line in output.splitlines() if line.startswith(prefix)]
    if len(values) != 1:
        raise ValueError(f"Missing or repeated result: {prefix}")
    return json.loads(values[0])


def require_shm(output, size, service):
    """Require the exact shared-memory size with at least a quarter available."""
    rows = output.splitlines()
    headers = [index for index, row in enumerate(rows) if row.split() == ["1B-blocks", "Avail"]]
    # Compose may log volume/container creation first; nothing may follow the df row.
    if headers != [len(rows) - 2]:
        raise ValueError(f"Missing {service} shared-memory filesystem evidence")
    total, available = map(int, rows[-1].split())
    if total != size or not size // 4 <= available <= size:
        raise ValueError(f"Insufficient or unexpected {service} shared-memory capacity")


def archive_source(ref, directory, *paths):
    """Materialize only committed regular files from Git; links and unsafe names are refused.

    Explicit member checks replace tarfile's data filter, which Python 3.11 lacks.
    """
    root = Path(directory)
    with tarfile.open(fileobj=io.BytesIO(git("archive", ref, *paths))) as archive:
        for member in archive:
            write_member(archive, member, root)
    # Image COPY keeps these modes; the non-root Odoo user must traverse every
    # directory whatever the caller's umask, setgid bit or default ACL.
    for path in root.rglob("*"):
        if path.is_dir():
            path.chmod(0o755)


def write_member(archive, member, root):
    parts = PurePosixPath(member.name).parts
    if not parts or member.name.startswith("/") or ".." in parts:
        raise ValueError(f"Unsafe archive path: {member.name!r}")
    target = root.joinpath(*parts)
    if member.isdir():
        target.mkdir(mode=0o755, parents=True, exist_ok=True)
    elif member.isfile():
        target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        with archive.extractfile(member) as source, target.open("xb") as sink:
            shutil.copyfileobj(source, sink)
        target.chmod(0o755 if member.mode & 0o111 else 0o644)
    else:
        raise ValueError(f"Refusing non-regular archive member: {member.name!r}")


@contextmanager
def stops_deferred():
    """Record stop signals during teardown so it finishes; the caller honours the first."""
    received = []
    previous = {number: signal.signal(number, lambda signum, _frame: received.append(signum))
                for number in STOP_SIGNALS}
    try:
        yield received
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


class Verifier:
    # Teardown commands run in their own session so a signal sent to the
    # verifier's process group (terminal, timeout(1)) cannot cut them short.
    tearing_down = False

    def __init__(self, head, runtime):
        self.head = head
        self.runtime = runtime
        self.project = "odoo-csa-verify-" + uuid.uuid4().hex
        self.logs = ROOT / "artifacts" / "verify" / self.project
        self.logs.mkdir(parents=True, mode=0o700)
        print(f"Verifying {head} with {runtime.name}; project {self.project}; logs {self.logs}", flush=True)
        self.engine = engines.engine_for(runtime, self.project, self.logs)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("COMPOSE_")}
        self.started = False
        self.cleaned = False
        self.record_runtime()

    def record_runtime(self):
        record = {"runtime": self.runtime.name, "head": self.head, "project": self.project,
                  "owner_label": self.engine.owned, "enforced_caps": sorted(self.runtime.controllers),
                  "uncapped": self.runtime.uncapped, "allow_uncapped": self.runtime.allow_uncapped,
                  "init_path": self.runtime.init_path}
        (self.logs / "runtime.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")

    def run(self, step, argv, input_text=None, timeout=1500):
        path = self.logs / f"{step}.log"
        stdin = {"stdin": subprocess.DEVNULL} if input_text is None else {"input": input_text}
        with path.open("x") as log:
            proc = subprocess.run(argv, cwd=self.logs, env=self.env, text=True, stdout=log,
                                  stderr=subprocess.STDOUT, timeout=timeout,
                                  start_new_session=self.tearing_down, **stdin)
        print(f"{step}: exit {proc.returncode} ({path.name})", flush=True)
        proc.check_returncode()
        return path.read_text(encoding="utf-8", errors="replace")

    def db_exec(self, step, *argv, timeout=60):
        return self.run(step, self.engine.db_exec(argv), timeout=timeout)

    def odoo_run(self, step, argv, input_text=None, timeout=1500):
        return self.run(step, self.engine.odoo_run(argv, interactive=input_text is not None),
                        input_text=input_text, timeout=timeout)

    def build(self):
        with tempfile.TemporaryDirectory(prefix="source-", dir=self.logs) as name:
            context = Path(name)
            archive_source(self.head, context, "addons", *RUNTIME_FILES)
            archive_source(BASELINE, context / "baseline", "addons")
            (self.logs / "compose.yml").write_bytes((context / COMPOSE_FILE).read_bytes())
            image_id = self.logs / "image-id"
            self.run("build", self.engine.build(image_id, context / "scripts/test-runtime.Dockerfile", context))
            image = image_id.read_text().strip()
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
                raise ValueError("Image build did not return an immutable image ID")
            self.env["CSA_TEST_IMAGE"] = self.engine.image = image

    def require_empty_project(self, phase):
        problems = []
        for resource in engines.RESOURCE_LISTS:
            try:
                found = self.run(f"{phase}-{resource}", self.engine.list_owned(resource), timeout=60)
                if found.strip():
                    problems.append(f"{resource} still present: {found.strip()}")
            except (OSError, subprocess.SubprocessError) as error:
                problems.append(f"{resource} query failed: {error}")
        if problems:
            raise RuntimeError(f"{phase}: " + "; ".join(problems))

    def start(self):
        self.build()
        self.require_empty_project("preflight")
        self.started = True  # A failed start can still have created resources.
        for step, argv in self.engine.prepare():
            self.run(step, argv, timeout=60)
        self.engine.start_db(self)
        require_shm(self.db_exec("db-shared-memory", *SHM_COMMAND), DB_SHM, "database")
        require_shm(self.odoo_run("odoo-shared-memory", SHM_COMMAND, timeout=120), ODOO_SHM, "Odoo")

    def cleanup(self):
        if not self.started:
            return
        errors = []
        self.tearing_down = True
        try:
            self.engine.teardown(self)
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            errors.append(str(error))
        try:
            self.require_empty_project("teardown")
        except RuntimeError as error:
            errors.append(str(error))
        finally:
            self.tearing_down = False
        if errors:
            raise RuntimeError("; ".join(errors))
        self.cleaned = True
        print(f"Removed verification resources for {self.project} (containers, volumes, networks)", flush=True)

    @contextmanager
    def stack(self):
        try:
            self.start()
            yield
        except BaseException as failure:
            self.finish(failure)
            raise
        else:
            self.finish(None)

    def finish(self, failure):
        """Tear down completely; a stop received meanwhile then ends the invocation.

        Cleanup never masks an earlier failure or stop. A stop that arrives during
        teardown overrides success and ordinary failures, so nothing reports
        success or starts another project after the operator asked to stop.
        """
        with stops_deferred() as stops:
            error = self.cleanup_error()
        if error is not None and (failure is not None or stops):
            print(f"Cleanup also failed: {error}; logs: {self.logs}", file=sys.stderr)
        if stops and not isinstance(failure, (SystemExit, KeyboardInterrupt)):
            self.honour_stop(stops[0], failure, error)
        if error is not None and failure is None:
            raise error

    def cleanup_error(self):
        try:
            self.cleanup()
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            return error
        return None

    def honour_stop(self, signum, failure, error):
        if failure is not None:
            print(f"Earlier failure: {failure!r}; logs: {self.logs}", file=sys.stderr)
        print(f"Stop signal {signum} received during teardown; exiting after cleanup", file=sys.stderr, flush=True)
        raise SystemExit(128 + signum) from (error or failure)

    def database(self, name):
        self.db_exec(f"db-create-{name}", "createdb", "-U", "odoo", "--template=template0", "--encoding=UTF8", name)
        return name

    def check_installed(self, step, database, modules):
        rows = self.db_exec(step, "psql", "-U", "odoo", "-d", database, "-v", "ON_ERROR_STOP=1", "-Atc",
                            "SELECT name FROM ir_module_module WHERE state = $$installed$$ AND left(name, 4) = $$csa_$$")
        if set(rows.splitlines()) != set(modules):
            raise ValueError(f"{database}: expected installed {list(modules)}, found {rows.splitlines()}")

    def odoo(self, step, database, args, *, baseline=False, script=None):
        addons = "/opt/csa/baseline/addons" if baseline else "/opt/csa/addons"
        flags = [f"--addons-path={ODOO_ADDONS},{addons}", "--http-interface=127.0.0.1",
                 "--workers=0", "--max-cron-threads=0", "--limit-time-real=1200",
                 "--limit-time-cpu=1200", "-d", database]
        command = ["odoo", "shell", "--no-http"] if script is not None else []
        return self.odoo_run(step, [*command, *flags, *args], input_text=script)

    def shell(self, step, database, fixture, *, baseline=False, **variables):
        # Stdin avoids argv/environment limits for the populated upgrade snapshot.
        path = f"/opt/csa/scripts/{fixture}"
        script = f"import os; os.environ.update({variables!r}); exec(open({path!r}).read())\n"
        return self.odoo(step, database, (), baseline=baseline, script=script)

    def discover(self, step, database, selected, *, baseline=False):
        output = self.shell(step, database, "test_discovery.py", baseline=baseline,
                            CSA_DISCOVERY_MODULES=",".join(selected), CSA_DISCOVERY_TAGS=tags(selected))
        return marker(output, "CSA_DISCOVERY_JSON=")

    def tests(self, step, database, installed, selected, setup):
        output = self.odoo(step, database, [*setup, "--without-demo=True", "--stop-after-init",
                                           "--test-enable", f"--test-tags={tags(selected)}",
                                           "--log-handler=odoo.tests.stats:DEBUG"])
        self.check_installed(f"{step}-modules", database, installed)
        discovery = self.discover(f"{step}-discovery", database, selected)
        results = test_results(output, discovery, selected)
        names = ", ".join(selected)
        print(f"{step}: {len(results)} native tests passed in {names}", flush=True)
        if PORTAL in selected:
            print(f"{step}: all three member browser success signals observed", flush=True)
        return set(results)

    def upgrade(self, selected, fresh_tests):
        database = self.database("csa_upgrade")
        originals = tuple(ORIGINAL_DEPENDENCIES)
        original_names = ",".join(originals)
        self.odoo("baseline-install", database, [f"--init={original_names}", "--without-demo=True",
                                                "--stop-after-init"], baseline=True)
        self.check_installed("baseline-modules", database, originals)
        baseline_selection = tuple(module for module in selected if module in ORIGINAL_DEPENDENCIES)
        if baseline_selection:
            discovery = self.discover("baseline-discovery", database, baseline_selection, baseline=True)
            baseline_tests = set(sum(discovery["selected"].values(), []))
            if not baseline_tests or not baseline_tests.issubset(fresh_tests):
                raise ValueError("Candidate omitted native baseline tests for selected add-ons")
        fixture = self.shell("baseline-fixture", database, "upgrade_fixture.py", baseline=True,
                             CSA_FIXTURE_PHASE="create")
        before = marker(fixture, "CSA_FIXTURE_JSON=")
        self.tests("upgrade-tests", database, DEPENDENCIES, selected,
                   [f"--update={original_names}", f"--init={PORTAL}"])
        fixture = self.shell("upgrade-compare", database, "upgrade_fixture.py", CSA_FIXTURE_PHASE="compare",
                             CSA_BASELINE_SNAPSHOT=json.dumps(before))
        after = marker(fixture, "CSA_FIXTURE_JSON=")
        if after["preserved"] is not True or after["records"] <= 0:
            raise ValueError("Populated upgrade did not preserve fixture records")
        print(f"upgrade: preserved {after['records']} records across {after['models']} models", flush=True)

    def concurrency(self):
        database = self.database("csa_concurrency")
        modules = ",".join(DEPENDENCIES)
        self.odoo("concurrency-install", database,
                  [f"--init={modules}", "--without-demo=True", "--stop-after-init"])
        self.check_installed("concurrency-modules", database, DEPENDENCIES)
        result = marker(self.shell("concurrency", database, "member_concurrency.py"), "CSA_CONCURRENCY_JSON=")
        cases = result["cases"]
        if (not all(result[key] is True for key in ("passed", "independent_cursors", "native_locks_not_mocked", "framework_retrying"))
                or Counter(case["case"] for case in cases if case["passed"] is True) != Counter(CONCURRENCY_CASES)
                or len(cases) != len(CONCURRENCY_CASES)):
            raise ValueError("Independent transaction coverage incomplete or failed")
        print(f"concurrency: {len(cases)} independent transaction cases passed", flush=True)

    def verify(self, selected):
        modules = ",".join(DEPENDENCIES)
        originals = ",".join(ORIGINAL_DEPENDENCIES)
        fresh = self.tests("fresh", self.database("csa_fresh"), DEPENDENCIES, selected,
                           [f"--init={modules}"])
        optional = tuple(module for module in selected if module in ORIGINAL_DEPENDENCIES)
        if optional:
            self.tests("optional-five", self.database("csa_optional"), ORIGINAL_DEPENDENCIES, optional,
                       [f"--init={originals}"])
        self.upgrade(selected, fresh)
        self.concurrency()


def tags(modules):
    return ",".join(f"/{module}" for module in modules)


def require_clean_source():
    if git("status", "--porcelain=v1", "--untracked-files=all").strip():
        raise ValueError("Verification requires a clean checkout of committed source")


def on_stop(signum, _frame):
    raise SystemExit(128 + signum)


def static_checks():
    for script in ("check_repo.py", "check_modules.py", "check_complexity.py"):
        subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / script)], check=True)
    subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "scripts/tests"],
                   cwd=ROOT, check=True)


def verify_failure_cleanup(head, runtime):
    verifier = Verifier(head, runtime)
    try:
        with verifier.stack():
            verifier.odoo_run("controlled-failure", ["python3", "-c", "raise SystemExit(37)"], timeout=60)
    except subprocess.CalledProcessError as error:
        if error.returncode != 37 or "raise SystemExit(37)" not in error.cmd:
            raise
        if not verifier.cleaned:
            raise RuntimeError("Controlled failure did not complete owned teardown") from error
        print("Controlled container exit 37 propagated; project resources are absent", flush=True)
    else:
        raise RuntimeError("The controlled failure exited successfully")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, epilog="VERIFY_RUNTIME selects docker (default, CI) "
                                     "or podman (native rootless Podman 4.3+ CLI).")
    parser.add_argument("--pr-base", help="select changed add-ons and dependents relative to this full base SHA")
    parser.add_argument("--check-failure-cleanup", action="store_true",
                        help="also exercise exit propagation and teardown in a separate disposable project")
    parser.add_argument("--static", action="store_true", help="run only offline repository and verifier checks")
    parser.add_argument("--allow-uncapped-podman", action="store_true",
                        help="Podman only: run without the CPU/memory caps the host cannot enforce")
    parser.add_argument("--podman-init-path", metavar="PATH",
                        help="Podman only: absolute path of the init binary for Odoo containers")
    args = parser.parse_args()
    try:
        runtime = engines.select_runtime(os.environ, args.allow_uncapped_podman, args.podman_init_path)
    except ValueError as error:
        parser.error(str(error))
    if args.static and (args.pr_base or args.check_failure_cleanup or args.allow_uncapped_podman
                        or args.podman_init_path):
        parser.error("--static must be used alone")
    return args, runtime


def main():
    args, runtime = parse_args()
    if args.static:
        static_checks()
        return
    require_clean_source()
    static_checks()
    head = git("rev-parse", "HEAD").decode().strip()
    selected = select_modules(args.pr_base, head)
    if not selected:
        print("Documentation-only changes; no native Odoo tests selected")
        return
    for number in (signal.SIGTERM, signal.SIGHUP):  # SIGINT already raises KeyboardInterrupt.
        signal.signal(number, on_stop)
    runtime = engines.check_host(runtime, git("show", f"{head}:{COMPOSE_FILE}").decode())
    print(f"Native test selectors: {tags(selected)}", flush=True)
    with engines.serialized(runtime):
        verifier = Verifier(head, runtime)
        with verifier.stack():
            verifier.verify(selected)
        if args.check_failure_cleanup:
            verify_failure_cleanup(head, runtime)
    if git("rev-parse", "HEAD").decode().strip() != head:
        raise RuntimeError("Git HEAD changed during verification")
    require_clean_source()
    caps = "enforced" if not runtime.uncapped else "NOT enforced for " + "/".join(runtime.uncapped)
    print(f"Verification passed for {head} with {runtime.name}; CPU/memory caps {caps}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        print(f"Verification command failed with exit {error.returncode}", file=sys.stderr)
        sys.exit(error.returncode if error.returncode > 0 else 128 - error.returncode)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"Verification failed: {error}", file=sys.stderr)
        sys.exit(1)
