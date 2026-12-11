# Cycle 4 isolated runtime and verification contract

> Historical Cycle 4 evidence. For the current command, prerequisites and
> resource lifecycle, see [development verification](../development.md).

This is a development/test runtime, not deployment. The repository is Odoo 19
Community-compatible, independently authored LGPL-3; it does not claim OCA
conformity. Legacy no-policy Cycle 1–3 behavior is preserved. `csa_portal` is an
optional 19.0.1.0.0 member adapter: tokenless exact-owned membership/calendar/
history reads, scoped receipts and cutoff-governed skip/donation-intent forms.
Policy, immutable receipts and serialization belong to `csa_distribution`.
The accepted contract is ADR 0006; actual farm decisions H1–H6 remain unset.
The cumulative evidence/review boundaries are in
[`../architecture/cycle-4-cumulative-acceptance.md`](../architecture/cycle-4-cumulative-acceptance.md).

## Frozen lane and effect scope

Worktree: `/srv/projects/kanban-worktrees/odoo-csa-operations/t_78e8666f-cycle-4-member-portal`
Branch: `feature/t_78e8666f-cycle-4-member-portal`
Base: `840c5234064c6f815f67fc0eff71fd1cce1f854f`
Task project: `odoo-csa-c4-78e8666f`
Canonical repository `/srv/projects/odoo-csa-operations` is read-only to builders.
No push, target advancement, production configuration or legacy restart.

Every remote command uses the explicit-policy board wrapper from the task.
Every Compose call from the verifier provides project name, project directory,
`--env-file /dev/null`, frozen source/scripts, immutable image and the isolated
` scripts/compose.verify.yml` file. It NEVER uses `docker-compose.yml`, whose
legacy project is retained unchanged. Caller Compose/source/image overrides fail.

Only preparation/descendant tests may start/stop/recreate this task's new project.
No existing service authority. No database/volume/branch deletion. Unknown or
running retained project resources fail closed, rather than being taken over.

## Canonical commands

    ./scripts/verify.sh
    ./scripts/verify_stack.sh

The first command is the existing delivery-policy entrypoint, unchanged in policy.
It runs full stage-applicable coverage: source/dependency/compile/negative checks,
fresh six tests including post-install scaffold and member HTTP/browser cases, separate fresh original-five
installation/tests, real baseline-to-candidate fixture update, runtime/browser
prerequisites, named discovered/selected/executed results and stage mapping.
The second runs the same gate plus a temporary localhost application on
127.0.0.1:8089, after an unused-port bind check. It stops that UI before returning.
The UI has candidate CSA modules installed, not only a database selector.

The registered lane uses the exact task project above. For canonical delivery
from another clean registered checkout, default verification generates a distinct
`odoo-csa-verify-<random-id>` project with no published service ports. This is
bounded ephemeral test scope, NOT permission to restart legacy services or own
canonical deployment. Every invocation needs a clean committed source and takes
a source-verifier lock. Reviewers do not edit source. No competing writer is
allowed; commit/hash/status are checked at both ends.

For an explicitly separate five-only proof (NOT full delivery):

    python3 scripts/verification.py --five-only

Original five modules still install without the adapter; no original dependency
list changes. Full mode cannot be downgraded by a caller-selected stage/modules.
Optionality means `csa_portal` is uninstalled in its separate DB; sale's native
portal dependency is not an original CSA dependency on this optional adapter.

Fresh DBs use unique lowercase validated identifiers and atomic CREATE DATABASE.
`VERIFY_TEST_DATABASE=<new-name>` may name the fresh candidate DB; an existing
name rejects. Every repeat uses NEW names. No reset/reuse/drop. All test DBs,
logs, fixtures, stopped containers and project volumes are retained. Capacity
requires 4 GiB available memory and 10 GiB free disk before starting. PostgreSQL
is capped at 768 MiB/0.75 CPU with explicit 512 MiB `/dev/shm`, each Odoo/Chrome process at 2 GiB/1.5 CPU and
256 MiB shared memory. Tests are serial; database has no published port.

The DB tmpfs ceiling is part of, not additional to, its unchanged 768 MiB
container memory cap. Docker's implicit 64 MiB was exhausted by native registry
installation parallel-query dynamic shared memory (C4-VERIFY-SHM-001). The
initial 256 MiB setting later failed the unchanged 128 MiB free-capacity guard
with retained test data (133099520 bytes available). Jimmy approved a test-only
512 MiB ceiling on 2026-10-09 for `odoo-csa-c4-78e8666f`; total DB memory/CPU,
Odoo's 256 MiB ceiling and every other identity/capacity check remain unchanged.
The verifier also enforces that distinct Odoo ceiling on every source mount.
This is not an unbounded-memory or production tuning promise. Preflight records
host RAM/disk and validates DB image, healthy project/service identity, scoped
volume, unpublished port, CPU/memory limits and exact Docker `ShmSize`. Before
creating any fresh DB it also reads actual `/dev/shm` size/free bytes and requires
the exact 512 MiB filesystem with at least 128 MiB free; missing, undersized,
exhausted or oversized evidence fails closed. `database-runtime` and
`db-shared-memory.log` preserve this readback in every canonical/probe report.
Compose may recreate only the approved project's stopped DB container to apply
this setting; its original named volume, all retained DBs and failed evidence
remain intact. No legacy Compose or host setting changes are permitted.

Recovery authority is recorded on `t_d9620bda` and in the coordination packet
`research/cycle-4/jimmy-test-db-shm-approval-2026-10-09.txt`. Preserve failed
run 106, canonical report `5c28a0d63d1b47a8`, recovery `5fecaba1c2ef4154` and
diagnostic `67d8ff90818649ef`. Recheck frozen source/no writer/stopped owned
resources/capacity/unused localhost port before recreation; verify exact named
volume mounts and retained DB inventory afterward. No DB/volume/IPC/evidence
deletion. A further shortage blocks for a new operator decision, not a weakened
guard. Commit a clean successor and rerun both canonical entrypoints and focused
native update/HttpCase/browser proof; earlier green SHAs do not accept it.
Fresh cumulative Gilfoyle review covers the full baseline-to-successor range,
including this recovery and C4-CUM-MAPPING-001. No builder/verifier self-approval,
target advancement, push, deployment, farm activation or legacy restart follows.

## Identity, browser and truthful discovery

Test image recipe pins the inspected Odoo registry digest; browser/websocket
packages install only into this isolated image. Build is CPU/memory bounded.
Executed test image uses its immutable ID, recorded with recipe/base digest,
Odoo version and hashes of the installed loader/result/common/portal source.
PostgreSQL uses a pinned registry digest. Supplementary GID 1002 is checked by
actual non-root container reading; matching directory ownership alone is not proof.
Read-only mount, Compose labels, image, scoped volume names, health, resource
caps, module state, source tree digest and application probe are explicit.
Container environment/credentials are not dumped into identity evidence.

Actual Chrome + websocket CDP executes a named `CSA_PREFLIGHT_OK` DOM signal.
This is browser prerequisite proof ONLY, not member navigation/actions. Host and
container UTC epochs must agree within ten seconds; this does NOT certify NTP.
Actual non-admin business Chrome cases require `CSA_READONLY_BROWSER_OK`,
`CSA_PEER_BROWSER_OK` and `CSA_ACTION_BROWSER_OK` signals in both fresh-six and
baseline-update runs. Native preflight is not relabeled business proof. The
checked-in cumulative mapping covers all 49 inherited/final requirements. Earlier
stage masking/missing cumulative receipts fail closed. Actual source/command/
artifact hashes and the archived exact independent assessment packet feed
`cumulative-evidence.json`; CUM-01 through CUM-04 expose exact-SHA externally
owned pending review obligations. `passed`/`runtime_passed` are runtime results;
`canonical_full` means complete runtime coverage, not acceptance approval.
`acceptance_passed` remains false: no file or caller payload can award native
approval. Final immutable Gilfoyle runs and the guarded delivery path own that
separate decision. See the cumulative architecture document for the evidence map.

Installed Odoo 19 `tests.loader` enumerates imported cases and selector/phase
membership. Native `startTest` log identities and final post-teardown aggregate
must exactly match selected names; missing/zero result, errors, failures, skips,
retries or missing selected case fail. No static AST count is called execution.
The JSON report names imported/selected/executed/passed/failed/errored/skipped
separately. Original baseline coverage is preserved. Command/harness evidence is
not counted as Odoo methods. Gilfoyle exact-SHA approval is a separate native
lifecycle fact, never something the verifier self-awards.

The original 45 named methods are unchanged in identity and now explicitly run
post-install against the complete native adapter registry, including upgrades.
Passing `--test-tags` to Odoo shell implicitly enables tests during partial
registry load; discovery/fixture shells therefore set selector metadata only
AFTER loading a normal registry, and never use that CLI switch. The wrong-lot
rollback assertion is scoped to its allocation so retained unrelated fixture
reservations/shortages are not falsely treated as new effects.

The dependency-free complexity check conservatively counts branches, Boolean
operators and comprehensions in preparation functions and all optional portal Python. Warnings at 10–14 are
guard/audit assembly with focused negative coverage; none exceeds 15. It is not
an OCA lint/conformity claim. Existing non-preparation functions are not refactored.

## True upgrade, not a fresh-candidate update

Canonical gate archives EXACT baseline Git addons, hashes the archive/tree and
mounts it read-only in a separate new DB. It installs original five first.
Test-owned setup persists synthetic sale enrollments, partner/company/season/
plan/date identities, skip/intent/reversal, cancellation, immutable lock history,
approved allocations, native tracked products/lots/reservations/partial/zero
shortages, custody/missed/correction, authorized handoff/completion and externally
done needs-reconciliation evidence using baseline services. It does not fabricate
completed membership state where no baseline completion action exists.

A test-owned setup cursor commits only synthetic fixture data; normal business
services never commit. Snapshot records stable IDs, baseline stored CSA fields,
native links/quantities/states and evidence hashes. One-off baseline process exits
before the candidate source is mounted. On THE SAME fixture DB update original
five and init optional portal, execute required tests, compare exact retained
values/digest and retry generation without changed evidence. Actual new policy,
receipt, timezone and policy-pointer defaults remain absent/unset: no fictional
historical backfill. No customer DB or active source branch switching.

## Evidence, stop/start and recovery

Each invocation writes ignored `artifacts/cycle4/<id>/report.json` plus sanitized
identity JSON, logs, imported/executed manifests, baseline archive/fixture and
comparison. The task handoff names the exact full commit and report paths.
No logs claim farm activation, member behavior, production/customer outcome or
migration from a different baseline/platform. Failed attempts remain evidence.

Finally stop ONLY the named new project's service containers and any still-running
one-offs created by this invocation. No `down -v`, `rm`, volume pruning or database
drop. Inspect/read back stopped states, retained volume identity and unchanged
legacy container IDs/start times/images/mounts/ports. Processes referencing the
lane MUST remain stopped before source cleanup or upgrade source changes.

Rerun either canonical command to recover: approved lane retained project must
be stopped and owner/path labels match, DB volume is reused only to CREATE NEW
verification databases. Never reuse a retained verification DB except the
explicit baseline fixture handoff inside one invocation. To inspect failed state,
read its exact logs/identity/report; do not reset it. Re-run with fresh names.
If capacity/retention fills, block for operator retention decision, not deletion.

Runtime never remains serving a lane when this preparation returns. Descendants
repeat the same frozen-artifact gate, then use only this approved test project
for bounded tests. Exact-SHA independent review must precede next implementation.
