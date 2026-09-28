# Cycle 2 completion and reconciliation evidence

## Delivered boundary

Cycle 2 retains native Odoo outgoing pickings as stock truth and makes CSA
fulfillment projections explicit. Full reservation can progress through packed,
dispatched, and site-received evidence. Only the authorized member-handoff
action validates a full native picking, appends immutable handoff evidence, and
transitions the linked entitlement to delivered in the same transaction.

A native picking completed outside that action is deliberately projected to
`needs_reconciliation`, not delivered. A native cancellation is reconciled to a
CSA cancellation only while the entitlement is still active and custody has not
advanced beyond packing (pre-dispatch); a cancellation observed after dispatch
or site receipt stays in reconciliation. Partial and zero
reservation stay visible and block handoff; replenishment retry reuses the
existing generated records. Backorder/partial-handoff policy remains deferred
rather than silently selecting Odoo cancellation or backorder behavior.

Custody transitions re-observe current native picking and reservation state
before appending evidence: a picking that was cancelled or completed natively,
or a reservation that no longer covers the demand, blocks the transition
instead of attesting a stale stored projection.

## Fresh-database evidence

On Odoo `19.0-20260908`, a fresh canonical verification database
(`csa_cycle2_remediation_verify1`) installed
`csa_core,csa_sale,csa_distribution,csa_allocation,csa_stock` and ran
`scripts/verify.sh` to green: **0 failed, 0 errors of 39 tests** across the
five modules (`csa_stock` alone: 17). The suite covers:

- full reservation through authorized handoff, idempotent custody evidence,
  site reconciliation, and distribution completion gating;
- partial/zero shortage and replenishment retry without duplicate generated
  records;
- external native completion mapped to `needs_reconciliation`, not delivery;
- external native cancellation mapped once to cancellation evidence;
- post-dispatch native cancellation held in reconciliation, not terminal
  cancellation;
- custody transitions blocked by stale reservation or terminal native picking
  state;
- unauthorized projection mutation/context defaults, roster privacy,
  multi-company isolation, wrong-lot rollback, and Cycle 1 normalization.

`./scripts/verify.sh` now runs the static checks plus the all-five-module tagged
Odoo suite against a caller-selected, never-reused `VERIFY_TEST_DATABASE`.
It fails closed if that database already exists, preventing stale test evidence.

## Operator recovery

Use `action_retry_reservation` after replenishment and before dispatch. Use
`action_reconcile_native_outcome` when native inventory was changed outside the
CSA action. Do not use a generic write, context default, direct entitlement
delivery action, or native cancellation after dispatch to repair an outcome.
Those paths either deny access or leave the fulfillment unreconciled by design.

## What remains unobserved

This evidence does not prove partial delivery/backorder disposition, missed
pickup, returns, donation, damage, loss, site on-hand stock, packages/scanning,
portal access, or payment/credit remedies. Those need separate policy and native
Odoo workflow proof before implementation.
