# Verify a development checkout

`./scripts/verify.sh` runs the same disposable Odoo 19 Community checks as the
repository's GitHub Actions workflow. No running Odoo server, farm data, local
port mapping, or project-specific group is required.

## Requirements

- A clean commit in a full Git checkout. The populated upgrade fixture reads a
  historical release from Git, so a source archive or shallow clone is not enough.
- Linux x86-64, Bash, Python 3.12 or newer, and Docker with the Compose v2 plugin
  (`docker compose up --wait` support). Use a development daemon you control,
  not one hosting production workloads.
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
unknown paths select all add-ons; documentation-only changes still run the
static checks. CI additionally uses `--check-failure-cleanup` to exercise an
intentional container failure in a separate disposable project and verify that
it is recognized and the project's resources are gone.

## Logs and cleanup

Each run prints its ID and keeps logs in `artifacts/verify/<project>/` outside
Git. Diagnostic logs may contain generated fixture URLs; review those logs
before sharing. The verifier removes only the containers, networks and named
volumes belonging to its generated project on success or failure, and checks
for leftovers. Build images and caches are managed by Docker. If cleanup fails
or Docker is interrupted, check the printed project name and logs before any
manual action. Never run global pruning or operate the legacy stack as recovery.

The [Cycle 4 runtime](operations/cycle-4-runtime.md) and
[acceptance record](architecture/cycle-4-cumulative-acceptance.md) describe the
historical delivery environment. The current verifier replaces that worktree's
fixed paths, manual UI probe and approval/evidence packaging. It does not
replace independent source review or authorize deployment, a farm pilot or
activation of live member policies.
