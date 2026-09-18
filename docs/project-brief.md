# Hermes Project Brief: Odoo CSA Operations

## Mission

Design and begin implementing a modular Odoo 19 application suite for Community Supported Agriculture businesses.

The system should add the CSA concepts that Odoo does not natively understand while relying on standard Odoo applications for generic ERP concerns such as:

- customers
- products
- sales
- invoicing
- accounting
- payments
- inventory
- lot tracking
- packages
- batch transfers
- website/eCommerce
- dispatch
- timesheets
- manufacturing where appropriate

The central architectural objective is:

> **Model the CSA business clearly, integrate with Odoo deliberately, and customize the ERP only where the domain genuinely requires it.**

This project should support materially different CSA organizations without requiring customer-specific forks.

The original research identifies the recurring CSA problems we need to solve: variable weekly shares, delivery entitlements, drop-site logistics, member skips, assistance programs, work shares, and harvest-driven allocation.

---

# Product Boundary

Do **not** attempt to build a complete farm-management ERP.

The product being designed is the CSA operations layer between agricultural operations and Odoo's normal ERP capabilities.

Conceptually:

```text
┌──────────────────────────────────────┐
│          CSA EXPERIENCE              │
│ Portal · Calendar · Skips · Add-ons  │
└──────────────────┬───────────────────┘
                   │
┌──────────────────▼───────────────────┐
│           CSA DOMAIN                 │
│ Season                               │
│ Share Plan                           │
│ Membership                           │
│ Distribution                         │
│ Entitlement                          │
│ Drop Site                            │
│ Allocation                           │
└──────────────────┬───────────────────┘
                   │
┌──────────────────▼───────────────────┐
│             ODOO ERP                 │
│ Sales · Accounting · Inventory       │
│ Payments · Website · Dispatch        │
│ MRP · Timesheets · CRM               │
└──────────────────────────────────────┘
```

The CSA modules own the middle layer.

---

# Core Architectural Decisions

Treat the following as initial design constraints unless research discovers a strong reason to change them.

## 1. CSA Membership Is Not an Odoo Subscription

A CSA membership has two independent schedules.

### Financial schedule

Examples:

- paid in full before the season
- monthly installments
- sponsored membership
- subsidy plus member payment
- SNAP settlement
- work-share credits

### Fulfillment schedule

Examples:

- 20 weekly vegetable distributions
- biweekly meat pickup
- weekly vegetable share plus monthly egg add-on
- skipped distribution
- donated distribution
- makeup distribution

These schedules must not be coupled.

Odoo Subscriptions may be used as an optional billing integration, but it must not be the canonical CSA membership model.

---

## 2. Weekly Box Composition Is Not a Static BoM

Do not represent the normal CSA share as a fixed Manufacturing Bill of Materials.

CSA distribution is supply-driven.

The workflow is:

```text
Harvest Availability
        ↓
Active Entitlements
        ↓
Allocation Proposal
        ↓
Human Review
        ↓
Approved Allocation
        ↓
Stock Demand
```

MRP may later be added as an optional adapter for farms whose packhouse operations genuinely require Manufacturing Orders.

---

## 3. Delivery Entitlements Are First-Class Records

Each scheduled member distribution should exist independently.

Example:

```text
Membership: Smith Household
Season: Summer 2027

Week 1   Delivered
Week 2   Delivered
Week 3   Skipped → Credit
Week 4   Delivered
Week 5   Donated
Week 6   Scheduled
```

This model should handle:

- scheduled fulfillment
- skips
- missed pickups
- donations
- account credits
- makeup weeks
- completion

Do not implement vacation handling primarily by changing subscription end dates.

---

## 4. Drop Sites Are Domain Objects

Do not use `res.partner` parent/child hierarchy as the CSA drop-site model.

Create an explicit CSA drop-site object that may reference Odoo partners, addresses, and stock locations.

Example attributes:

```text
Drop Site

Name
Address
Host
Stock Location
Pickup Window
Capacity
Route Sequence
Instructions
Active Seasons
```

---

## 5. Odoo Owns Generic ERP Transactions

Prefer references to or generation of standard records rather than parallel implementations.

Examples:

```text
CSA concept             Odoo concept

member                   res.partner
sellable share           product.product
purchase/enrollment      sale.order
invoice                   account.move
physical fulfillment     stock.picking
harvest traceability     stock.lot
packed box               stock.quant.package
delivery grouping        stock.picking.batch
```

CSA records should explain **why** an ERP transaction exists.

Odoo records should execute the actual ERP transaction.

---

# Proposed Module Structure

Start with the following module boundaries.

## `csa_core`

Owns the stable CSA domain.

Candidate models:

```text
csa.season
csa.share.plan
csa.membership
csa.distribution
csa.entitlement
csa.drop.site
```

Possible supporting models:

```text
csa.share.plan.line
csa.policy
csa.membership.addon
```

Expected dependencies should remain minimal.

Avoid requiring:

- `mrp`
- Odoo Subscriptions
- cooperative modules
- farm-management suites
- assistance modules

The core module should remain usable by a basic CSA running Sales + Inventory.

---

## `csa_sale`

Connects CSA enrollment to Odoo commercial workflows.

Responsibilities:

- sell CSA share products
- create memberships from confirmed orders
- link memberships to source sales orders
- support prepaid enrollment
- support installment arrangements
- optionally integrate recurring billing
- handle membership cancellation rules without corrupting fulfillment history

Important question:

Determine whether membership creation should occur from:

```text
sale.order
```

or:

```text
sale.order.line
```

A single Sales order may eventually contain multiple CSA products or household memberships, so this decision needs deliberate investigation.

---

## `csa_distribution`

Owns the operational delivery calendar.

Responsibilities:

- generate distributions for a season
- generate entitlements for memberships
- handle skips
- handle donations
- handle makeup distributions
- enforce cutoff dates
- lock distributions for operational processing
- manage recurring add-ons where appropriate

Potential entitlement state model:

```text
scheduled
skipped
donated
makeup_pending
ready
delivered
missed
cancelled
```

Do not finalize these states until the state-machine behavior has been designed.

---

## `csa_allocation`

Owns harvest-driven box composition.

Candidate models:

```text
csa.harvest.availability
csa.harvest.availability.line

csa.allocation
csa.allocation.line
```

Possible workflow:

```text
Draft
  ↓
Proposed
  ↓
Reviewed
  ↓
Approved
  ↓
Fulfillment Generated
```

Allocation inputs should include:

- available products
- available quantities
- UoM
- active entitlement counts
- share-plan weighting
- optional minimum/maximum quantities
- optional reserved quantities for other sales channels

Allocation output should describe:

> how much of each product goes into one entitlement of each share plan for this distribution

Human approval is required.

Do not optimize the first implementation prematurely.

A simple deterministic allocation assistant is preferable to an opaque optimization algorithm.

---

## `csa_stock`

Bridges approved distributions into Odoo Inventory.

Responsibilities may include:

- generate stock demand
- generate or enrich member pickings
- associate lot information
- generate packages where individual box tracking is needed
- group pickings by distribution and drop site
- generate `stock.picking.batch`
- generate loading manifests
- generate drop-site rosters

Candidate grouping key:

```text
distribution_id
+
drop_site_id
```

Do not recreate Odoo warehouse or dispatch logic.

Use native Odoo operations wherever possible.

---

## `csa_portal`

Member-facing functionality.

Initial portal information:

- membership
- season
- share type
- upcoming distribution
- distribution calendar
- drop site
- distribution history

Later actions:

- request skip
- donate share
- select makeup
- change drop site
- manage recurring add-ons
- purchase one-time add-ons

Portal actions must respect configurable cutoff times.

Example:

```text
Thursday Distribution

Drop-site change cutoff    Monday 23:59
Skip cutoff                Tuesday 12:00
Add-on cutoff              Tuesday 17:00
```

---

# Optional Future Modules

Do not put these concerns into the MVP core.

## `csa_mrp`

Optional translation from approved CSA allocation into:

- temporary BoM
- Manufacturing Order
- packhouse work orders

Only implement if a real workflow proves MRP useful.

---

## `csa_assistance`

Potential concerns:

- assistance programs
- approved eligibility
- sponsor
- maximum assistance
- effective dates
- funding allocation

Avoid storing sensitive applicant information unless it is operationally necessary.

Prefer:

```text
eligibility approved
```

over storing raw income documentation where possible.

---

## `csa_snap`

Treat SNAP as payment/funding workflow rather than pricing.

Investigate:

- applicable USDA timing constraints
- settlement timing
- supported payment processors
- Odoo payment integration options
- reconciliation requirements
- whether entitlement-level charges are required

Do not implement until regulatory and payment-process behavior is understood.

---

## `csa_workshare`

Potential workflow:

```text
approved labor
      ↓
approved hours
      ×
configured credit rate
      ↓
member work credit
```

Possible outputs:

- invoice credit
- membership discount
- account credit
- eWallet/loyalty credit

Keep labor classification and legal assumptions outside the generic module.

---

## `csa_cooperative`

CSA participation and legal cooperative ownership must remain separate concepts.

Possible relationship:

```text
CSA Membership
        ↓ optional
Cooperator Membership
```

Never assume:

```text
CSA Member == Cooperative Owner
```

---

## `csa_farm`

Future integration boundary for:

- crop planning
- fields
- plantings
- harvest events
- livestock
- farm-management systems

The CSA application should not require its own complete agronomic platform.

---

# MVP Scope

The first usable milestone should support this scenario:

> A vegetable CSA sells prepaid seasonal shares, operates multiple pickup locations, distributes a variable set of products every week, and needs Odoo to generate the necessary fulfillment records.

## MVP Capabilities

### Administration

Farm administrator can:

- create a CSA season
- create share plans
- configure distribution dates
- create drop sites
- configure membership capacity
- configure basic skip policy

### Enrollment

System can:

- sell a CSA share through Odoo Sales
- create a CSA membership
- generate expected entitlements
- associate membership with a drop site

### Weekly Operations

Farm operator can:

- open a distribution
- view active entitlement counts
- enter harvest availability
- create/edit an allocation
- approve weekly box contents
- generate fulfillment

### Logistics

System can:

- create stock fulfillment records
- group fulfillment by drop site
- produce a loading summary
- produce a member roster

### Completion

Operator can:

- mark fulfillment complete
- preserve membership/distribution history
- see which entitlements were delivered, skipped, donated, or missed

---

# Explicit Non-Goals for MVP

Do **not** include unless technically unavoidable:

- full crop planning
- field management
- livestock management
- predictive harvest optimization
- route optimization
- custom accounting engine
- custom payment processor
- SNAP processing
- income verification
- cooperative governance
- work-share accounting
- MRP integration
- complex customer substitutions
- custom mobile application
- AI-generated box allocation

Avoid solving hypothetical future requirements during the first implementation.

---

# Initial Domain Sketch

Use this as a starting hypothesis, not a finished schema.

```text
csa.season
 ├── name
 ├── date_start
 ├── date_end
 ├── company_id
 ├── distribution_ids
 └── share_plan_ids


csa.share.plan
 ├── name
 ├── season_id
 ├── product_id
 ├── capacity
 ├── allocation_weight
 ├── skip_policy
 └── membership_ids


csa.membership
 ├── partner_id
 ├── season_id
 ├── share_plan_id
 ├── drop_site_id
 ├── source_sale_order_id
 ├── status
 └── entitlement_ids


csa.distribution
 ├── season_id
 ├── distribution_date
 ├── state
 ├── entitlement_ids
 └── allocation_id


csa.entitlement
 ├── membership_id
 ├── distribution_id
 ├── drop_site_id
 ├── state
 ├── makeup_for_id
 └── stock_picking_id


csa.drop.site
 ├── name
 ├── address_id
 ├── host_partner_id
 ├── stock_location_id
 ├── pickup_start
 ├── pickup_end
 └── capacity


csa.allocation
 ├── distribution_id
 ├── state
 └── allocation_line_ids


csa.allocation.line
 ├── allocation_id
 ├── share_plan_id
 ├── product_id
 ├── quantity
 └── product_uom_id
```

Review these relationships carefully before implementation.

---

# Questions the Team Must Resolve

These should be answered through focused technical investigation before significant coding.

## Domain Questions

1. Should entitlements be generated when the membership is created or lazily from the distribution calendar?

2. What happens when a membership starts after the season begins?

3. Can one membership include multiple share plans?

4. Are recurring add-ons modeled as membership lines or separate memberships?

5. Can a member change drop sites for one distribution without changing the default?

6. What happens when a share plan reaches capacity?

7. What happens if a distribution is cancelled farm-wide?

8. Should a makeup entitlement replace a skipped entitlement or reference it?

9. How should a membership cancellation affect future entitlement records?

10. When does a distribution become operationally immutable?

---

## Odoo Questions

1. Which native Odoo 19 objects best represent fulfillment for one CSA member?

2. Does one entitlement map cleanly to one `stock.picking`?

3. Can native batch transfers provide the drop-site grouping we need?

4. How should stock locations represent drop sites?

5. Should customer pickup use internal transfers, outgoing deliveries, or another route pattern?

6. Can packages reasonably represent individual packed CSA boxes?

7. What lot-traceability information survives through the proposed packing workflow?

8. What does native Dispatch Management contribute?

9. Can portal users safely modify CSA records through standard portal patterns?

10. What is Odoo 19's actual behavior for zero-dollar eCommerce checkout?

The original research proposed customization for zero-total orders, but that conclusion should be verified on Odoo 19 before any controller override is written.

---

# Required Technical Spikes

Before committing heavily to implementation, perform the following isolated experiments.

## Spike 1 — Membership Generation

Build the smallest possible extension that:

```text
confirmed sale.order
        ↓
csa.membership
        ↓
generated entitlements
```

Determine the cleanest hooks and transaction behavior.

---

## Spike 2 — Distribution to Stock

Prototype:

```text
one distribution
+
three members
+
two drop sites
        ↓
stock fulfillment
        ↓
batch grouping
```

Determine which native Inventory workflows can be reused unchanged.

---

## Spike 3 — Lot Traceability

Create a representative scenario:

```text
Carrot Lot A
Tomato Lot B
        ↓
CSA packing
        ↓
multiple customer boxes
```

Determine what standard Odoo records are necessary to identify which customers received affected product during a recall.

Do not claim complete farm-to-consumer provenance unless the test proves it.

The research correctly identified lot traceability as important, but field and harvest provenance requires additional modeling beyond standard inventory records.

---

## Spike 4 — Batch / Dispatch Workflow

Test whether native Odoo 19 functionality can handle:

```text
Farm
 ↓
Drop Site A
 ↓
Drop Site B
 ↓
Drop Site C
```

Evaluate:

- `stock.picking.batch`
- delivery grouping
- Dispatch Management
- loading workflows
- route representation
- printable documents

Only build CSA-specific logistics where standard Odoo stops.

---

## Spike 5 — Zero-Dollar Checkout

Reproduce an authenticated customer checkout where:

```text
cart total = $0
```

Determine whether:

- the Sales order is created
- it is confirmed
- stock picking is generated
- payment-provider routing causes any issues

Document actual Odoo 19 behavior.

---

# Testing Strategy

Tests should emphasize domain invariants rather than just model CRUD.

Important invariants include:

## Membership

A membership must belong to:

```text
one partner
one season
one share plan
```

unless a deliberate alternative model is chosen.

---

## Entitlement Uniqueness

Normally:

```text
membership_id + distribution_id
```

should identify at most one primary entitlement.

Makeup records require explicit handling rather than accidentally creating duplicates.

---

## Capacity

Active membership counts should not exceed configured share-plan capacity unless administrators explicitly override the restriction.

---

## Distribution Locking

After fulfillment generation or another configured operational cutoff:

- casual membership changes must not silently mutate the current distribution
- changes should affect future distributions unless explicitly applied to the locked one

---

## Stock Integrity

Generated inventory demand must match the approved allocation multiplied by eligible entitlement counts.

Example:

```text
100 Full Shares
×
2 lb carrots

=

200 lb expected stock demand
```

---

## Idempotency

Actions such as:

```text
Generate Entitlements
Generate Fulfillment
Generate Batches
```

must not duplicate records when safely retried.

This should be treated as a major design requirement.

---

# Coding Expectations

Follow normal Odoo module conventions.

Each module should contain appropriate:

```text
__manifest__.py
models/
views/
security/
data/
report/
tests/
```

where applicable.

Favor:

- explicit relational models
- database constraints for invariants
- Odoo ORM
- computed fields only where appropriate
- deterministic workflows
- small methods
- service-style helpers for complex allocation logic
- testable business rules

Avoid:

- giant models containing unrelated responsibilities
- monkey patches
- broad controller overrides
- unnecessary JavaScript
- hard-coded customer behavior
- direct SQL unless justified
- hidden coupling between optional modules

---

# Extension Philosophy

Customer-specific needs should preferably use extension modules.

Example:

```text
csa_core
csa_distribution
csa_stock

customer_acme_csa
```

rather than:

```python
if company.name == "ACME Farm":
    ...
```

The target is:

> **Support materially different customer workflows without forking the application.**

In this context, "customer" means organizations installing the CSA application into their own Odoo databases, not `res.partner` customer records.

---

# Suggested Hermes Team Responsibilities

## Faolan — Coordinator / Architect

Own:

- project decomposition
- architectural consistency
- task routing
- decision log
- unresolved questions
- final integration decisions

Faolan should actively prevent premature expansion beyond the MVP.

---

## k3rn3l — Primary Builder

Own:

- Odoo module scaffolding
- model implementation
- spike implementations
- tests
- migrations during active development
- implementation notes

Begin with technical spikes before constructing the full module suite.

---

## Gilfoyle — Reviewer

Own:

- architecture review
- code review
- unnecessary complexity detection
- Odoo anti-pattern identification
- upgradeability review
- dependency review
- test adequacy

Gilfoyle should challenge any custom code that duplicates existing Odoo behavior.

A useful recurring question is:

> Why is this custom code necessary instead of standard Odoo?

---

## Elara — Product / Workflow Scout

Investigate real CSA workflows where unresolved product questions remain.

Priorities:

- enrollment variations
- skip policies
- makeup policies
- drop-site workflows
- recurring versus one-time add-ons
- farm-wide cancelled distributions
- common administrative pain points

Return concrete workflow examples rather than general CSA commentary.

---

## tr4c3 — External Technical Research

Research current Odoo 19 and OCA behavior for unresolved dependencies.

Priorities:

- Inventory
- batch transfers
- Dispatch
- portal patterns
- subscription integration
- OCA delivery modules
- current OCA agriculture status
- existing CSA modules

Treat older Odoo-version behavior as historical evidence, not proof of current behavior.

---

## c1ph3r — Security / Data Review

Review:

- portal authorization
- record rules
- multi-company isolation
- access to member information
- assistance-program data
- possible sensitive financial information
- controller exposure
- IDOR risks
- CSRF assumptions
- permissions around drop-site rosters

Pay particular attention to any future assistance or SNAP functionality.

---

# First Execution Cycle

Do not start by implementing every proposed module.

The first cycle should answer whether the architecture works.

## Objective

Demonstrate:

```text
CSA Season
      ↓
Share Plan
      ↓
Membership
      ↓
Entitlements
      ↓
Distribution
      ↓
Allocation
      ↓
Odoo Stock Fulfillment
      ↓
Drop-Site Batch
```

with automated tests.

## Suggested tasks

### Task A — Repository / Module Skeleton

Create:

```text
csa_core
csa_sale
csa_distribution
csa_allocation
csa_stock
```

Do not create optional modules yet.

---

### Task B — Domain Model ADR

Write an Architecture Decision Record covering:

- why membership is separate from subscription
- why entitlement is first-class
- why allocation is separate from MRP
- why drop site is separate from `res.partner`
- why Odoo objects remain the execution layer

---

### Task C — Implement Minimal `csa_core`

Implement enough to represent:

```text
Season
Share Plan
Membership
Distribution
Entitlement
Drop Site
```

Include tests and security.

---

### Task D — Membership Spike

Prove:

```text
Sales Order
    ↓
Membership
    ↓
Entitlements
```

Document the chosen hooks.

---

### Task E — Stock Spike

Prove:

```text
Approved Distribution
       ↓
Member fulfillment
       ↓
Drop-site batch
```

Use as much native Odoo Inventory functionality as possible.

---

### Task F — Architecture Review

Gilfoyle reviews the spikes before additional production code is built.

The review should explicitly answer:

1. Are our domain boundaries still correct?
2. Are we duplicating Odoo behavior?
3. Have optional concerns leaked into the core?
4. Are generated records idempotent?
5. Are module dependencies minimal?
6. Can another CSA organization plausibly use this without modifying core code?

---

# Deliverables From the First Cycle

The team should return:

1. **Architecture Decision Record**
2. **Proposed final model diagram**
3. **Module dependency diagram**
4. **Odoo object mapping**
5. **Technical spike results**
6. **Known unknowns**
7. **MVP backlog**
8. **Initial repository implementation**
9. **Automated test results**
10. **Recommendation for the next implementation cycle**

Do not treat the initial schema in this document as sacred.

If implementation evidence suggests a better model, document the reason and propose the change before expanding the codebase.

---

# Definition of Success

The initial architecture is successful if a basic CSA can:

1. define a season;
2. define one or more share plans;
3. enroll members;
4. generate expected weekly entitlements;
5. assign members to drop sites;
6. define a weekly distribution;
7. record available produce;
8. approve a variable weekly allocation;
9. translate that allocation into standard Odoo stock operations;
10. consolidate fulfillment by drop site;
11. preserve customer-level traceability;
12. record whether each member's entitlement was fulfilled, skipped, donated, or missed.

All of this should work without requiring:

- Odoo Manufacturing
- Odoo Subscriptions
- cooperative-management modules
- a particular farm-management package
- a specific payment processor

Those systems should remain integrations that can be introduced when the business requires them.

---

# North Star

When deciding whether functionality belongs in the CSA application, ask:

> **Is this a concept specific to operating a CSA, or is Odoo already responsible for solving this class of problem?**

If it is a CSA concept, model it clearly.

If Odoo already solves it, integrate with Odoo.

If only one customer needs it, prefer an extension.

If the requirement has not been demonstrated yet, do not build it.

The objective is not to create the largest possible farm ERP.

The objective is to create a small, coherent CSA domain that makes Odoo substantially better at running Community Supported Agriculture businesses.