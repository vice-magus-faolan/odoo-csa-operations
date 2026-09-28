# ADR 0004: Outgoing pickings remain inventory truth; CSA records custody evidence

## Status

Accepted for Cycle 2 reservation and custody increment.

## Decision

Keep one native outgoing `stock.picking` per eligible entitlement and one native
`stock.picking.batch` per `(allocation, effective_drop_site)`. The outgoing
picking retains the warehouse source and standard customer destination. Demand
is represented only by `stock.move.product_uom_qty`; the CSA layer confirms and
assigns the picking through public `action_confirm()` and `action_assign()`.
It does not pre-create move-line quantities or mark a picking done during
allocation generation.

`csa.stock.reservation` and `csa.stock.shortage` are CSA-owned projections of
the native result. They make full, partial, and zero availability explicit and
retryable without becoming an inventory ledger. A shortage is one stable record
per fulfillment/allocation-line pair and changes only after another native
assignment observation.

`csa.stock.custody.event` is append-only evidence for the limited physical
transitions implemented here: packed, dispatched, site received, and scoped
pre-dispatch cancellation. It is attached to the entitlement fulfillment and
its existing drop-site batch. A batch remains a loading/manifest grouping, not
proof that stock is physically held at the site.

## Consequences

Native Odoo quants, moves, move lines, and picking state remain the source of
inventory truth. A full reservation can progress to a CSA `ready_for_pack`
projection, but it does not state delivery, complete an entitlement, or
validate inventory movement. Partial and zero reservations remain visibly
blocked and may be re-observed after replenishment without duplicate pickings,
moves, batches, rosters, reservation records, shortage records, or custody
events.

The selected allocation lot is re-checked against native reserved move lines
for tracked products. A reservation of an unapproved lot fails the request and
rolls back both CSA and native generated records. Operations require both CSA
manager and native Inventory User authority; generic create, write, unlink,
and context-default paths cannot manufacture or change generated projections
or immutable custody evidence.

This deliberately does not create a Transit location or an internal stock
location for a drop site. Native Odoo does not claim site-held on-hand stock in
this increment. Add an internal site-transfer model only after an operator
requires native site on-hand truth and a separate spike proves aggregate,
lot-bearing transfers, partial reservation, returns, and reconciliation.
