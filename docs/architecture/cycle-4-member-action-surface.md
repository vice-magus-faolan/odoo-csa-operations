# Cycle 4 member-action security surface

> Historical Cycle 4 evidence. For the current command, prerequisites and
> resource lifecycle, see [development verification](../development.md).

Engineering artifact for Odoo 19 Community; private Odoo-compatible six-addon repository, not an OCA conformity claim. Existing manifests/licenses/dependency graph are unchanged. No customer/farm policy is installed. H1–H6 remain human activation gates in ADR 0006. Preparation and read-only review precede this increment; independent exact-SHA Gilfoyle review and the existing c1ph3r assessment remain separate from builder tests.

## Narrow member HTTP boundary

| Surface | Authority | Effects / rejection |
| --- | --- | --- |
| GET owned dated entitlement | `auth=user`, readonly; original active portal-only user, exact partner and configured single farm company; coherent parents | Scalar existing read projection plus server-derived policy/cutoff/availability. No state/gate/event/receipt writes. No token-based delegation. |
| POST `/my/csa/entitlements/<id>/disposition` | Authenticated native session; native CSRF; URL-encoded exact single-valued fields (`csrf_token`, canonical UUIDv4 `request_id`, `action`, canonical positive `policy_revision`); no query/files/JSON/extra fields | Calls private distribution-owned service, never manager public actions under sudo. Only own coherent target, skip or donation intent. 303 to scoped historical receipt; controlled malformed 400/foreign 404/payload conflict or native busy 409. |
| GET `/my/csa/receipts/<uuid>` | Original user, actor partner, trusted company and current exact target ownership all rechecked | Historical scalar projection only; immutable decision, not a renewed acceptance. Reversal is displayed without reapplying disposition. |
| Generic CSA CRUD/RPC/export/relations | No portal CSA ACL or manager/Inventory grants | Policy/receipt create/write/unlink rejected even for managers; immutable evidence defaults rejected. Gate revisions/pointers reject generic values/defaults. Underscore services are not RPC-callable. |

Controlled personalized responses/redirects are `private, no-store`. Native auth/CSRF/dispatcher rejection precedes the controller: framework login redirects and dispatcher-type error pages are not application receipts and do not inherit controller headers. Tests distinguish these paths and assert absence of target-linked effects. Public POST may legitimately return native 303 to login; a status alone is not proof of acceptance.

No caller-selected partner, company, actor, reason, time, context, timezone, domain, target model, state or method is accepted as authority. The authenticated identity is captured before narrow sudo; elevated target resolution is constrained by that identity and trusted company configuration. Context is replaced with a fixed company/lang/active-test environment. No free-text member reason is offered: the semantic reason is `member_request` and channel is `member_portal`.

## Distribution-owned policy and audit

`csa.member.action.policy.action_configure_member_policy` checks active CSA Manager identity and target write access/company before elevation. Only explicit strictly typed, bounded supported inputs are accepted. Season IANA zone is explicit and immutable after reference; UTC-naive cutoffs require seconds and no microseconds. Local conversion rejects DST gaps and unresolved folds. Positive lifetime membership-season allowances count all corresponding accepted operator events, including legacy backend evidence; reversal never refunds allowance. Disabled is not unlimited.

Policy revisions are immutable; referenced season/company/date identity is protected. Revisions may only narrow allowed plans, deadlines and allowances; closed/disabled windows cannot reopen. No operational lock or fulfillment policy change is allowed. Legacy no-policy manager behavior is retained. Governed backend actions and existing bounded reversals use strict cutoff/quota policy without a late/post-lock exception. No member reversal endpoint exists.

Receipts retain original actor/partner/company, request identity and semantic hash, policy revision and cutoff/local-offset snapshot, decision clock, observed operational state, disposition and event linkage. Exact accepted or denied replay returns the same reference without extra receipt/event/quota/gate revision. Same key with different target/action/revision conflicts. Ownership is reauthorized before replay and receipt lookup. Receipt reads expose no staff notes, IDs, native stock records or approval references.

Authorization requires share-plan season = stored membership season = distribution season, alongside the existing exact-partner and parent-company checks. Policy validity independently requires its season to match all three. An inconsistent retained target is a generic unavailable/security response before new gate writes, receipt search for replay or effect creation, not a legitimate business-denial receipt. Current coherence is rechecked after locks and for receipt lookup. No historical identity repair or retargeting is introduced. Two real-session HTTP regressions (skip and donation intent) and a domain regression exercise test-owned synthetic retained corruption, no-effect rejection, coherent recovery and subsequent unavailable replay/receipt access; SQL corruption exists only in test setup and does not weaken protected production writers.

## Serialization and transaction ownership

`csa_distribution.models.csa_member_gate.member_gate` owns the shared season gate independently of optional portal. Native installed `lock_for_update(allow_referencing=True)` uses SKIP LOCKED with an all-or-error record-count contract; deterministic season, membership, distribution, entitlement order is used. Every participating writer advances/flushed shared row revisions so stale REPEATABLE READ snapshots provoke framework whole-request retry, not a query/savepoint retry. Replay locks season without advancing revisions. All rows are acquired before any gate revision changes: controlled busy has no partial business effects.

Cursor-local private nesting state is not a forgeable context capability. Nested operations must remain within the held season set. Membership creation/generation/cancellation/retarget, season/plan edits, distribution creation/transitions/cancellation, private entitlement mutation, policy edits, allocation proposal/approval, CSA stock generation and fulfillment operations join the distribution gate. No broad native stock override, monkey patch, business SQL, manual business commit/rollback, or parallel portal-owned locking subsystem is introduced.

The POST controller encloses submission parsing and the entire mutating domain call in a native flushing cursor savepoint. Exceptions leave that scope before controlled 400/404/409 translation, rolling back gate revisions, event, disposition and receipt together. Normal accepted and legitimate denied decisions release the savepoint and persist through normal framework completion. Serialization/deadlock errors are not caught and still reach Odoo whole-request retry, never an in-savepoint retry. No manual business commit/rollback is introduced.

Four named real-session HttpCase regressions inject both ValidationError and AccessError after receipt insertion for both skip and donation intent. They prove the complete decision was reached before the fault, then compare full season/membership/distribution/entitlement/evidence snapshots (including gates and write metadata) and native/financial records after the controlled response. Identical-request recovery records the real member actor/UTC evidence once, and replay returns the same receipt without any further writes. Normal denial receipt persistence remains independently covered.

The verifier's synthetic fixture setup and independent cursor/failure transactions explicitly own their commits/rollbacks; they are not production services. HTTP shared-cursor tests are not concurrency proof. `scripts/member_concurrency.py` uses real independent cursors, barriers, native lock failures, stale RR snapshots and installed framework `retrying`, including exhaustion and post-event fault rollback. Canonical verification requires every named case and stores its JSON evidence.

## Native and financial non-effects

### Parent-company writer inventory and creation-time site identity

C4-ACT-PARENT-WRITER-001 is closed at the producer, not by pretending cache
invalidation refreshes REPEATABLE READ. `csa_core.models.csa_domain.CsaDropSite.write`
checks native caller write access, then rejects any different `company_id` before
any write. This applies to every site, including unreferenced/inactive records,
multi-record writes and ordinary sudo. A company's site identity is fixed by
native creation and company checks; same-company and name/address/host/capacity/
active metadata writes retain their existing ACL/rule and ORM behavior. There
is no context exception, special repair API, schema, broader sudo or manual
transaction management. This is an intentional compatibility narrowing: an
unused site cannot be reassigned to another farm either. Create a distinct site
in that farm, without retargeting historical records. A referenced-only search
was rejected because a concurrent reference producer could be invisible to its
snapshot. Unconditional identity cannot lose that race and needs no additional
shared site revision or cross-module lock ordering.

The actual `_member_action_coherent` inputs and producer coverage are:

| Parent/field consumed | Actual producer and boundary |
| --- | --- |
| Entitlement membership/distribution/company and stored site | Generated private creation; generic identity writes denied; `_write_authorized` and generation use distribution's season gate. Company derives from immutable referenced distribution/season identity. |
| Entitlement override/effective site | Manager-only `action_set_drop_site_override` through gated `_write_authorized`; native company checks; effective site is derived. Every pointed-to site's company is immutable at the core writer. |
| Membership partner/plan/site and stored season/company | Core ordinary `write` enters distribution's membership/season gate; dated history cannot cross seasons. Generation (including sale confirmation) and cancellation share that gate. Site-company identity remains stable regardless of when a reference is created. |
| Plan season/company/default site/active | Distribution `CsaSharePlan.write` shares season gate, forbids referenced season reparenting; company derives from season; native same-company site checks. Every default site's company is fixed independently of portal/stock. |
| Season company/state and distribution season/date/company/state | Distribution season/distribution write/transition/cancel hooks share season gate; referenced company/season/date identity edits are denied. Distribution company derives from season. |
| Site company in stored, override/effective, membership and plan-default positions | One unconditional core `CsaDropSite.write` producer guard covers all positions before any supported reparenting effect, even where all four positions refer to distinct sites. `res.company` IDs are immutable native record identity. |
| Other original authority (original user partner/company authorization and trusted config) | Re-resolved by `_member_action_scope`, not domain-parent fields; no new user/configuration authority or changes in this correction. Their administration remains outside this site's producer invariant. |

Allocation proposal/approval, member lock, policy revision, fulfillment generation
and state-affecting CSA stock services retain the existing season-gate boundary;
the new site guard requires only `base`, so optional adapter boundaries and
original manager stock authority are unchanged. No supported domain-parent
company writer in the predicate bypasses either a stable identity or its
existing revision gate. Raw SQL corruption/third-party private ORM bypasses are
not supported writer APIs or repaired by this increment.

Canonical independent-cursor tests cover writer-first with an already established
member RR snapshot and request-first with an uncommitted held member decision,
for skip and donation intent. Each uses an ordinary multi-company non-admin
manager and four distinct site roles: the writer is refused with no site/gate/
metadata/evidence effect, the coherent member control commits once, and later
refused reparenting/replay/receipt lookup leave the same decision unchanged.
Real-session HttpCase regressions additionally exercise generic unavailable
submission/replay/receipt access after test-owned retained corruption of each
site role, preserving state/gates/event/receipt/native/financial snapshots.
This synthetic corruption is not a production retargeting/repair path; shared
HttpCase cursors are not the separate barrier concurrency evidence.

Member disposition changes only dated entitlement state, append-only operator evidence/receipt and private gate revisions. It excludes that entitlement from current native allocation eligibility but never rewrites approved allocation, picking/move/line/quant/lot/batch/custody/accounting/sale records. Tests compare stored native and financial snapshots and exercise real allocation/fulfillment closure. Skip is not a refund/credit/makeup; donation intent is not physical donation, tax receipt or stock movement. Authorized native handoff remains the sole delivered boundary; existing stock/custody/roster/loading/reconciliation/missed-correction tests remain mandatory.

## Evidence and recovery

Run `./scripts/verify.sh` and `./scripts/verify_stack.sh` only from the registered clean sequential lane, approved isolated project and fresh databases. Actions-stage mapping carries inherited preparation/read-only checks plus ACT/CONC requirements. Native imported/selected/executed identities and totals must agree with zero failures/errors/skips. Three actual Chrome success signals are required. Exact baseline five is installed and persisted before candidate update; old stored identity/evidence is hash-compared and new policy/receipts/zone/pointers must remain unset rather than fabricated backfill.

Freeze source during tests and review. Keep retained databases/volumes/containers/logs; stop only new-project containers, verify stopped state and unchanged legacy identity. No push, main advancement, deployment or real farm activation is part of this artifact. Failed/intermediate probes are retained and never treated as acceptance. Runtime and final SHA receipts belong to the verifier report and native review handoff, not guessed into this document.

Residual boundaries: season-level serialization intentionally trades write throughput for conservative eligibility safety; private exact-version ORM lock behavior requires reinspection on Odoo upgrades; corrupted historical fixtures exercise fail-closed reads without implying normal writers may corrupt identities. Real farm terms, real member support/privacy retention and production outcomes are unobserved.
