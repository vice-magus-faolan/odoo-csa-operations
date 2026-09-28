# Cycle 1 final evidence and next-cycle recommendation

This packet records Cycle 1 architecture-spike evidence run at implementation commit `069e12712eb21b52e6d6920999a1873da785cd57`. Its documentation was committed at `19102d84bcb40bc83ddec1acc68cca4eee8297e4`; the delivered Cycle 1 baseline is `8f0abe670503ec82625f2a5aa9937ff8674e0af1`, which added sale-line provenance hardening after the evidence packet. It separates observed results from bounded conclusions. The retained databases named below are isolated development evidence, not production data.

## 1. Architecture decision records

The accepted decisions are:

- `docs/adr/0001-dated-entitlement.md`: a dated entitlement is the primary CSA fulfillment identity.
- `docs/adr/0002-sale-order-line-origin.md`: one confirmed Odoo sale-order line is the idempotent membership origin.
- `docs/adr/0003-human-approved-allocation-stock-batches.md`: a human-approved allocation creates native stock records and native batches.

Membership remains independent from subscriptions; allocation remains distinct from MRP; drop sites remain CSA objects rather than partner hierarchy; Odoo owns generic sales and inventory execution.

## 2. Final model diagram

```mermaid
erDiagram
  CSA_SEASON ||--o{ CSA_SHARE_PLAN : contains
  CSA_SEASON ||--o{ CSA_DISTRIBUTION : schedules
  CSA_SHARE_PLAN ||--o{ CSA_MEMBERSHIP : selected_by
  CSA_DROP_SITE ||--o{ CSA_MEMBERSHIP : defaults_for
  CSA_MEMBERSHIP ||--o{ CSA_ENTITLEMENT : owns
  CSA_DISTRIBUTION ||--o{ CSA_ENTITLEMENT : dates
  CSA_DISTRIBUTION ||--|| CSA_ALLOCATION : has
  CSA_ALLOCATION ||--o{ CSA_HARVEST_AVAILABILITY_LINE : records
  CSA_ALLOCATION ||--o{ CSA_ALLOCATION_LINE : approves
  CSA_ENTITLEMENT ||--o| CSA_STOCK_FULFILLMENT : produces
  CSA_STOCK_FULFILLMENT }o--|| STOCK_PICKING : executes
  CSA_DROP_SITE_BATCH }o--|| STOCK_PICKING_BATCH : groups
```

The primary retry boundaries are `source_sale_line_id`, `(membership_id, distribution_id)`, entitlement fulfillment, and `(allocation_id, drop_site_id)`.

## 3. Module dependency diagram

```mermaid
graph LR
  CORE[csa_core] --> DIST[csa_distribution]
  DIST --> SALE[csa_sale]
  DIST --> ALLOC[csa_allocation]
  ALLOC --> STOCK[csa_stock]
  SALE --> ODOOSALE[Odoo sale]
  STOCK --> INV[Odoo stock]
  STOCK --> BATCH[Odoo stock_picking_batch]
```

`csa_core` has no Inventory, payment, portal, Dispatch, MRP, or subscription dependency. `csa_stock` is the only Cycle 1 module that requires `stock` and `stock_picking_batch`.

## 4. Odoo object mapping

| CSA concern | CSA record | Native Odoo executor |
| --- | --- | --- |
| member and share commitment | `csa.membership` | `res.partner`, `sale.order.line` |
| dated fulfillment promise | `csa.entitlement` | no equivalent; this is CSA-owned |
| variable weekly composition | `csa.allocation` and lines | product and UoM |
| harvest lot selection | availability line | `stock.lot` |
| member fulfillment | `csa.stock.fulfillment` | outgoing `stock.picking`, `stock.move`, `stock.move.line` |
| drop-site loading group | `csa.drop.site.batch` | `stock.picking.batch` |
| member pickup list | `csa.dispatch.roster.line` | intentionally CSA-owned minimal roster |
| zero-total web order | no CSA override | `website_sale` payment-validation controller, `sale.order`, `sale_stock` picking |

## 5. Technical spike results

### Membership and allocation/stock

The committed focused tests prove confirmation-to-membership-to-entitlement generation, idempotency, approved allocation, unit conversion, lot-bearing move lines, lot-to-picking-partner recall, and two-site grouping. See `docs/architecture/cycle-1-membership-generation.md` and `docs/architecture/cycle-1-allocation-stock-spike.md`.

### Farm -> Drop Sites A/B/C native batch exercise

In retained database `csa_batch_dispatch_cycle1`, Odoo 19.0-20260908 installed `csa_stock`, `stock`, and `stock_picking_batch`. One approved allocation for three members at Drop Sites A, B, and C produced three `csa.drop.site.batch` records and three native batches:

| site | native batch | pickings |
| --- | --- | --- |
| Drop Site A | `BATCH/OUT/00004` | 1 |
| Drop Site B | `BATCH/OUT/00005` | 1 |
| Drop Site C | `BATCH/OUT/00006` | 1 |

Native batch names come from the `picking.batch` sequence. Each grouped picking had default `batch_sequence = 0`; Cycle 1 does not impose route order. `stock.picking.batch.action_print()` resolves to the native `stock_picking_batch.report_picking_batch` QWeb-PDF report. In the fresh evidence database the action first opened Odoo's document-layout configurator, which is expected before a layout is configured; no custom report was introduced.

The installed Community batch module exposes automatic batch maximum lines and maximum transfers on the picking type, but those limits govern native automatic batching. CSA currently creates one explicit batch per site and does not map a route capacity, stop order, travel time, vehicle, driver, or loading constraint into that feature. That is a deliberate gap, not a claimed route plan.

The Odoo image contains `stock_picking_batch`; no generic Dispatch Management add-on was installed, and no Enterprise source tree was present. The only add-on name containing `dispatch` was the unrelated Turkish e-dispatch localization. Therefore Dispatch Management, dispatch route sequencing, and Enterprise licensing are unverified and out of Cycle 1 scope.

### Authenticated zero-dollar eCommerce checkout

Retained database `csa_zero_checkout_cycle1` installed Odoo 19.0-20260908 `website_sale`, `payment`, `sale_stock`, and their dependencies. A portal user authenticated through `/web/session/authenticate`, added a published storable product priced at $0 through `/shop/cart/quick_add`, selected a published fixed-price $0 delivery method through `/shop/set_delivery_method`, then requested `/shop/payment/validate`.

Observed result:

- the user session was authenticated (`uid=5`);
- the cart contained the product and the delivery summary was $0.00;
- payment validation returned HTTP 303 to `/shop/confirmation`;
- native order `S00001` was `sale` with `amount_total = 0.0`;
- native outgoing picking `WH/OUT/00001` was generated and assigned with two moves (product and $0 delivery line);
- `payment_transaction_ids` was empty.

The first attempt without a delivery method correctly returned HTTP 422 (`No shipping method is selected`). That is a standard checkout precondition, not a zero-total failure. After selecting free delivery, no payment provider routing or transaction was required. The Odoo 19 controller source confirms this: at a zero total with no transaction it checks cart readiness and validates the order. No controller override is justified or added.

## 6. Known unknowns

1. Pickup versus delivery address and physical drop-site custody/location strategy.
2. Per-stop sequence, vehicle capacity, loading limits, driver workflow, route optimization, and Dispatch/Enterprise availability.
3. Package/scan workflow and chain-of-custody proof beyond lot-bearing move line to customer picking.
4. On-hand reservation, shortage handling, fulfillment completion, and reconciliation.
5. Makeup origin/expiry, proration, credits, cancellation remedies, and farm-wide cancellation audit detail.
6. Portal authorization, CSRF, cutoff enforcement, and minimized roster views.
7. SNAP, taxes, mixed tender, assistance eligibility, retention, and payment policy.

## 7. Bounded MVP backlog

1. Add assigned-site/date dispatch roles and record rules before exposing rosters beyond CSA managers.
2. Decide and prove an internal-location or outgoing-picking custody model for drop sites.
3. Investigate the installed/licensed Dispatch capability before adding route fields or stop ordering.
4. Add stock reservation, shortages, completion, and reconciliation after a real operations workflow is agreed.
5. Add package scanning only if pack-station evidence requires box-level identity.
6. Keep portal, SNAP, assistance, custom payments, MRP, and route optimization outside the next narrow slice unless separately approved.

## 8. Initial implementation

The implementation is confined to five modules:

- `addons/csa_core`
- `addons/csa_distribution`
- `addons/csa_sale`
- `addons/csa_allocation`
- `addons/csa_stock`

It uses Odoo ORM models, constraints, record rules, action methods, and native stock/batch records. There are no controller overrides, direct SQL in add-on code, MRP dependencies, payment provider changes, or public service exposure.

## 9. Automated test evidence

The following checks passed against the implementation represented by this evidence packet:

```bash
./scripts/verify.sh

docker compose exec --no-TTY odoo odoo \
  --addons-path=/usr/lib/python3/dist-packages/odoo/addons,/mnt/extra-addons \
  --http-interface=127.0.0.1 --http-port=8074 \
  --db_host=db --db_port=5432 --db_user=odoo --db_password=odoo \
  --log-level=error -d csa_stock_final_evidence_r2 --init=csa_stock \
  --without-demo=True --test-enable --test-tags /csa_stock --stop-after-init

docker compose exec --no-TTY odoo odoo \
  --addons-path=/usr/lib/python3/dist-packages/odoo/addons,/mnt/extra-addons \
  --http-interface=127.0.0.1 --http-port=8075 \
  --db_host=db --db_port=5432 --db_user=odoo --db_password=odoo \
  --log-level=error -d csa_cycle1_final_evidence --init=csa_stock \
  --without-demo=True --test-enable \
  --test-tags /csa_core,/csa_distribution,/csa_sale,/csa_allocation,/csa_stock --stop-after-init
```

The focused `csa_stock` suite and canonical five-module tagged suite both exited 0. The retained zero-checkout and three-site databases above supplement those automated module tests with real native Odoo integration evidence rather than substituting fabricated coverage.

## 10. Recommendation for Cycle 2

Proceed only with a small stock-operations slice: explicit inventory reservation/shortage behavior plus a reviewed drop-site custody model. Do not add Dispatch models, routing, portal checkout customizations, packages, or payment code until an installed-feature and operator-workflow decision establishes the real boundary. The native zero-total path works after normal cart readiness and free delivery selection, so a checkout controller override would be unnecessary risk.
