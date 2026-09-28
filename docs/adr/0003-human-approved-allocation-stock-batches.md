# ADR 0003: Human-approved allocation drives native stock batches

## Status

Accepted for Cycle 1 spike.

## Decision

`csa.allocation` is a single, company-scoped record per distribution. Staff enter harvested availability and an explicit per-share-plan output; the system does not optimize, substitute, or infer quantities. A CSA manager proposes and then approves it only after available quantity covers the output multiplied by eligible scheduled/ready entitlements. Approval locks availability and output lines.

`csa_stock` adds a required native `stock.lot` to each availability line for this spike. Fulfillment creates one native outgoing `stock.picking` per eligible entitlement, with native `stock.move` and lot-bearing `stock.move.line` records. It groups those pickings in one native `stock.picking.batch` per `(allocation, effective_drop_site)`. Retry keys are entitlement and allocation/site, so a completed retry reuses existing evidence. Cycle 2 supersedes the generation detail: it creates demand-only moves, then public native reservation creates or updates move-line reservation truth.

The native batch is the loading summary: it aggregates the site pickings and retains Odoo's standard printable batch action. The CSA roster is a manager-only generated model containing only member name, pickup reference, site, and date; it deliberately excludes sales order, invoice, payment, assistance, and peer-host access.

## Consequences

This proves stock demand and lot-to-customer recall without inventing a route optimizer, package workflow, farm provenance model, portal, or dispatch controller. The generating manager also needs Odoo Inventory User rights; CSA authority alone is intentionally insufficient to create native stock transactions.

Packages remain optional native `stock.package` records for a later packing proof. Drop sites are operational grouping keys in this spike, not stock locations; the outgoing picking still uses the configured warehouse source and standard customer destination. Native batch transfer is Community functionality. Dispatch Management, routing limits, and delivery sequencing require a separate installed-feature and license verification.
