# Odoo CSA Operations

A modular Odoo 19 application suite for Community Supported Agriculture operations.

The project models CSA-specific concepts—seasons, share plans, memberships, distributions, entitlements, drop sites, and harvest-driven allocations—while keeping Odoo's standard applications responsible for generic ERP transactions.

## Status

Cycle 1 now contains a verified Odoo 19 architecture spike for exactly `csa_core`, `csa_sale`, `csa_distribution`, `csa_allocation`, and `csa_stock`. It proves the bounded path from confirmed CSA sale line through membership, entitlement, approved allocation, native stock fulfillment, lot-bearing move lines, and drop-site batches. It deliberately does not implement portal workflows, payment customization, Dispatch Management, MRP, route optimization, SNAP, assistance, or custom mobile applications.

See [`docs/architecture/cycle-1-final-evidence.md`](docs/architecture/cycle-1-final-evidence.md) for the ten Cycle 1 deliverables, observed zero-total checkout behavior, three-site batch evidence, limits, and next-cycle recommendation.

## Design rules

- CSA membership is independent from Odoo Subscriptions.
- Fulfillment entitlements are first-class records.
- Weekly allocation is supply-driven, not a static manufacturing BoM.
- Drop sites are explicit CSA domain objects.
- Odoo owns sales, accounting, inventory, lots, packages, and batch transfers.
- Optional concerns stay out of the MVP until evidence justifies them.
- Generated entitlements, fulfillment, and batches must be idempotent.

See [`docs/project-brief.md`](docs/project-brief.md) for the complete product brief and [`docs/development.md`](docs/development.md) for remote-stack startup, verification, retention, and recovery.

## Repository verification

```bash
./scripts/verify.sh
```

For the remote Odoo/PostgreSQL startup and installability proof, run:

```bash
./scripts/verify_stack.sh
```
