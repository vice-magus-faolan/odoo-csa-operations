# Verify a development checkout

`./scripts/verify.sh` runs the same disposable Odoo 19 Community checks as the
repository's GitHub Actions workflow. No running Odoo server, farm data, local
port mapping, or project-specific group is required.

## Requirements

- A clean commit in a full Git checkout. The populated upgrade fixture reads a
  historical release from Git, so a source archive or shallow clone is not enough.
- Linux x86-64, Bash, Python 3.11 or newer, and Docker with the Compose v2 plugin
  (`docker compose up --wait` support). Use a development daemon you control,
  not one hosting production workloads. Native rootless Podman is supported as
  an explicit alternative; see [below](#native-rootless-podman).
- Capacity for approximately 3 GiB of container memory plus the Docker host and
  build overhead. Image builds and dependency downloads need Internet access.
  Odoo and PostgreSQL run on a private Compose network, with no published ports.

```bash
./scripts/verify.sh
```

The command checks the repository and verifier, runs the native test suite in a
fresh six-add-on database and in a separate database without `csa_portal`, and
requires the member browser tests to log their success markers. It upgrades a
populated database from the pinned pre-portal source and compares the stored
records, then runs the independent-transaction and rollback tests. The same
Odoo test functions continue to enforce access and business invariants.

Use `./scripts/verify.sh --static` for the offline Python checks and verifier
unit tests; it makes no Docker calls and can run before you commit. CI also
runs `pre-commit run --all-files` using the pinned OCA module and translation
checks. On a narrow PR, `./scripts/verify.sh --pr-base FULL_BASE_SHA` selects
changed add-ons and their dependents. Changes to shared infrastructure or
unknown paths select all add-ons. On a PR that only changes recognized
Markdown documentation, the verifier runs the static checks
without starting Odoo; a non-Markdown path under `docs/` is not exempt. When
native tests are selected, CI also uses `--check-failure-cleanup` to exercise an
intentional container failure in a separate disposable project and verify that
it is recognized and the project resources are gone.

## Native rootless Podman

Docker Compose stays the default and the CI runtime. On a host with the native
Podman 4.3+ CLI running rootless with the Netavark network backend, select it
for the whole run:

```bash
VERIFY_RUNTIME=podman ./scripts/verify.sh --check-failure-cleanup
```

The same phases and assertions run; only the container primitives differ.
`scripts/engines.py` reads the PostgreSQL pin, CPU and memory limits, shared
memory sizes and environment from `scripts/compose.verify.yml`. It builds with
`podman build --format docker` and runs every Odoo container from the exact
built image ID with `--pull never`, an init process, no published ports and one
internal network. Volumes and the network carry the label
`csa.verify.project=<project>`, and image `VOLUME` declarations are ignored, so
nothing unlabelled is left behind. Instead of health timers the verifier waits
at most 180 seconds for PostgreSQL to answer a TCP query. It never uses a
Docker-compatible API. Docker served by Podman is refused under the default
runtime.

The verifier refuses, before creating any resource, an unknown
`VERIFY_RUNTIME`, a remote, rootful or non-Netavark Podman, an older version,
and Podman-only options with Docker. It never falls back to the other runtime.

- `--podman-init-path PATH` uses that absolute init binary, such as a
  project-private `catatonit`, when Podman's default is not installed.
- Podman must be able to enforce the Compose CPU and memory caps, which requires
  delegated cgroup v2 `cpu` and `memory` controllers. Rootless cgroup v1
  accepts `--memory` and `--cpus` but ignores them, so the verifier refuses to
  run by default. `--allow-uncapped-podman` is an explicit opt-in that prints a
  prominent warning, keeps every cap the host can enforce and records the result
  in `runtime.json` in the run's log directory. Shared-memory checks, isolation,
  timeouts and teardown are unchanged.
- Only one Podman verification runs at a time for each account. A nonblocking
  lock at `~/.cache/odoo-csa-operations/verify-podman.lock` (from the account's
  home, independent of `$HOME` and the worktree) is held through the teardown of
  both projects, and a concurrent invocation is refused.
- While holding that lock, the verifier lists containers, volumes and networks
  labelled `csa.verify.project` for the account and refuses to start if any
  remain from an earlier run, from any worktree, or if the listing fails. It
  removes nothing at that point: recover the named project first, as described
  under Logs and cleanup, then retry.

Podman's storage and temporary directories follow your `containers.conf`,
`storage.conf` and `TMPDIR`. Point `TMPDIR` at a directory without a restrictive
default ACL: rootless builds create each `RUN` step's `/etc/resolv.conf` there,
and if it is unreadable to other users, apt's unprivileged download sandbox
cannot resolve package mirrors.

## Logs and cleanup

Each run prints its ID and keeps logs in `artifacts/verify/<project>/` outside
Git. Diagnostic logs may contain generated fixture URLs; review those logs
before sharing. The verifier removes only the containers, networks and named
volumes belonging to its generated project on success or failure, and checks
for leftovers, including stopped containers. A stop signal (`SIGINT`, `SIGTERM`
or `SIGHUP`) still tears down the project, and a repeated signal cannot
interrupt teardown, whose commands run in their own session. A stop received
during teardown is kept: once teardown finishes, the verifier exits with
128 plus the first signal's number instead of reporting success or starting the
failure-cleanup project, and prints any earlier failure and cleanup error. Build
images and caches are managed by the container engine.
If cleanup fails or the engine is interrupted, check the printed project name and
logs before any manual action. Never run global pruning or use the legacy Compose stack
for verifier recovery.

## What a green check means

Both required CI jobs, `lint` and `odoo`, check the exact PR head, not a
synthetic merge result. A green PR alone does not prove integration with newer
base changes. GitHub requires both checks to pass, the PR branch to be up to
date with its base, and a PR approval before merge. If the base moves, update
your branch and wait for the checks on the new head.

A push after merge runs the full verifier on the actual integrated commit:
`main` before the rename, `19.0` after it. Ordinary topic branch pushes do not
trigger a separate CI run.

For each native suite run, the verifier requires nonempty selection of imported
Odoo tests, matching selected and executed identities without duplicates, and a
matching final native total with no failures, errors, skips or retries. Portal
runs also require the browser success markers. These checks show that the
selected tests ran; they do not map tests to every business requirement. Passing
checks do not replace review or authorize a deployment, farm pilot or live
member policy.
