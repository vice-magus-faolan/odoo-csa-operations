# Repository operating rules

## Product boundary

Build the CSA operations layer between farm operations and standard Odoo 19 ERP capabilities. Do not turn this repository into a full farm-management ERP.

The project brief in `docs/project-brief.md` is the product source of truth. Architecture decisions belong in versioned ADRs under `docs/adr/`.

## MVP discipline

The first cycle proves this path with automated tests:

`Season → Share Plan → Membership → Entitlement → Distribution → Allocation → Odoo stock fulfillment → Drop-site batch`

Do not add SNAP, assistance, cooperative governance, work-share accounting, MRP integration, route optimization, crop planning, custom payment processing, or AI allocation to the MVP.

## Odoo boundaries

- Model CSA-specific concepts explicitly.
- Use native Odoo records to execute generic ERP transactions.
- Avoid monkey patches, broad controller overrides, direct SQL, and hidden coupling between optional modules.
- Keep optional dependencies out of `csa_core`.
- Prefer database constraints, deterministic services, and idempotent actions.

## Engineering and delivery

- Follow repository-local commands and Odoo conventions.
- Add tests for domain invariants and every generated-record idempotency path.
- Keep changed functions easy to reason about. Without a stricter local rule, warn around cyclomatic complexity 10 and require justification or refactoring above 15.
- Commit logical, reviewable changes on the task-scoped branch.
- Builder handoff must include the remote worktree, branch, full SHA, changed files, exact checks, and residual risks.
- Review must inspect the exact committed SHA; implementation and self-approval may not be combined.
- Do not push, merge, restart containers, expose services, or deploy unless the task explicitly authorizes that effect.
