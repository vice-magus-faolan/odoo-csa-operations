# Odoo CSA Operations

A modular Odoo 19 application suite for Community Supported Agriculture operations.

The project models CSA-specific concepts—seasons, share plans, memberships, distributions, entitlements, drop sites, and harvest-driven allocations—while keeping Odoo's standard applications responsible for generic ERP transactions.

## Status

Cycle 1 contains a verified Odoo 19 architecture spike for exactly `csa_core`, `csa_sale`, `csa_distribution`, `csa_allocation`, and `csa_stock`. It proves the bounded path from confirmed CSA sale line through membership, entitlement, approved allocation, native stock fulfillment, lot-bearing move lines, and drop-site batches.

Cycle 2 adds explicit native-reservation/shortage observation, custody evidence, authorized member handoff, native-outcome reconciliation, and a distribution completion gate. Cycle 3 adds manager-only operator surfaces for read-only loading summaries and pickup rosters, pre-lock skip/donation intent, missed-pickup evidence/correction, and hardened immutable lock evidence. It deliberately does not implement portal workflows, payment customization, Dispatch Management, MRP, route optimization, SNAP, assistance, custom mobile applications, partial-handoff/backorder policy, return/remedy workflows, a site/date operator role, or a custom roster PDF.

See [`docs/architecture/cycle-1-final-evidence.md`](docs/architecture/cycle-1-final-evidence.md) for the bounded Cycle 1 evidence, [`docs/architecture/cycle-2-completion-reconciliation-evidence.md`](docs/architecture/cycle-2-completion-reconciliation-evidence.md) for Cycle 2 behavior, and [`docs/architecture/cycle-3-operator-evidence.md`](docs/architecture/cycle-3-operator-evidence.md) with [`docs/operations/cycle-3-recovery.md`](docs/operations/cycle-3-recovery.md) for Cycle 3 verification, recovery, and remaining unknowns.

Cycle 4's optional `csa_portal` now provides authenticated exact-member read-only
membership, generated calendar/site-name and bounded history pages. It grants no
CSA model access or member mutation. Server farm scope remains unconfigured on
real data; no live policy, publication or deployment is implied. See
[`docs/architecture/cycle-4-readonly-surface.md`](docs/architecture/cycle-4-readonly-surface.md)
and ADR 0006 for the field/security/runtime contract and explicit test limitations.

## Design rules

- CSA membership is independent from Odoo Subscriptions.
- Fulfillment entitlements are first-class records.
- Weekly allocation is supply-driven, not a static manufacturing BoM.
- Drop sites are explicit CSA domain objects.
- Odoo owns sales, accounting, inventory, lots, packages, and batch transfers.
- Optional concerns stay out of the MVP until evidence justifies them.
- Generated entitlements, fulfillment, and batches must be idempotent.

See [`docs/project-brief.md`](docs/project-brief.md) for the complete product brief and [`docs/development.md`](docs/development.md) for development verification and recovery.

## Development installation

The CSA add-ons have been tested with Odoo 19 Community and PostgreSQL in a
development environment. Use a disposable database for evaluation.

1. Add this repository's `addons/` directory to Odoo's `addons_path`, keeping
   the standard Odoo add-on paths.
2. Restart the development server. With developer mode enabled, choose
   **Apps → Update Apps List** and clear the default **Apps** filter to find the
   CSA modules by technical name.
3. Install the modules you need; Odoo installs their declared dependencies.
   `csa_portal` is optional and is not required by the other CSA modules.

## Repository verification

From a clean, full Git checkout on a supported Docker development host, run:

```bash
./scripts/verify.sh
```

For requirements, offline checks and what the command runs and cleans up, see
[development verification](docs/development.md).

## License

The six CSA add-ons declare `LGPL-3` (GNU Lesser General Public License version
3). CSA-owned documentation, scripts, and configuration in this repository
are also licensed under GNU LGPL v3. See [LICENSE](LICENSE) and the companion
GNU GPL v3 text in [COPYING.GPL-3](COPYING.GPL-3), on which the LGPL is based.
This grant does not cover Odoo, PostgreSQL, or other third-party software or
materials; those remain subject to their own terms.

## Contributing and security

See [Contributing](CONTRIBUTING.md) for the pull request workflow and
[Security](SECURITY.md) for vulnerability reporting.
