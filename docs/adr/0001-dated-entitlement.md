# ADR 0001: Dated entitlement is the CSA fulfillment identity

Status: Accepted for the initial entitlement model

Context

A membership describes a customer commitment. It cannot represent a weekly operational fact without losing history when a member skips, moves sites, receives a makeup, or the farm cancels a distribution.

Decision

`csa.entitlement` is the canonical primary record for one membership and one distribution. The database enforces `unique(membership_id, distribution_id)`. The initial drop site is copied from the membership. A one-week change writes an optional override and captures a reason, actor, and timestamp; it never changes the membership default.

Initial lifecycle states

- Membership: active, cancelled, completed
- Distribution: draft, open, member_locked, operations_frozen, in_progress, completed, cancelled
- Entitlement: scheduled, ready, delivered, missed, cancelled

The generation service assigns primary identity; generic creation and defaults
cannot set it. It generates entitlements for eligible draft or open
distributions dated on or after the membership start date.

Only action methods perform state transitions. Membership cancellation changes only scheduled or ready entitlements to cancelled. Delivered and missed outcomes are retained. Distribution cancellation is idempotent for an already cancelled distribution and preserves terminal entitlement outcomes.

Consequences

The model supports historical reconstruction and future stock work without treating a subscription date as fulfillment history. Makeup is deliberately deferred: it will be a new entitlement with an origin reference, not a mutation of the original identity.
