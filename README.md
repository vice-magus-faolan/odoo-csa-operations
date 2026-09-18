# Odoo CSA Operations

A modular Odoo 19 application suite for Community Supported Agriculture operations.

The project models CSA-specific concepts—seasons, share plans, memberships, distributions, entitlements, drop sites, and harvest-driven allocations—while keeping Odoo's standard applications responsible for generic ERP transactions.

## Status

Cycle 1 provides a reproducible Odoo 19 + PostgreSQL development environment and installable skeletons for exactly `csa_core`, `csa_sale`, `csa_distribution`, `csa_allocation`, and `csa_stock`. It deliberately contains no CSA domain behavior yet.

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
