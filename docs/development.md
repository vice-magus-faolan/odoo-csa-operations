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
unknown paths select all add-ons. On a PR that only changes recognized
Markdown documentation, the verifier runs the static checks
without starting Odoo; a non-Markdown path under `docs/` is not exempt. When
native tests are selected, CI also uses `--check-failure-cleanup` to exercise an
intentional container failure in a separate disposable project and verify that
it is recognized and the project resources are gone.

## Logs and cleanup

Each run prints its ID and keeps logs in `artifacts/verify/<project>/` outside
Git. Diagnostic logs may contain generated fixture URLs; review those logs
before sharing. The verifier removes only the containers, networks and named
volumes belonging to its generated project on success or failure, and checks
for leftovers. Build images and caches are managed by Docker. If cleanup fails
or Docker is interrupted, check the printed project name and logs before any
manual action. Never run global pruning or use the legacy Compose stack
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
