# Cycle 4 read-only portal security surface

> Historical Cycle 4 evidence. For the current command, prerequisites and
> resource lifecycle, see [development verification](../development.md).

This increment targets Odoo 19 Community 19.0-20260908 and is Odoo-compatible,
not OCA-conformant. It preserves the original five addon dependency lists and
LGPL-3 licenses. `csa_portal` depends only on `csa_distribution, portal` and
remains optional. ADR 0006 is authoritative; no policy, receipt or action schema
is introduced, and H1–H6 real farm activation decisions remain unset.

## Member boundary

Routes are tokenless authenticated GETs: `/my/csa`, its fixed page route,
`/my/csa/memberships/<id>` and `/my/csa/entitlements/<id>`. Explicit GET methods,
CSRF enabled and readonly routing are defense in depth, not the no-effect proof.
The member adapter rejects public, inactive and internal users. Staff retain the
backend. No ACL/group implication is added for CSA, stock, roster, event or wizard
models. Generic CRUD/search/export/read_group/related/private RPC remains denied.

The projection resolves original UID/exact partner and stored company_ids before
any CSA elevation. The only farm selector is the existing server parameter
`csa_portal.company_id`, a positive canonical decimal existing authorized company
ID; this implementation does not set it on customer databases. Missing/invalid
scope exposes no CSA data. Request/company/domain/order/partner/UID/timezone/token
fields are not selectors; unknown/duplicate query keys reject. Minimal server
context replaces caller context before fixed exact-owner/company sudo searches.
Every related company and membership/distribution season is validated before
scalar names are projected. Foreign and nonexistent IDs use identical generic
404 bodies and private,no-store headers. Malformed references reject with 400.

No elevated recordset is sent to QWeb. Membership and entitlement dictionaries
contain exactly ADR allowlisted scalar keys, with action_availability unavailable.
Fixed reference paths carry local IDs as locators, not credentials. Site output
is its name only. No contact/address/host, peer/roster, sale/native stock link,
actor, audit note, token, financial information, chatter or attachment is exposed.
Native portal home/layout/breadcrumbs/docs-entry/pager templates are reused;
CSA counts are rendered server-side, never added to the native JSON counter hook.
Personalized home and all controlled CSA success/error responses are no-store.

## Calendar and windows

Only generated entitlements are shown. Upcoming means today-or-later active
membership, non-cancelled/non-completed distribution and scheduled/ready state.
An optional stock domain hook excludes genuine missed-custody observations from
upcoming and projects only their truthful outcome label. The stock-only inverse
One2many is internal, adds no table/stock writes or portal access grant, and uses
Odoo 19 Domain any semantics rather than building an unbounded missed-ID list.
Without stock, the base hook depends on no stock model. Delivered comes only from
retained entitlement truth, never native picking state inference. Draft dates
are tentative; cancellation, terminal memberships and dispositions are read-only
history. Donation intent explicitly does not assert physical donation/delivery.
No invented pickup windows, support directory or addresses are added.

Page size 20; canonical positive page 1–1000; filters upcoming/history only.
Membership order is start_date/id descending; entitlement date/id ascending for
upcoming, descending for history. Each search returns at most 20,001 fully
coherent exact-owned records, including one sentinel for the 20,000-record
technical window. Owner, company, optional override and parent-season predicates
all apply BEFORE the SQL limit; invalid candidates cannot consume that window
or prove additional authorized history. Detail uses the same coherent predicate
without the upcoming/history filter.
Counts explicitly describe that window, not a global total or retention rule.
Additional records trigger assistance wording, never deletion. An empty requested
page stays empty rather than returning a clamped page's records; native pager
links may offer existing pages. Membership and global calendar pagers on the
landing page share its page locator but have separately labeled window counts.
Membership detail filters calendar to that authorized membership; its pager uses
fixed detail query URLs, never token/bearer record pagers.

The two parent-season equalities cannot be expressed as ordinary value domains.
The narrow private search helper augments the native Odoo lazy `_search` Query
with fixed column-to-column comparisons, using Many2one `join`, `_field_to_sql`
and `odoo.tools.SQL`. `browse(query)` is the installed native search execution
path. No caller supplies fields, SQL, joins, models or order; fixed server domains
still own authorization. Field SQL carries native `to_flush` metadata, including
pending related recomputations. There is no raw cursor/transaction operation,
unbounded Python scan, denormalized writable coherence flag or added schema.
Bounded means bounded returned/materialized rows and constant-size query shape,
not constant PostgreSQL work independent of data size; indexes remain native.

This is an upgrade-sensitive, justified SQL-expression exception, not a broad
ORM override. Inspected exact image source: Odoo 19.0-20260908, image
`sha256:93f584ba0686ef3536dcd2363b348a6c86eb5f840a677a7b64a9edf3053b7e55`;
`orm/models.py` SHA256 `68b2f57f19dbff2d0a54fc0e0ac14446233cf5b254499fe2004c642cd6e09d6d`,
`orm/fields_relational.py` `6f54d00c2619c96296f88a0201bc387f562d8cb1f4305e2f2ef2931d65246eb6`,
`tools/query.py` `df1d0fb75c94ec0cda3e93df62fcd869aaa7756ba87d03902dfdd3edc610fe31`.
Reinspect these private contracts on framework upgrades. Remove this helper
when a supported native field-equality domain can express the same predicate;
do not replace it with post-limit filtering or a wider raw candidate cap.

## Verification and recovery

Canonical mapping advances to readonly: preparation plus READ-01–12. It maps
actual imported named post-install HttpCase/browser methods and fail-closed
command/harness evidence. Chrome/websocket tests require a member-business success
signal in addition to native result/discovery equality and zero failures/skips.
Assertions cover exact owner/relatives/company, forged context/config, pages,
CRUD/RPC/image boundaries, owner transfer/login revocation, hostile DOM text,
cache headers and complete stored CSA/native/token snapshots around reads.
Native stock fixtures exercise real allocation/reservation/custody/missed/handoff,
not a fabricated delivered state. Completed membership has no baseline public
completion service; its retained-value display fixture explicitly uses the
private lifecycle write seam and claims no completion workflow.

The bound/sentinel regression runs the production algorithm at a reduced private
test constant, alongside explicit production 20/1000/20000 assertions; it is not
a 20,001-row load/performance benchmark. Native regressions include an invalid
same-owner prefix followed by valid suffix in BOTH sort directions, coherent
controls, below/equal/above-window totals, global and membership pagination,
truthful sentinel and empty pages, rejected old detail IDs, no read delta, and
pending parent retarget/restore without explicit fixture flush. Framework session/auth writes are outside
the CSA/native/token snapshot and are not claimed absent. Native HttpCase patched
credentials prove non-admin session behavior, not production password/MFA.

Use the reviewed runtime contract in `docs/operations/cycle-4-runtime.md` and the
canonical `./scripts/verify.sh` and `./scripts/verify_stack.sh` entrypoints. Fresh
six, separate original five and genuine baseline-five fixture to candidate update
are distinct phases. Only the approved isolated project may start/stop. Retain
all databases/volumes/logs; no legacy rebind/restart, cleanup, publication, target
advance, customer enablement or production/customer outcome is authorized.
Independent native same-card exact-SHA Gilfoyle review remains required before
the existing action child is released.
