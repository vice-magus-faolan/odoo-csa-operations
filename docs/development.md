# Development and canonical verification

The current approved environment and exact start/stop/recovery contract are in
[`operations/cycle-4-runtime.md`](operations/cycle-4-runtime.md). This is not a
production deployment. Use the canonical verifier, not the legacy Compose project.

## Historical Cycle 1 resource identity (read-only)

`docker-compose.yml` limits PostgreSQL to 0.75 CPU / 768 MiB and Odoo to 1.5 CPU / 1 GiB. Plan for at least 2.25 CPU and 1.75 GiB of available Docker capacity, plus image-pull and volume overhead.

PostgreSQL has no host port. Odoo binds only a Compose-resolved localhost port; inspect it with `docker compose port odoo 8069`. It is not reachable from the network without a separate operator action. The stack uses named `postgres-data` and `odoo-data` volumes. The source add-on mount is read-only.

The Odoo process receives the remote worktree's project group as a supplementary group so it can read the bind-mounted add-ons without running as root. The default `ODOO_ADDONS_GID=1002` matches the designated host; if that group changes, set the value to `stat -c %g addons` before startup.

The long-running Cycle 1 UI has a retired source mount. Healthy database-selector
output does not prove current CSA addons. Do not restart, rebind, recreate or use
it as candidate application evidence. Its retained data and volumes are protected.

## Verification and retention

```bash
./scripts/verify.sh
./scripts/verify_stack.sh
```

Both commands now run the isolated full stage gate: fresh six/five installs/tests,
actual named discovery, runtime/browser prerequisite, member read/action HTTP/
browser checks, independent-cursor concurrency/retry/rollback, and genuine persisted
baseline-to-candidate update. `verify_stack.sh` additionally checks the approved
temporary 127.0.0.1:8089 application and stops it before returning. No deployment
policy change or legacy service ownership is implied.

Use new unique databases on every repeat; retained DB reuse rejects. Save the
reported exact-SHA `artifacts/cycle4/<id>/report.json` and accompanying logs.

The cumulative contract/evidence and member-facing limitations are in
[`architecture/cycle-4-cumulative-acceptance.md`](architecture/cycle-4-cumulative-acceptance.md).
Canonical tests do not award independent review or approve real farm activation.
All 49 mandatory IDs now appear in the committed cumulative mapping and report;
missing cumulative evidence or an earlier-stage downgrade fails. Runtime success
is distinct from `acceptance_passed=false` with exact-candidate external review
gates pending. Consume native immutable Gilfoyle approval, not a verifier payload,
before any downstream delivery.

## Teardown and recovery

The verifier stops only its new named test project, preserving databases, volumes,
logs and stopped containers. Rerun either verifier to recover on fresh DBs after
checking its stopped owner/path identity. No database/volume/branch deletion,
destructive reset, orphan removal or legacy Compose command is routine recovery.
If retained evidence exhausts capacity, request an operator retention decision.
