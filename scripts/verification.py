"""Run native Odoo 19 verification in a disposable Compose project."""

import argparse
from collections import Counter
from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import uuid

from check_modules import ORIGINAL_DEPENDENCIES, PORTAL_DEPENDENCIES, ROOT

BASELINE = "840c5234064c6f815f67fc0eff71fd1cce1f854f"
PORTAL = "csa_portal"
DEPENDENCIES = {**ORIGINAL_DEPENDENCIES, PORTAL: PORTAL_DEPENDENCIES}
ODOO_ADDONS = "/usr/lib/python3/dist-packages/odoo/addons"
RUNTIME_FILES = (
    "scripts/test-runtime.Dockerfile", "scripts/chrome-package.sha256",
    "scripts/compose.verify.yml", "scripts/test_discovery.py",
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
# The base image's unused default add-on path can warn before any tests run.
DEFAULT_ADDON_PATH_WARNING = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} \d+ WARNING \? odoo\.tools\.config: "
    r"option addons_path, invalid addons directory '/mnt/extra-addons', skipped[ \t]*$",
    re.MULTILINE,
)
RESOURCE_LISTS = {"containers": ("container", "ls", "-aq"),
                  "volumes": ("volume", "ls", "-q"),
                  "networks": ("network", "ls", "-q")}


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


def require_db_shm(output):
    rows = output.splitlines()
    if len(rows) != 2 or rows[0].split() != ["1B-blocks", "Avail"]:
        raise ValueError("Missing database shared-memory filesystem evidence")
    size, available = map(int, rows[1].split())
    if size != 512 * 1024**2 or not 128 * 1024**2 <= available <= size:
        raise ValueError("Insufficient or unexpected database shared-memory capacity")


def archive_source(ref, directory, *paths):
    # Only committed paths go into the build context, not the working directory.
    with tarfile.open(fileobj=io.BytesIO(git("archive", ref, *paths))) as archive:
        archive.extractall(directory, filter="data")


class Verifier:
    def __init__(self, head):
        self.head = head
        self.project = "odoo-csa-verify-" + uuid.uuid4().hex
        self.logs = ROOT / "artifacts" / "verify" / self.project
        self.logs.mkdir(parents=True, mode=0o700)
        print(f"Verifying {head}; project {self.project}; logs {self.logs}", flush=True)
        self.compose = ["docker", "compose", "--project-name", self.project,
                        "--project-directory", str(self.logs), "--env-file", "/dev/null",
                        "--file", str(self.logs / "compose.yml")]
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("COMPOSE_")}
        self.started = False
        self.cleaned = False

    def run(self, step, argv, input_text=None, timeout=1500):
        path = self.logs / f"{step}.log"
        stdin = {"stdin": subprocess.DEVNULL} if input_text is None else {"input": input_text}
        with path.open("x") as log:
            proc = subprocess.run(argv, cwd=self.logs, env=self.env, text=True,
                                  stdout=log, stderr=subprocess.STDOUT, timeout=timeout, **stdin)
        print(f"{step}: exit {proc.returncode} ({path.name})", flush=True)
        proc.check_returncode()
        return path.read_text(encoding="utf-8", errors="replace")

    def compose_run(self, step, *args, input_text=None, timeout=1500):
        return self.run(step, self.compose + list(args), input_text=input_text, timeout=timeout)

    def build(self):
        with tempfile.TemporaryDirectory(prefix="source-", dir=self.logs) as name:
            context = Path(name)
            archive_source(self.head, context, "addons", *RUNTIME_FILES)
            archive_source(BASELINE, context / "baseline", "addons")
            (self.logs / "compose.yml").write_bytes((context / "scripts/compose.verify.yml").read_bytes())
            image_id = self.logs / "image-id"
            self.run("build", ["docker", "build", "--iidfile", str(image_id),
                               "--file",
                               str(context / "scripts/test-runtime.Dockerfile"), str(context)])
            image = image_id.read_text().strip()
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
                raise ValueError("Docker build did not return an immutable image ID")
            self.env["CSA_TEST_IMAGE"] = image

    def require_empty_project(self, phase):
        problems = []
        label = f"label=com.docker.compose.project={self.project}"
        for resource, query in RESOURCE_LISTS.items():
            try:
                found = self.run(f"{phase}-{resource}", ["docker", *query, "--filter", label], timeout=60)
                if found.strip():
                    problems.append(f"{resource} still present: {found.strip()}")
            except (OSError, subprocess.SubprocessError) as error:
                problems.append(f"{resource} query failed: {error}")
        if problems:
            raise RuntimeError(f"{phase}: " + "; ".join(problems))

    def start(self):
        self.build()
        self.require_empty_project("preflight")
        self.started = True  # A failed up can still have created resources.
        self.compose_run("db-start", "up", "--detach", "--wait", "--wait-timeout", "180", "db", timeout=240)
        output = self.compose_run("db-shared-memory", "exec", "-T", "db",
                                  "df", "--block-size=1", "--output=size,avail", "/dev/shm", timeout=60)
        require_db_shm(output)

    def cleanup(self):
        if not self.started:
            return
        errors = []
        try:
            self.compose_run("teardown", "down", "--volumes", "--remove-orphans", "--timeout", "30", timeout=180)
        except (OSError, subprocess.SubprocessError) as error:
            errors.append(str(error))
        try:
            self.require_empty_project("teardown")
        except RuntimeError as error:
            errors.append(str(error))
        if errors:
            raise RuntimeError("; ".join(errors))
        self.cleaned = True
        print(f"Removed verification resources for {self.project} (containers, volumes, networks)", flush=True)

    @contextmanager
    def stack(self):
        try:
            self.start()
            yield
        except BaseException:
            # Cleanup must not mask the original failure or signal.
            try:
                self.cleanup()
            except (OSError, RuntimeError, subprocess.SubprocessError) as error:
                print(f"Cleanup also failed: {error}; logs: {self.logs}", file=sys.stderr)
            raise
        else:
            self.cleanup()

    def database(self, name):
        self.compose_run(f"db-create-{name}", "exec", "-T", "db", "createdb", "-U", "odoo",
                         "--template=template0", "--encoding=UTF8", name, timeout=60)
        return name

    def check_installed(self, step, database, modules):
        rows = self.compose_run(step, "exec", "-T", "db", "psql", "-U", "odoo", "-d", database,
                                "-v", "ON_ERROR_STOP=1", "-Atc",
                                "SELECT name FROM ir_module_module WHERE state = $$installed$$ AND left(name, 4) = $$csa_$$",
                                timeout=60)
        if set(rows.splitlines()) != set(modules):
            raise ValueError(f"{database}: expected installed {list(modules)}, found {rows.splitlines()}")

    def odoo(self, step, database, args, *, baseline=False, script=None):
        addons = "/opt/csa/baseline/addons" if baseline else "/opt/csa/addons"
        flags = [f"--addons-path={ODOO_ADDONS},{addons}", "--http-interface=127.0.0.1",
                 "--workers=0", "--max-cron-threads=0", "--limit-time-real=1200",
                 "--limit-time-cpu=1200", "-d", database]
        command = ("odoo", "shell", "--no-http") if script is not None else ()
        return self.compose_run(step, "run", "--rm", "-T", "--no-deps", "odoo", *command,
                                *flags, *args, input_text=script)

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


def on_term(signum, _frame):
    raise SystemExit(128 + signum)


def static_checks():
    for script in ("check_repo.py", "check_modules.py", "check_complexity.py"):
        subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / script)], check=True)
    subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "scripts/tests"],
                   cwd=ROOT, check=True)


def verify_failure_cleanup(head):
    verifier = Verifier(head)
    try:
        with verifier.stack():
            verifier.compose_run("controlled-failure", "run", "--rm", "-T", "--no-deps", "odoo",
                                 "python3", "-c", "raise SystemExit(37)", timeout=60)
    except subprocess.CalledProcessError as error:
        if error.returncode != 37 or "raise SystemExit(37)" not in error.cmd:
            raise
        if not verifier.cleaned:
            raise RuntimeError("Controlled failure did not complete owned teardown") from error
        print("Controlled container exit 37 propagated; project resources are absent", flush=True)
    else:
        raise RuntimeError("The controlled failure exited successfully")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr-base", help="select changed add-ons and dependents relative to this full base SHA")
    parser.add_argument("--check-failure-cleanup", action="store_true",
                        help="also exercise exit propagation and teardown in a separate disposable project")
    parser.add_argument("--static", action="store_true", help="run only offline repository and verifier checks")
    args = parser.parse_args()
    if args.static:
        if args.pr_base or args.check_failure_cleanup:
            parser.error("--static must be used alone")
        static_checks()
        return
    require_clean_source()
    static_checks()
    head = git("rev-parse", "HEAD").decode().strip()
    selected = select_modules(args.pr_base, head)
    if not selected:
        print("Documentation-only changes; no native Odoo tests selected")
        return
    if not hasattr(tarfile, "data_filter"):
        raise RuntimeError("Python with tarfile data filtering is required (use Python 3.12+)")
    signal.signal(signal.SIGTERM, on_term)
    print(f"Native test selectors: {tags(selected)}", flush=True)
    verifier = Verifier(head)
    with verifier.stack():
        verifier.verify(selected)
    if args.check_failure_cleanup:
        verify_failure_cleanup(head)
    if git("rev-parse", "HEAD").decode().strip() != head:
        raise RuntimeError("Git HEAD changed during verification")
    require_clean_source()


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        print(f"Verification command failed with exit {error.returncode}", file=sys.stderr)
        sys.exit(error.returncode if error.returncode > 0 else 128 - error.returncode)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"Verification failed: {error}", file=sys.stderr)
        sys.exit(1)
