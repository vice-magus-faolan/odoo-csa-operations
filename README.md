# Odoo CSA Operations

A modular Odoo 19 application suite for Community Supported Agriculture operations.

The project models CSA-specific concepts—seasons, share plans, memberships, distributions, entitlements, drop sites, and harvest-driven allocations—while keeping Odoo's standard applications responsible for generic ERP transactions.

## Status

Architecture validation and first-cycle technical spikes. The first cycle must prove the path from a CSA season and membership through entitlement generation, approved allocation, stock fulfillment, and drop-site batching with automated tests.

## Design rules

- CSA membership is independent from Odoo Subscriptions.
- Fulfillment entitlements are first-class records.
- Weekly allocation is supply-driven, not a static manufacturing BoM.
- Drop sites are explicit CSA domain objects.
- Odoo owns sales, accounting, inventory, lots, packages, and batch transfers.
- Optional concerns stay out of the MVP until evidence justifies them.
- Generated entitlements, fulfillment, and batches must be idempotent.

See [`docs/project-brief.md`](docs/project-brief.md) for the complete product brief.

## Development environment

The canonical checkout and Docker runtime live on the designated remote development host under `/srv/projects/odoo-csa-operations`. Do not run the Odoo/PostgreSQL stack from a dispatcher-side coordination checkout.

Canonical repository verification:

```bash
./scripts/verify.sh
```

Container startup and Odoo test commands will be documented after the first repository-skeleton spike establishes the supported Odoo 19 image and add-on mount layout.
