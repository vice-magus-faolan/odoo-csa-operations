# Cycle 4 cumulative development acceptance

> Historical development evidence, not a present-day result or deployment
> approval. See [development verification](../development.md) for current checks.

## Scope

Cycle 4 added the optional member portal over the original five modules at the
pre-portal baseline `840c5234064c6f815f67fc0eff71fd1cce1f854f`. Sale-line
enrollment, allocation approval, native stock and custody, manager loading and
rosters, missed correction and authorized member handoff remain the foundation.
No original module requires the portal. This is Odoo 19 Community compatibility,
not an OCA conformity claim.

[ADR 0006](../adr/0006-exact-member-portal-cutoffs.md) owns the member contract.
The [read surface](cycle-4-readonly-surface.md) and
[action surface](cycle-4-member-action-surface.md) explain implemented boundaries.
Distribution owns policy, quota, immutable receipts and the shared season gate;
the portal adds scoped reads and forms, not generic model access or a new stock
operation. Only authorized member handoff establishes delivery.

## Findings and regression evidence

The action candidate `27a1ddc2feb3968ec3c9da5b04e53361607bccb6` received an
[independent security assessment](../security/cycle4-assessment-27a1ddc.txt).
No blocking finding remained on that assessed artifact. That conclusion does
not approve a successor or an unreviewed change in authority.

| Concern | Resolution and regression evidence |
| --- | --- |
| Decision atomicity | A native savepoint rolls back the full action before a controlled error response. Four real-session skip/intent fault cases in the [action tests](../../addons/csa_portal/tests/test_actions.py) verify rollback, recovery and replay. Separate [independent-cursor cases](../../scripts/member_concurrency.py) exercise native contention and whole-transaction retry. |
| Parent coherence | Submission, replay and receipt lookup require consistent membership, plan and distribution seasons. Domain and real-session cases reject synthetic incoherent records without retargeting them. |
| Site ownership | A site stays in its creation company, even if unreferenced or written by a privileged caller. HTTP and independent-cursor cases cover the different site roles and both orders of a competing write. Create a distinct site for a different company; do not move historical records. |
| Single company and portal role | The one server parameter re-scopes the adapter for all members. Native exclusive roles and explicit internal-user denial protect the member boundary. |
| Throughput | The shared season gate favors correct decisions over parallel writes within a season. No load or capacity certification was performed. |
| PostgreSQL resource failure | An isolated shared-memory sizing correction and readback addressed registry installation failure. See the [runtime notes](../operations/cycle-4-runtime.md); it was not a production setting. |

## Verification then and now

The historical cumulative gate kept separate fresh six, original five without
portal, and a populated baseline-five-to-candidate upgrade. The latter preserved
identities, recorded dispositions and locks, native fulfillment and custody,
shortages and reconciliation without backfilling policy, timezone or receipts.
Native discovery and execution, actual browser signals and independent
transaction cases were distinct sources of evidence. Historical requirement-ID
accounting and its report format were retired with the old verifier.

Today the [portable verifier](../development.md#what-a-green-check-means)
checks selected and executed native identities and results, not requirement-ID
traceability. Runtime passes and source review are distinct. Neither historical
artifacts nor a successful current run establish production use, operator or
printer readiness, real credentials/MFA, clock synchronization or pilot success.

A lost member response leaves the result unknown until an authorized receipt
lookup or identical retry. Replay does not reopen a cutoff. Do not edit
immutable records, reuse customer data or reset unrelated test resources to
resolve an uncertain outcome. No real policy enablement or deployment follows
from this evidence.
