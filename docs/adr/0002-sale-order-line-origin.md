# ADR 0002: Confirmed sale-order line is the membership origin

Status: Accepted for Cycle 1

Context

One confirmed order can contain several relevant CSA products. Order-level origin would merge unrelated commitments and makes retries ambiguous.

Decision

`csa_sale` extends `sale.order.action_confirm`. After normal Odoo confirmation, every line whose product template selects a CSA share plan creates exactly one membership. Cycle 1 accepts only quantity 1 for each CSA share line. `csa.membership.source_sale_line_id` has a database unique constraint and is the idempotency key.

Retry behavior

The hook first reuses an existing membership for the source line and regenerates missing eligible entitlements. The same sale confirmation can therefore be invoked again without duplicate memberships or entitlements. The database constraint remains the final integrity boundary if concurrent transactions race. Any failure participates in the order confirmation transaction and rolls it back rather than leaving a half-created membership.

Consequences

A partner may have multiple concurrent memberships, each with one share plan. Sales remains the commercial record; CSA records explain the fulfillment commitment. Quantity above one is an explicit validation failure rather than an accidental multiplier. Household multiples, add-ons, and mixed tender are not implied by this choice and remain backlog work.
