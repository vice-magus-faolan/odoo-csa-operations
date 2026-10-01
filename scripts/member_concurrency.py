"""Real independent REPEATABLE READ transactions, synthetic retained fixtures only.

Executed by canonical Odoo shell in its own fresh DB. Test-owned setup commits
are explicit; production services retain framework transaction ownership.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
import threading
import uuid
from unittest.mock import patch

from odoo import Command, api
from odoo.exceptions import AccessError, LockError
from odoo.service.model import retrying
from odoo.service import model as service_model
from psycopg2.errors import SerializationFailure

registry = env.registry
now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
results = []


def setup(label, limit=2):
    company = env.company
    manager = env['res.users'].with_context(no_reset_password=True).create({
        'name': 'SYNTHETIC concurrency ' + label, 'login': 'csa-conc-manager-' + label,
        'company_id': company.id, 'company_ids': [Command.set(company.ids)],
        'group_ids': [Command.set([env.ref(key).id for key in ('base.group_user', 'csa_core.group_csa_manager', 'stock.group_stock_user')])],
    })
    member = env['res.users'].with_context(no_reset_password=True).create({
        'name': 'SYNTHETIC concurrency member ' + label, 'login': 'csa-conc-member-' + label,
        'company_id': company.id, 'company_ids': [Command.set(company.ids)],
        'group_ids': [Command.set([env.ref('base.group_portal').id])],
    })
    season = env['csa.season'].create({'name': 'SYNTHETIC ' + label, 'date_start': date.today(), 'date_end': date.today() + timedelta(days=90), 'state': 'active'})
    season.with_user(manager).write({'member_business_tz': 'America/Chicago'})
    site = env['csa.drop.site'].create({'name': 'SYNTHETIC ' + label})
    plan = env['csa.share.plan'].create({'name': 'SYNTHETIC ' + label, 'season_id': season.id, 'default_drop_site_id': site.id})
    distributions = env['csa.distribution'].create([{'season_id': season.id, 'distribution_date': date.today() + timedelta(days=n)} for n in (7, 14)])
    distributions.with_user(manager).action_open()
    membership = env['csa.membership'].create({'partner_id': member.partner_id.id, 'share_plan_id': plan.id})
    membership._generate_entitlements()
    values = dict(allowed_share_plan_ids=plan.ids, skip_enabled=True, donation_intent_enabled=True,
                  skip_cutoff_utc=now + timedelta(hours=1), donation_intent_cutoff_utc=now + timedelta(hours=1),
                  skip_limit=limit, donation_intent_limit=limit, manager_cutoff_mode='strict',
                  terms_version='SYNTHETIC lifetime allowance; no financial/physical promise', approval_reference='SYNTHETIC concurrency fixture, no farm activation')
    for distribution in distributions:
        env['csa.member.action.policy'].with_user(manager).action_configure_member_policy(distribution.id, values)
    env['ir.config_parameter'].sudo().set_param('csa_portal.company_id', company.id)
    target_ids = membership.entitlement_ids.sorted('distribution_date').ids
    fixture = dict(label=label, manager=manager.id, member=member.id, season=season.id,
                   membership=membership.id, distributions=distributions.ids, targets=target_ids,
                   plan=plan.id, company=company.id, values=values, key=str(uuid.uuid4()))
    env.cr.commit()  # TEST-OWNED persisted fixture, never business code.
    return fixture


def context(fixture):
    return {'allowed_company_ids': [fixture['company']], 'lang': 'en_US'}


def submit(e, fixture, action='skip', target_index=0, key=None):
    return e['csa.entitlement']._submit_member_disposition(fixture['targets'][target_index], action, key or fixture['key'], 1)


def scoped_cursor(fixture, uid):
    cr = registry.cursor()
    return cr, api.Environment(cr, uid, context(fixture))


def evidence(fixture):
    with registry.cursor() as cr:
        e = api.Environment(cr, fixture['manager'], context(fixture))
        receipts = e['csa.member.request.receipt'].search([('membership_id', '=', fixture['membership'])])
        events = e['csa.entitlement.operator.event'].search([('entitlement_id.membership_id', '=', fixture['membership']), ('event_type', 'in', ['skip_accepted', 'donation_intent_accepted'])])
        return {'receipts': len(receipts), 'accepted': len(receipts.filtered(lambda r: r.outcome == 'accepted')),
                'events': len(events), 'states': e['csa.entitlement'].browse(fixture['targets']).mapped('state')}


def held_request(fixture, action, target_index, key, ready, release):
    with registry.cursor() as cr:
        e = api.Environment(cr, fixture['member'], context(fixture))
        def operation():
            reference = submit(e, fixture, action, target_index, key)
            ready.set()
            if not release.wait(30):
                raise RuntimeError('Concurrency release barrier timed out')
            return reference
        return retrying(operation, e)


def parallel_request_case(label, competitor, limit=2):
    fixture = setup(label, limit)
    ready, release = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(held_request, fixture, 'skip', 0, fixture['key'], ready, release)
        assert ready.wait(30), 'Request barrier timed out'
        cr, e = scoped_cursor(fixture, fixture['member'])
        try:
            try:
                competitor(e, fixture)
            except LockError:
                pass
            else:
                raise AssertionError('Native competing request must report no-effect busy')
        finally:
            cr.rollback()  # test-owned rival transaction, no production rollback.
            cr.close()
            release.set()
        reference = first.result(timeout=30)
    return fixture, reference


# CONC-01/02/04/06: genuine uncommitted holder, native busy, then replay/lock.
f, reference = parallel_request_case('duplicate', lambda e, f: submit(e, f))
with registry.cursor() as cr:
    e = api.Environment(cr, f['member'], context(f))
    revisions = e['csa.season'].sudo().browse(f['season']).member_gate_revision
    assert retrying(lambda: submit(e, f), e) == reference
    assert e['csa.season'].sudo().browse(f['season']).member_gate_revision == revisions
with registry.cursor() as cr:
    e = api.Environment(cr, f['manager'], context(f))
    def lock_after():
        e['csa.distribution'].browse(f['distributions'][0]).action_lock_members()
        return e['csa.entitlement'].search_count([('distribution_id', '=', f['distributions'][0]), ('state', 'in', ['scheduled', 'ready'])])
    assert retrying(lock_after, e) == 0, 'Lock snapshot excluded no accepted request'
assert evidence(f) == {'receipts': 1, 'accepted': 1, 'events': 1, 'states': ['skipped', 'scheduled']}
results.append({'case': 'request_first_duplicate_busy_replay_lock_snapshot', 'passed': True, **evidence(f)})

f, _ = parallel_request_case('memberlock', lambda e, f: e['csa.distribution'].with_user(f['manager']).browse(f['distributions'][0]).action_lock_members())
with registry.cursor() as cr:
    e = api.Environment(cr, f['manager'], context(f))
    retrying(lambda: e['csa.distribution'].browse(f['distributions'][0]).action_lock_members(), e)
    assert e['csa.entitlement'].search_count([('distribution_id', '=', f['distributions'][0]), ('state', 'in', ['scheduled', 'ready'])]) == 0
results.append({'case': 'request_first_parallel_member_lock_busy_then_snapshot', 'passed': True, **evidence(f)})

f, _ = parallel_request_case('conflict', lambda e, f: submit(e, f, action='donation_intent', key=str(uuid.uuid4())))
with registry.cursor() as cr:
    e = api.Environment(cr, f['member'], context(f))
    ref = retrying(lambda: submit(e, f, action='donation_intent', key=str(uuid.uuid4())), e)
    assert e['csa.member.request.receipt'].sudo().search([('receipt_reference', '=', ref)]).denial_code == 'conflicting_disposition'
assert evidence(f)['events'] == 1
results.append({'case': 'conflicting_parallel_dispositions', 'passed': True, **evidence(f)})

f, _ = parallel_request_case('quota', lambda e, f: submit(e, f, target_index=1, key=str(uuid.uuid4())), limit=1)
with registry.cursor() as cr:
    e = api.Environment(cr, f['member'], context(f))
    ref = retrying(lambda: submit(e, f, target_index=1, key=str(uuid.uuid4())), e)
    assert e['csa.member.request.receipt'].sudo().search([('receipt_reference', '=', ref)]).denial_code == 'quota_exhausted'
assert evidence(f)['accepted'] == 1
results.append({'case': 'parallel_different_date_membership_quota', 'passed': True, **evidence(f)})


def stale_case(label, writer, expected):
    fixture = setup(label)
    stale_cr, stale = scoped_cursor(fixture, fixture['member'])
    attempts = []
    # Establish a real RR snapshot before the separate writer commits.
    stale_cr.execute('SHOW transaction_isolation')  # TEST harness inspection only.
    assert stale_cr.fetchone()[0] == 'repeatable read'
    stale['csa.entitlement']._member_action_target(fixture['targets'][0], stale['csa.entitlement']._member_action_scope())
    ready, committed = threading.Event(), threading.Event()
    ready.set()
    def change():
        assert ready.wait(30)
        try:
            with registry.cursor() as cr:
                e = api.Environment(cr, fixture['manager'], context(fixture))
                retrying(lambda: writer(e, fixture), e)
        finally:
            committed.set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(change)
        try:
            assert committed.wait(30), 'Writer commit barrier timed out'
            future.result(timeout=30)
        except Exception:
            stale_cr.close()
            raise
    def operation():
        attempts.append(1)
        if label == 'cutoff_crosses_retry':
            with patch.object(type(stale['csa.member.action.policy']), '_utc_now', return_value=now + timedelta(hours=1)):
                return submit(stale, fixture)
        return submit(stale, fixture)
    try:
        if expected == 'foreign':
            try:
                retrying(operation, stale)
            except AccessError:
                pass
            else:
                raise AssertionError('Ownership-change-first allowed a receipt')
        else:
            ref = retrying(operation, stale)
            receipt = stale['csa.member.request.receipt'].sudo().search([('receipt_reference', '=', ref)])
            assert receipt.denial_code == expected, (label, receipt.denial_code)
        assert len(attempts) >= 2, 'Stale snapshot did not retry the full request'
    finally:
        stale_cr.close()
    assert evidence(fixture)['accepted'] == 0
    results.append({'case': label, 'passed': True, 'whole_request_attempts': len(attempts), **evidence(fixture)})


stale_case('lock_first_stale_RR', lambda e, f: e['csa.distribution'].browse(f['distributions'][0]).action_lock_members(), 'operationally_closed')
stale_case('membership_cancel_first', lambda e, f: e['csa.membership'].browse(f['membership']).action_cancel(), 'operationally_closed')
stale_case('distribution_cancel_first', lambda e, f: e['csa.distribution'].browse(f['distributions'][0]).action_cancel(), 'operationally_closed')
stale_case('ownership_change_first', lambda e, f: e['csa.membership'].browse(f['membership']).write({'partner_id': e.user.partner_id.id}), 'foreign')
stale_case('policy_edit_first', lambda e, f: e['csa.member.action.policy'].action_configure_member_policy(f['distributions'][0], dict(f['values'], skip_limit=1)), 'policy_stale')


def native_generation(e, fixture):
    distribution = e['csa.distribution'].browse(fixture['distributions'][0])
    distribution.action_lock_members()
    # Test-owned catalog fixture, not a product-create grant to the CSA manager.
    product = e['product.template'].sudo().create({'name': 'SYNTHETIC concurrency produce', 'is_storable': True, 'tracking': 'lot'}).product_variant_id
    lot = e['stock.lot'].sudo().create({'name': 'SYNTHETIC concurrency lot', 'product_id': product.id, 'company_id': fixture['company']})
    allocation = e['csa.allocation'].create({'distribution_id': distribution.id})
    availability = e['csa.harvest.availability.line'].create({'allocation_id': allocation.id, 'product_id': product.id,
        'lot_id': lot.id, 'quantity': 100, 'product_uom_id': product.uom_id.id})
    e['csa.allocation.line'].create({'allocation_id': allocation.id, 'availability_line_id': availability.id,
        'share_plan_id': fixture['plan'], 'quantity': 1, 'product_uom_id': product.uom_id.id})
    allocation.action_propose()
    allocation.action_approve()
    allocation.action_generate_stock_fulfillment()
    assert e['csa.stock.fulfillment'].search_count([('entitlement_id', '=', fixture['targets'][0])]) == 1


stale_case('native_fulfillment_first', native_generation, 'operationally_closed')

# Generation uses the same season gate and cannot duplicate the dated identity
# or carry forward an old eligible count while a member request commits.
f = setup('generation')
cr, stale = scoped_cursor(f, f['manager'])
stale['csa.entitlement'].search_count([('membership_id', '=', f['membership'])])
with registry.cursor() as other_cr:
    other = api.Environment(other_cr, f['member'], context(f))
    retrying(lambda: submit(other, f), other)
attempts = []
def generate_again():
    attempts.append(1)
    stale['csa.membership'].browse(f['membership'])._generate_entitlements()
    return stale['csa.entitlement'].search_count([('distribution_id', '=', f['distributions'][0]), ('state', 'in', ['scheduled', 'ready'])])
assert retrying(generate_again, stale) == 0
assert len(attempts) >= 2
assert stale['csa.entitlement'].search_count([('membership_id', '=', f['membership'])]) == 2
cr.close()
results.append({'case': 'generation_stale_eligible_count', 'passed': True, 'whole_request_attempts': len(attempts), **evidence(f)})

# Clock crosses during native stale-snapshot retry; resampling is private test
# clock injection, never a caller/context authority or mocked lock.
stale_case('cutoff_crosses_retry', lambda e, f: e['csa.membership'].browse(f['membership']).write({'drop_site_id': e['csa.membership'].browse(f['membership']).drop_site_id.id}), 'cutoff_reached')

# Atomic fault rolls back a whole independent request; unknown/lost response is
# only resolved by committed receipt lookup, not an assumed browser click.
f = setup('fault')
with registry.cursor() as cr:
    e = api.Environment(cr, f['member'], context(f))
    try:
        with patch.object(type(e['csa.member.request.receipt']), '_append_decision', side_effect=RuntimeError('SYNTHETIC post-event fault')):
            retrying(lambda: submit(e, f), e)
    except RuntimeError:
        cr.rollback()  # TEST-owned failed framework request transaction.
    else:
        raise AssertionError('Fault was not exercised')
assert evidence(f) == {'receipts': 0, 'accepted': 0, 'events': 0, 'states': ['scheduled', 'scheduled']}
results.append({'case': 'independent_transaction_fault_rollback', 'passed': True, **evidence(f)})

f = setup('exhaustion')
with registry.cursor() as cr:
    e = api.Environment(cr, f['member'], context(f))
    attempts = []
    def consistently_stale():
        attempts.append(1)
        e['csa.entitlement']._member_action_target(f['targets'][0], e['csa.entitlement']._member_action_scope())
        with registry.cursor() as writer_cr:
            writer = api.Environment(writer_cr, f['manager'], context(f))
            membership = writer['csa.membership'].browse(f['membership'])
            retrying(lambda: membership.write({'drop_site_id': membership.drop_site_id.id}), writer)
        return submit(e, f)
    try:
        retrying(consistently_stale, e)
    except SerializationFailure:
        cr.rollback()
    else:
        raise AssertionError('Retry exhaustion was reported as success')
    assert len(attempts) == service_model.MAX_TRIES_ON_CONCURRENCY_FAILURE
assert evidence(f)['accepted'] == 0
results.append({'case': 'native_whole_request_retry_exhaustion_no_success', 'passed': True, 'attempts': len(attempts), **evidence(f)})

print('CSA_CONCURRENCY_JSON=' + json.dumps({'passed': True, 'independent_cursors': True,
    'native_locks_not_mocked': True, 'framework_retrying': True, 'cases': results}, sort_keys=True))
