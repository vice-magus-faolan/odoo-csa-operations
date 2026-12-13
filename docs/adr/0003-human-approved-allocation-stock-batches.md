# ADR 0003: Human-approved allocation drives native stock batches

## Status

Accepted for the initial allocation and fulfillment design.

## Decision

`csa.allocation` is a single, company-scoped record per distribution. Staff enter harvested availability and an explicit per-share-plan output; the system does not optimize, substitute, or infer quantities. A CSA manager proposes and then approves it only after available quantity covers the output multiplied by eligible scheduled/ready entitlements. Approval locks availability and output lines.

`csa_stock` requires a native `stock.lot` on each availability line. Fulfillment
creates one native outgoing `stock.picking` per eligible entitlement and one
native `stock.picking.batch` per `(allocation, effective_drop_site)`. Retry keys
are entitlement and allocation/site, so a completed retry reuses existing
evidence. The initial proof created lot-bearing move lines during generation;
[ADR 0004](0004-outgoing-pickings-custody-evidence.md) supersedes that detail:
generation now creates demand-only moves and native reservation owns move lines.

The native batch is the loading summary: it aggregates the site pickings and retains Odoo's standard printable batch action. The initial CSA roster was limited to member name, pickup reference, site,
and date. Roster access remains manager-only, with no sales order, invoice,
payment, assistance, or peer-host access.

## Consequences

The initial proof established stock demand and lot-to-customer recall, not complete farm-to-consumer provenance. It did not introduce route optimization, packaging, a portal, or a dispatch controller. The generating manager also needs Odoo Inventory User rights; CSA authority alone is intentionally insufficient to create native stock transactions.

Packages remain optional native `stock.package` records for a later packing proof. Drop sites are operational grouping keys in this design, not stock locations; the outgoing picking still uses the configured warehouse source and standard customer destination. Native batch transfer is Community functionality. Dispatch Management, routing limits, and delivery sequencing require a separate installed-feature and license verification.
