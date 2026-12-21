# Odoo CSA Operations

A modular Odoo 19 application suite for Community Supported Agriculture operations.

The project models CSA-specific concepts—seasons, share plans, memberships, distributions, entitlements, drop sites, and harvest-driven allocations—while keeping Odoo's standard applications responsible for generic ERP transactions.

## Developer alpha

Production hosting is undecided; this developer alpha targets self-managed
Odoo 19 Community for evaluation with synthetic data in a disposable PostgreSQL
database. CSA Operations covers seasonal share enrollment, dated entitlements,
and harvest-driven fulfillment grouped by pickup site. It is not a full
farm-management ERP, a production installation guide, or a live farm pilot.

## Design rules

- CSA membership is independent from Odoo Subscriptions.
- Fulfillment entitlements are first-class records.
- Weekly allocation is supply-driven, not a static manufacturing BoM.
- Drop sites are explicit CSA domain objects.
- Odoo owns sales, accounting, inventory, lots, packages, and batch transfers.
- Optional concerns stay out of the MVP until evidence justifies them.
- Generated entitlements, fulfillment, and batches must be idempotent.

## Modules

| Add-on | Direct dependencies | What it provides |
| --- | --- | --- |
| `csa_core` | `base` | Seasons, share plans, memberships and drop sites |
| `csa_distribution` | `csa_core` | Dated distributions and entitlements, operator dispositions, member policies and receipts |
| `csa_sale` | `csa_distribution`, `sale` | Enrollment from confirmed CSA sale lines |
| `csa_allocation` | `csa_core`, `csa_distribution`, `product` | Harvest-driven allocation with human approval |
| `csa_stock` | `csa_core`, `csa_distribution`, `csa_allocation`, `stock`, `stock_picking_batch` | Native stock fulfillment and site batches, custody, handoff and reconciliation |
| `csa_portal` (optional) | `csa_distribution`, `portal` | Authenticated member views and policy-gated requests |

## Install in a development environment

Use a self-managed development host where you can add custom modules. See
[Odoo 19 source installation](https://www.odoo.com/documentation/19.0/administration/on_premise/source.html)
for the upstream server and database setup.

1. Start with a full Git checkout, an Odoo 19 Community development server,
   and a new disposable PostgreSQL database. Keep the standard Odoo add-on
   paths and add this checkout’s `addons/` directory to `addons_path`.
2. Restart your development server. Enable developer mode, choose
   **Apps → Update Apps List**, then clear the default **Apps** filter to find
   the modules by technical name (they are not marked as applications).
3. Install `csa_sale` and `csa_stock` to pull in the other three CSA backend
   modules through their declared dependencies. Install `csa_portal` only if
   you want member pages. To start with reads, leave all member policies unset.
4. Seed a test company’s season and drop sites, then its share plans and dated
   distributions. Enroll a test member through an authorized membership workflow,
   or link a test product to its plan via `csa_share_plan_id` and confirm a
   one-share sale line. Generate dated entitlements before evaluating allocation
   and stock fulfillment. Use supported model actions in your dev shell. The
   [enrollment fixtures](addons/csa_sale/tests/test_sale.py) show how to prepare
   the records; they are tests, not data loaded on installation.

**What is in the backend UI:** **CSA Operations → Distributions** shows existing
records. **Entitlements** has manager actions for recording and reversing eligible
dispositions. With `csa_stock`, managers can see **Fulfillments**, **Site Batches**
(including the loading summary) and **Dispatch Roster**; stock actions also
require the applicable native Inventory permissions. There are no dedicated CSA
setup screens for seasons, plans, sites, product-to-plan linking or member
policies, and the operator screens are not a full lifecycle wizard.

## Optional member portal

In a disposable environment, an administrator can set the server parameter
`csa_portal.company_id` to one existing test company ID. Use an active portal
user authorized for that company whose exact partner owns the test membership.
At `/my/csa`, the member can read their memberships, generated dates, site
names and bounded history. There is no household delegation, pickup-address
publication or generic access to CSA models. Viewing pages does not mutate CSA
records. An unset or invalid company scope exposes no CSA data.

To evaluate actions, set an explicit season business timezone and use the
`csa.member.action.policy.action_configure_member_policy` manager action to
configure a test distribution and its allowed share plan. See the
[member action fixtures](addons/csa_portal/tests/test_actions.py) for an example.
[ADR 0006](docs/adr/0006-exact-member-portal-cutoffs.md) describes the policy
and its limits. The portal accepts a skip or donation intent only for an
eligible member and an open, unfulfilled date before both its operational
lock and the applicable cutoff. Equality at the cutoff is too late. Missing or stale policy,
disabled actions, exhausted allowance and conflicting dispositions can prevent
a new effect.

The member receives a private receipt for acceptance or a valid business denial.
An identical retry by the same still-authorized member returns the original
receipt, not a new decision. Invalid or unauthorized submissions do not create
one. A skip is not a refund, credit or makeup. Donation intent does not donate
produce, move inventory or mark delivery. Installing the portal does not
configure a farm, approve real terms or enable a live policy.

## Repository verification

Run `./scripts/verify.sh` from a clean commit in a full checkout on a Linux
x86-64 development host with Bash, Python 3.11+ and Docker Compose v2, or with
native rootless Podman 4.3+ via `VERIFY_RUNTIME=podman`. It builds
an isolated Odoo 19 Community and PostgreSQL test environment. Use
`./scripts/verify.sh --static` for offline checks without Docker. A full pass
includes matching selected and executed native tests, browser success signals,
a five-module installation without the portal, a populated upgrade and
independent transaction checks. See [development verification](docs/development.md)
for requirements, CI scope, logs and teardown. This is synthetic test evidence,
not approval to deploy, use real member data or start a pilot.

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
