# Cycle 1 membership-generation architecture packet

This packet is the committed implementation contract for the minimal CSA domain. It intentionally stops before allocation, stock, portal, assistance, and other optional concerns.

## Final module boundary

```mermaid
graph LR
    CORE[csa_core: season, share plan, membership, drop site]
    DIST[csa_distribution: distribution, entitlement, locks]
    SALE[csa_sale: confirmed sale-order line bridge]
    CORE --> DIST
    DIST --> SALE
    SALE --> ODOO_SALE[Odoo sale.order and sale.order.line]
```

`csa_allocation` and `csa_stock` remain empty boundaries for the next separately reviewed spike. The core does not require inventory, MRP, subscriptions, payment processing, or portal.

## Final model diagram

```mermaid
erDiagram
    CSA_SEASON ||--o{ CSA_SHARE_PLAN : contains
    CSA_SEASON ||--o{ CSA_DISTRIBUTION : schedules
    CSA_SHARE_PLAN ||--o{ CSA_MEMBERSHIP : selected_by
    CSA_DROP_SITE ||--o{ CSA_SHARE_PLAN : default_for
    CSA_DROP_SITE ||--o{ CSA_MEMBERSHIP : default_for
    CSA_MEMBERSHIP ||--o{ CSA_ENTITLEMENT : owns
    CSA_DISTRIBUTION ||--o{ CSA_ENTITLEMENT : dates
    SALE_ORDER_LINE ||--o| CSA_MEMBERSHIP : originates
```

The primary entitlement identity is `(membership_id, distribution_id)`. `source_sale_line_id` is unique. Company is stored or related on every CSA business model and guarded by record rules.

## Odoo mapping

| CSA concern | Cycle 1 model or hook | Native Odoo boundary |
| --- | --- | --- |
| Customer | `csa.membership.partner_id` | `res.partner` |
| Sellable CSA share | product template plan selector | `product.template`, `product.product` |
| Enrollment | confirmation hook | `sale.order`, `sale.order.line` |
| Weekly promise | `csa.entitlement` | No native replacement |
| Drop-site default and one-week move | `csa.drop.site`, entitlement override | `res.partner` address only by reference |
| Future physical fulfillment | deferred to `csa_stock` | `stock.picking`, `stock.picking.batch`, `stock.lot`, package |

No payment credential, assistance, SNAP, eligibility document, portal controller, delivery route, or stock transaction is introduced here.

## Integrity and authority

- Share-plan capacity is checked for active non-overridden memberships. A capacity override requires a reason.
- Membership and plan names are bounded by database uniqueness where an identity exists.
- `source_sale_line_id` is assigned only by the private sale-confirmation boundary; generic ORM/RPC create, write, and `default_*` paths reject it, and it is immutable after creation.
- Before a membership is created or reused, that boundary requires one confirmed CSA sale line and derives the membership's company, partner, share plan, and default drop site from it. An existing mapping with any mismatched derived value is rejected rather than reused.
- The sale-line and entitlement unique constraints remain the final retry-safe boundaries after those provenance checks.
- A late membership creates only distributions on or after its start date that are still draft or open. There is no past or locked backfill and no Cycle 1 proration engine.
- Primary entitlement identity is never accepted from generic ORM/RPC creation or `default_*` context. The private membership-generation boundary validates active membership, start date, company and season, default drop site, and a draft or open distribution before creation.
- Employee CSA users receive company-scoped read access. CSA managers receive create and write access where authorized, but generic entitlement identity creation is denied and no deletion right exists, preserving history.
- Portal users are not granted access. Any future portal surface must supply a separate authorization, IDOR, CSRF, and roster-data review.
- Direct cross-company relations are rejected by Odoo company checks and model constraints.

## Focused acceptance evidence

The module tests cover relationship construction, capacity override, company record-rule isolation, primary uniqueness, generation retry, one-week site override, history preservation, one membership per relevant sale line, repeated confirmation, rejected multi-quantity lines, manager denial of sale-line origin forging/rebinding, and rejection of a deliberately simulated invalid legacy source mapping.

## Unknowns and bounded backlog

1. Makeup entitlement origin and expiry policy.
2. Proration, credits, remedies, and cancellation formulas.
3. Distribution bulk-cancellation event audit record beyond the idempotent state transition.
4. Allocation weights, availability, and explicit human approval workflow.
5. Native stock route, member versus site picking, batch, package, and lot provenance proof.
6. Portal authorization, CSRF protection, cutoff enforcement, and data-minimized member views.
7. SNAP, mixed tender, taxes, fees, assistance eligibility, and retention policy.
8. Add-on identity and propagation rules.

The next stock spike must consume dated entitlements and preserve the stated primary keys. It must not infer an unsupported allocation or payment policy.
