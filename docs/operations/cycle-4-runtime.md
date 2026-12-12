# Cycle 4 runtime notes

> Historical development verification, not setup instructions. Use the
> [development verifier](../development.md) for current prerequisites,
> commands, logs and cleanup.

The Cycle 4 checks ran Odoo 19 Community and PostgreSQL on isolated synthetic
data. They exercised [own-member reads](../architecture/cycle-4-readonly-surface.md),
[policy-controlled actions](../architecture/cycle-4-member-action-surface.md)
and the [cumulative increment](../architecture/cycle-4-cumulative-acceptance.md).
No customer data, real farm policy, production runtime or OCA conformity was
validated.

## Isolation and operating cautions

The earlier runtime froze source and image inputs, verified non-root readability
of read-only mounts and used a separate test project with no published database
port. A temporary localhost UI check used a preflighted port and retired the UI
on exit. That historical UI helper is not part of the current verifier. Never
reuse a customer or legacy database, take over an unrelated project, switch
source under a running process or restart the legacy Compose stack to recover
verification. Customer services and data were not test resources.

The historical project stopped its own services and retained test databases,
volumes and logs for diagnosis. Never reset them to repeat a test. The current
portable verifier instead creates disposable projects and checks their teardown.
Use its printed project and diagnostics to troubleshoot owned resources; do not
prune Docker globally or delete unrelated data.

## Resource and runtime findings

Native PostgreSQL installation work exhausted the default 64 MiB shared-memory
filesystem. A later 256 MiB test setting fell below a 128 MiB free-capacity
check on retained data. The historical recovery used 512 MiB for PostgreSQL
shared memory within its unchanged 768 MiB memory and 0.75 CPU limits; Odoo
kept its separate 256 MiB shared-memory ceiling. Readback checked actual size
and free space, not just Compose configuration. This was isolated test sizing,
not production tuning or permission to recreate a shared service. Consult the
current [verifier configuration](../../scripts/compose.verify.yml) for current limits.

A Chrome/DevTools DOM signal established browser readiness, not member behavior.
Separate non-admin browser cases exercised own navigation, peer isolation and
request/receipt flow. A small measured UTC difference did not certify clock
synchronization. Installer, loader and browser logs were separate evidence;
installed modules or a login page alone did not prove business checks ran.

## Populated upgrade

The proof installed the exact pre-portal five add-ons first, then used their
services to persist synthetic enrollments, dispositions, lock history, stock,
shortage, custody, handoff and reconciliation data. Only fixture setup owned
its explicit commit. The candidate upgraded the original five and installed
`csa_portal` on that same isolated database. Retained values, identities and
history were compared; no real-data migration, fictional policy or backfill
was implied. A fresh-candidate update is not equivalent to this test.
