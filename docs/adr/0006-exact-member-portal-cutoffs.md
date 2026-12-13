# ADR 0006: Exact-member portal, explicit cutoffs and immutable receipts

Status: Accepted for the Odoo 19 development alpha. This decision does not
approve a farm policy, deployment or handling of real member data.

## Context

Members need to see their own dated commitments and, where the farm explicitly
allows it, request a change before preparation locks. Farms differ in which
actions they offer, their deadlines and what they promise. The software must
not infer those decisions or treat a member request as an inventory transaction.

## Decision

### Keep portal authority narrow

`csa_portal` is optional. It adapts native Odoo portal pages and forms;
`csa_distribution` owns policies, request receipts and the shared write gate
whether or not the portal is installed. See the [module map](../../README.md#modules).

The adapter serves active authenticated portal users, not public or internal
users. Before elevation it resolves the original user, exact partner and one
server-configured company (`csa_portal.company_id`) authorized for that user.
Changing that single parameter changes the scope for all members of this Odoo
database, not just the current user. Exact-partner ownership and company
authorization still apply to each request. The membership, plan, season,
distribution and sites must agree. A drop site cannot change companies; create
a distinct site for a different company rather than retargeting history.
No company selection from the request, household or commercial-partner
inheritance, bearer tokens or generic CSA model access is granted. The adapter
uses scoped searches and returns only allowlisted scalar values. Foreign and
missing records get the same unavailable response.

Reads display generated commitments, not all theoretical pickup dates. Draft
commitments are tentative; cancelled and terminal records remain own history.
Site display is name only. Pagination bounds what can be returned, not what is
retained. The ownership and company filters and parent-coherence checks apply
before pagination limits. Reads do not change CSA records. Controlled
personalized responses are private and not cached.

### Separate local dates, policy and operational closure

Only skip and donation intent are available. A CSA manager sets an explicit
IANA timezone on the season and configures a policy for a dated distribution
and its allowed plans through the authorized model action. The zone cannot
change once a policy references it. Store a separate UTC instant, to
seconds, for each enabled action and display its dated local cutoff with zone
and offset. A distribution business date is not a cutoff. Do not infer timezones
or recurring deadlines. Reject nonexistent local times and require an explicit
choice for ambiguous times during daylight-saving transitions.

A new request must use the current immutable policy revision. Each enabled
action has a positive allowance for the membership across its season; past
accepted staff actions count, and reversal does not restore allowance. Absent
or invalid policy denies member changes. Revisions can narrow terms of
eligibility, not widen plans, extend an enabled deadline or allowance, or
reopen a closed or disabled window. No policy edits after lock or fulfillment.

At decision time on the server, after serialization, the clock must be strictly
before the cutoff; equality is too late. Active season, membership and plan,
an open distribution and a scheduled or ready entitlement are required.
Lock evidence, cancellation, existing fulfillment or a prior disposition can
close an otherwise timely request. A displayed button is not a reservation.
Manager actions on legacy dates without a policy retain their existing pre-lock
rules. On governed dates, new manager dispositions also follow the strict
policy. Linked manager reversal is subject to its time and operational guards but
does not require unused allowance. Retry eligible staff dispositions and
reversals with the same evidence; conflicting retries are refused. There is
no late staff override or member reversal endpoint.

### Preserve the decision and its effects

Use a CSRF-protected session form. An accepted request changes only dated
entitlement disposition and the associated evidence, not already approved
allocation or native stock, custody, sales or accounting records. Only the
existing authorized handoff can mark delivery. A legitimate own business
refusal can record a denied receipt without any disposition; malformed,
unauthorized or foreign attempts do not get a target-linked receipt.

Receipts are immutable and recheck the original actor, partner, company and
current ownership on lookup. Retrying the same request identity and payload
returns the original accepted or denied decision, even if the window has since
closed. Reusing the identity with a changed payload conflicts. A busy response
is not a decision; retry the identical request. If a response is lost, use the
own receipt or an identical retry before assuming an outcome. Reversal does not
rewrite or reapply the recorded decision.

The shared gate serializes competing writes across memberships within a season,
including policy, lock, allocation and CSA fulfillment changes. This trades
write throughput within a season for consistent authorization, allowance and
closure decisions. A unique receipt alone cannot serialize eligibility;
request-only locks cannot protect against staff or stock writers.

Persist the receipt and accepted effects atomically. A controlled error rolls
back the submission before returning; a serialization failure uses native
whole-transaction retry, not a local retry or manual commit. Reinspect private
ORM query and locking contracts when upgrading Odoo.

## Consequences

Installation and upgrades do not activate a policy or invent historical receipts.
Before real use, explicitly approve the company and covered plans, zone and dated
cutoffs, whether to offer each action and on what quota/terms, strict staff
cutoffs and no reopening, and member guidance and retention. No decisions are
inferred. Skip means no makeup, credit or refund; donation intent is not physical
donation, tax evidence or delivery. No site changes, delegation, notifications or
member-driven financial or stock remedies are implied.

See [what a green check means](../development.md#what-a-green-check-means).
