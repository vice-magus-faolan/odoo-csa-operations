# ADR 0005: Reconcile native completion before closing a CSA distribution

## Status

Accepted for native completion and reconciliation.

## Decision

A native outgoing picking remains the inventory transaction. A CSA fulfillment is
only marked `member_handed_off` after an authorized operator has recorded site
receipt, verified full reservation, and successfully run the public Odoo
`stock.picking.button_validate()` flow without an interactive result or
backorder. The same transaction appends a custody event and marks the linked
CSA entitlement delivered.

A native picking that was completed outside that action is never treated as
proof of member delivery. The authorized reconciliation action writes the CSA
projection to `needs_reconciliation`, preserves the entitlement state, and
appends immutable evidence. A native cancellation maps to the CSA cancellation
state only while the entitlement remains active and custody has not advanced
beyond packing (pre-dispatch); a cancellation observed after dispatch or site
receipt is also left for reconciliation. Partial or zero reservation remains
`reservation_blocked` and cannot be handed off. Partial native
handoff/backorder policy is intentionally deferred.

A site batch is `reconciled` only when every fulfillment at that site has a
terminal native/CSA pair:

- `member_handed_off` + done picking + delivered entitlement; or
- `cancelled` + cancelled picking + cancelled entitlement.

`csa.distribution.action_complete()` requires CSA Manager and Inventory User
authority and refuses completion while any entitlement, fulfillment, or site
batch remains unreconciled. The manifest revision is part of every new custody
operation key, so a future correction/revision cannot collide with prior
immutable history.

## Consequences

The workflow does not infer delivery from reservation, packing, dispatch,
site receipt, batch membership, or an externally completed picking. No site inventory location, customer substitution, partial delivery,
return, physical donation, loss, damage, credit, or payment policy is added.

## Recovery

For a partial or zero reservation before dispatch, replenish native stock and
run the authorized reservation retry. It re-observes existing records; do not
regenerate fulfillment. Record packing, dispatch, and site receipt in order
before using the authorized member handoff.

Correct a missed pickup only through the authorized correction while the
picking is open, the distribution is in progress, and reservation is full.
It restores site-received custody without moving stock or declaring delivery.
An identical retry can return the same event if the current projection still
agrees; conflicting evidence is refused.

Use native-outcome reconciliation if a picking was completed or cancelled
outside CSA. If stock or delivery is disputed, keep the evidence and leave
closeout blocked until resolved. Escalate done-stock corrections to a separately
approved native return or remedy that retains prior evidence and appends the
correction. Do not edit custody, reservation, shortage, batch, roster, or
entitlement evidence directly or reset lifecycle state to retry.
