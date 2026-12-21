"""Container engines for the verifier: Docker Compose (default, CI) or native rootless Podman.

Both engines run the same verifier phases and assertions; only the container
primitives differ. The Podman engine reproduces scripts/compose.verify.yml with
the native CLI and never uses a Docker-compatible API.
"""

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys
import time

RUNTIMES = ("docker", "podman")
CAP_CONTROLLERS = ("cpu", "memory")
PODMAN_MINIMUM = (4, 3)
DB_READY_SECONDS = 180
RESOURCE_LISTS = {"containers": ("container", "ls", "-aq"),
                  "volumes": ("volume", "ls", "-q"),
                  "networks": ("network", "ls", "-q")}
# Values Podman reads from compose.verify.yml so the pins and limits have one source.
SERVICE_VALUES = {
    "db": {"image": r"[a-z0-9.-]+\.[a-z]+(/[a-z0-9._-]+)+@sha256:[0-9a-f]{64}",
           "mem_limit": r"\d+[mg]", "cpus": r"\d+(\.\d+)?", "shm_size": r"\d+[mg]"},
    "odoo": {"mem_limit": r"\d+[mg]", "cpus": r"\d+(\.\d+)?", "shm_size": r"\d+[mg]"},
}


@dataclass(frozen=True)
class Runtime:
    name: str
    allow_uncapped: bool = False
    init_path: str = None
    controllers: frozenset = frozenset(CAP_CONTROLLERS)
    services: dict = field(default_factory=dict)

    @property
    def uncapped(self):
        return sorted(set(CAP_CONTROLLERS) - self.controllers)


def select_runtime(environ, allow_uncapped=False, init_path=None):
    """Validate the explicit engine selection before any engine command runs."""
    name = environ.get("VERIFY_RUNTIME") or "docker"
    if name not in RUNTIMES:
        raise ValueError(f"VERIFY_RUNTIME must be docker or podman, not {name!r}")
    if name != "podman" and (allow_uncapped or init_path):
        raise ValueError("--allow-uncapped-podman and --podman-init-path require VERIFY_RUNTIME=podman")
    if init_path is not None and not executable_file(init_path):
        raise ValueError(f"--podman-init-path must be an absolute executable file: {init_path!r}")
    return Runtime(name, allow_uncapped=allow_uncapped, init_path=init_path)


def executable_file(path):
    return os.path.isabs(path) and os.path.isfile(path) and os.access(path, os.X_OK)


def compose_lines(text):
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            key, _, value = stripped.partition(":")
            yield len(line) - len(line.lstrip(" ")), key.strip(), value.strip()


def add_setting(service, key, value):
    """Store a service scalar; return the mapping that following entries extend."""
    if key == "environment":
        return service["environment"]
    if key in service:
        raise ValueError(f"Duplicate Compose setting: {key}")
    service[key] = value
    return None


def compose_settings(text):
    """Read the db/odoo scalar settings and environment from the committed Compose file."""
    services, section, service, mapping = {}, None, None, None
    for indent, key, value in compose_lines(text):
        if indent == 0:
            section, service, mapping = key, None, None
        elif indent == 2:
            service = services.setdefault(key, {"environment": {}}) if section == "services" else None
            mapping = None
        elif indent == 4 and service is not None:
            mapping = add_setting(service, key, value)
        elif indent == 6 and mapping is not None:
            mapping[key] = value.strip('"')
    return required_settings(services)


def required_settings(services):
    for name, patterns in SERVICE_VALUES.items():
        for key, pattern in patterns.items():
            if not re.fullmatch(pattern, services.get(name, {}).get(key, "")):
                raise ValueError(f"compose.verify.yml: {name}.{key} must match {pattern}")
    return {name: services[name] for name in SERVICE_VALUES}


def capture(argv):
    try:
        proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"{argv[0]} preflight failed: {error}") from error
    if proc.returncode:
        raise RuntimeError(f"{' '.join(argv[:3])} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def check_docker(runtime):
    components = capture(["docker", "version", "--format", "{{range .Server.Components}}{{.Name}};{{end}}"])
    # Podman's Docker-compatible API has reported success for failed `run --rm`.
    if "podman" in components.lower():
        raise RuntimeError("docker is served by Podman; use VERIFY_RUNTIME=podman instead")
    capture(["docker", "compose", "version"])
    return runtime


def podman_version(text):
    match = re.fullmatch(r"(\d+)\.(\d+)(\.\d+.*)?", text)
    if not match or tuple(map(int, match.groups()[:2])) < PODMAN_MINIMUM:
        raise RuntimeError(f"Podman {text} is unsupported; 4.3 or newer is required")


def check_podman(runtime):
    podman_version(capture(["podman", "version", "--format", "{{.Client.Version}}"]))
    host = json.loads(capture(["podman", "info", "--format", "{{json .Host}}"]))
    if host.get("serviceIsRemote") is not False or host.get("security", {}).get("rootless") is not True:
        raise RuntimeError("Podman must be the local rootless CLI, not a remote or rootful service")
    if host.get("networkBackend") != "netavark":
        raise RuntimeError("Podman must use the netavark network backend")
    runtime = replace(runtime, controllers=enforceable_controllers(host))
    if runtime.uncapped and not runtime.allow_uncapped:
        raise RuntimeError(
            f"Podman cannot enforce the Compose {'/'.join(runtime.uncapped)} caps here (cgroups "
            f"{host.get('cgroupVersion')}, controllers {host.get('cgroupControllers')}). Use a host with "
            "delegated cgroup v2 cpu and memory controllers, or pass --allow-uncapped-podman to opt in.")
    if runtime.uncapped:
        warn_uncapped(runtime)
    return runtime


def enforceable_controllers(host):
    # Rootless cgroup v1 accepts --memory/--cpus but silently ignores them.
    if host.get("cgroupVersion") != "v2":
        return frozenset()
    return frozenset(host.get("cgroupControllers") or ()).intersection(CAP_CONTROLLERS)


def warn_uncapped(runtime):
    rule = "!" * 78
    print(f"{rule}\nWARNING: UNCAPPED PODMAN VERIFICATION (--allow-uncapped-podman)\n"
          f"No {' or '.join(runtime.uncapped)} limit is enforced for PostgreSQL or Odoo on this host.\n"
          "Shared-memory sizes, private networking, timeouts and teardown still apply;\n"
          f"only one CSA Podman verification may run at a time for this user.\n{rule}",
          file=sys.stderr, flush=True)


def check_host(runtime, compose_text):
    """Refuse an unusable engine before the verifier creates any resource."""
    runtime = replace(runtime, services=compose_settings(compose_text))
    return check_podman(runtime) if runtime.name == "podman" else check_docker(runtime)


def lock_path():
    # The account's home, not $HOME, so every worktree and shell shares one lock.
    try:
        home = pwd.getpwuid(os.getuid()).pw_dir
    except KeyError:
        raise RuntimeError(f"No account entry for uid {os.getuid()}; cannot place the verification lock") from None
    return Path(home) / ".cache" / "odoo-csa-operations" / "verify-podman.lock"


@contextmanager
def serialized(runtime):
    """Hold one user-scoped lock for every Podman verification through teardown."""
    if runtime.name != "podman":
        yield None
        return
    path = lock_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            holder = os.pread(descriptor, 64, 0).decode(errors="replace").strip() or "unknown"
            raise RuntimeError(f"Another CSA Podman verification is running for this user "
                               f"(pid {holder}, lock {path}); runs are serialized") from None
        os.ftruncate(descriptor, 0)
        os.write(descriptor, f"{os.getpid()}\n".encode())
        require_no_survivors()
        yield path
    finally:
        os.close(descriptor)


def require_no_survivors():
    """Admit a Podman run only when no earlier CSA verification resource remains.

    The lock serializes verifiers, not what a failed teardown leaves running.
    This only reads label-filtered inventories; recovery stays project-scoped
    and manual.
    """
    label = PodmanEngine.label
    found = []
    for resource, listing in RESOURCE_LISTS.items():
        try:
            names = capture(["podman", *listing, "--filter", f"label={label}"]).split()
        except RuntimeError as error:
            raise RuntimeError(f"Cannot establish safe Podman admission: listing labelled {resource} "
                               f"failed ({error}); refusing to start") from None
        found += [f"{resource[:-1]} {name}" for name in names]
    if found:
        raise RuntimeError(
            f"Earlier CSA verification resources still exist for this user ({', '.join(found)}); a previous "
            f"teardown did not finish. Find the project with `podman inspect` (label {label}), review its "
            f"logs, remove only that project's resources (label {label}=<project>), then retry.")


class Engine:
    cli = label = None

    def __init__(self, runtime, project, logs):
        self.runtime, self.project, self.logs = runtime, project, logs
        self.owned = f"{self.label}={project}"
        self.image = None

    def list_owned(self, resource):
        return [self.cli, *RESOURCE_LISTS[resource], "--filter", f"label={self.owned}"]

    def build(self, iidfile, dockerfile, context):
        return [self.cli, "build", "--iidfile", str(iidfile), "--file", str(dockerfile), str(context)]

    def prepare(self):
        return ()


class ComposeEngine(Engine):
    cli, label = "docker", "com.docker.compose.project"

    def __init__(self, runtime, project, logs):
        super().__init__(runtime, project, logs)
        self.compose = ["docker", "compose", "--project-name", project, "--project-directory", str(logs),
                        "--env-file", "/dev/null", "--file", str(logs / "compose.yml")]

    def start_db(self, verifier):
        verifier.run("db-start", self.compose + ["up", "--detach", "--wait", "--wait-timeout", "180", "db"],
                     timeout=240)

    def db_exec(self, argv):
        return self.compose + ["exec", "-T", "db", *argv]

    def odoo_run(self, argv, interactive=False):
        return self.compose + ["run", "--rm", "-T", "--no-deps", "odoo", *argv]

    def teardown(self, verifier):
        verifier.run("teardown", self.compose + ["down", "--volumes", "--remove-orphans", "--timeout", "30"],
                     timeout=180)


class PodmanEngine(Engine):
    """Native equivalent of compose.verify.yml: one internal network, labelled
    named volumes, no published ports and the exact built image ID."""
    cli, label = "podman", "csa.verify.project"
    VOLUMES = ("postgres-data", "odoo-data")

    def __init__(self, runtime, project, logs):
        super().__init__(runtime, project, logs)
        self.network, self.db = f"{project}_default", f"{project}-db"

    def volume(self, name):
        return f"{self.project}_{name}"

    def build(self, iidfile, dockerfile, context):
        # Docker image format keeps base-image settings so RUN steps match Docker.
        argv = super().build(iidfile, dockerfile, context)
        return argv[:2] + ["--format", "docker"] + argv[2:]

    def prepare(self):
        yield "network-create", ["podman", "network", "create", "--internal", "--label", self.owned, self.network]
        for name in self.VOLUMES:
            yield f"volume-create-{name}", ["podman", "volume", "create", "--label", self.owned, self.volume(name)]

    def service(self, name):
        settings = self.runtime.services[name]
        # Image VOLUME declarations are covered by explicit mounts; ignoring them
        # guarantees no unlabelled anonymous volume can be left behind.
        flags = ["--label", self.owned, "--network", self.network, "--image-volume", "ignore",
                 "--shm-size", settings["shm_size"]]
        if "memory" in self.runtime.controllers:
            flags += ["--memory", settings["mem_limit"]]
        if "cpu" in self.runtime.controllers:
            flags += ["--cpus", settings["cpus"]]
        for key, value in settings["environment"].items():
            flags += ["--env", f"{key}={value}"]
        return flags

    def start_db(self, verifier):
        verifier.run("db-start", ["podman", "run", "--detach", "--name", self.db, *self.service("db"),
                                  "--network-alias", "db", "--volume",
                                  f"{self.volume('postgres-data')}:/var/lib/postgresql/data",
                                  self.runtime.services["db"]["image"]], timeout=300)
        self.wait_for_db(verifier.logs / "db-readiness.log", verifier.env)

    def wait_for_db(self, path, env, seconds=DB_READY_SECONDS):
        # Explicit bounded readiness instead of health timers: the image's init
        # server listens only on its socket, so a TCP query proves the final server.
        password = self.runtime.services["db"]["environment"]["POSTGRES_PASSWORD"]
        query = ["podman", "exec", "--env", f"PGPASSWORD={password}", "--env", "PGCONNECT_TIMEOUT=5", self.db,
                 "psql", "-h", "127.0.0.1", "-U", "odoo", "-d", "postgres", "-Atqc", "SELECT 1"]
        running = ["podman", "container", "inspect", "--format", "{{.State.Running}}", self.db]
        started = time.monotonic()
        with path.open("x") as log:
            while probe(query, log, env) != "1":
                if time.monotonic() - started >= seconds or probe(running, log, env) != "true":
                    raise RuntimeError(f"PostgreSQL did not accept TCP queries within {seconds}s ({path.name})")
                time.sleep(2)
        print(f"db-readiness: TCP query accepted after {time.monotonic() - started:.0f}s", flush=True)

    def db_exec(self, argv):
        return ["podman", "exec", self.db, *argv]

    def odoo_run(self, argv, interactive=False):
        init = ["--init"] + (["--init-path", self.runtime.init_path] if self.runtime.init_path else [])
        stdin = ["--interactive"] if interactive else []
        return ["podman", "run", "--rm", *stdin, *init, "--pull", "never", *self.service("odoo"),
                "--tmpfs", "/mnt/extra-addons", "--volume", f"{self.volume('odoo-data')}:/var/lib/odoo:U",
                self.image, *argv]

    def teardown(self, verifier):
        errors = []
        removals = {"containers": ("container", "rm", "--force", "--time", "30", "--volumes"),
                    "volumes": ("volume", "rm"), "networks": ("network", "rm")}
        for resource, remove in removals.items():
            try:
                found = verifier.run(f"teardown-list-{resource}", self.list_owned(resource), timeout=60).split()
                if found:
                    verifier.run(f"remove-{resource}", ["podman", *remove, *found], timeout=180)
            except (OSError, subprocess.SubprocessError) as error:
                errors.append(f"{resource}: {error}")
        if errors:
            raise RuntimeError("Podman teardown failed: " + "; ".join(errors))


def probe(argv, log, env):
    try:
        proc = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        log.write(f"{argv[1]}: timed out\n")
        return ""
    log.write(f"{argv[1]}: exit {proc.returncode} {proc.stdout.strip()} {proc.stderr.strip()}\n")
    log.flush()
    return proc.stdout.strip() if proc.returncode == 0 else ""


def engine_for(runtime, project, logs):
    return (PodmanEngine if runtime.name == "podman" else ComposeEngine)(runtime, project, logs)
