"""Real session forms/CSRF/browser tests, not shared-cursor concurrency claims."""
from datetime import date, datetime, timedelta, timezone
import json
import uuid
from unittest.mock import patch
from urllib.parse import urlencode

from lxml import html
from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import HttpCase


@tagged('post_install', '-at_install', 'csa_portal', 'csa_portal_http', 'csa_portal_browser')
class TestCsaPortalActions(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        cls.manager = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'SYNTHETIC HTTP action manager', 'login': 'csa-http-action-manager',
            'company_id': cls.env.company.id, 'company_ids': [Command.set(cls.env.company.ids)],
            'group_ids': [Command.set([cls.env.ref(k).id for k in ('base.group_user', 'csa_core.group_csa_manager', 'stock.group_stock_user')])],
        })
        cls.member = cls._user('csa-http-action-member')
        cls.peer = cls._user('csa-http-action-peer')
        cls.season = cls.env['csa.season'].create({'name': 'SYNTHETIC action season', 'date_start': date.today(), 'date_end': date.today() + timedelta(days=90), 'state': 'active'})
        cls.season.with_user(cls.manager).write({'member_business_tz': 'America/Chicago'})
        cls.site = cls.env['csa.drop.site'].create({'name': 'SYNTHETIC <script>window.csaInjected=1</script> site'})
        cls.plan = cls.env['csa.share.plan'].create({'name': 'SYNTHETIC HTTP share', 'season_id': cls.season.id, 'default_drop_site_id': cls.site.id})
        cls.distributions = cls.env['csa.distribution'].create([{'season_id': cls.season.id, 'distribution_date': date.today() + timedelta(days=i)} for i in (7, 14, 21)])
        cls.distributions.with_user(cls.manager).action_open()
        cls.memberships = cls.env['csa.membership'].create([{'partner_id': u.partner_id.id, 'share_plan_id': cls.plan.id} for u in (cls.member, cls.peer)])
        cls.memberships._generate_entitlements()
        cls.own = cls.memberships[0]
        cls.target = cls.own.entitlement_ids.sorted('id')[0]
        cls.other = cls.own.entitlement_ids.sorted('id')[1]
        cls.foreign = cls.memberships[1].entitlement_ids[0]
        cls.env['ir.config_parameter'].sudo().set_param('csa_portal.company_id', cls.env.company.id)

    @classmethod
    def _user(cls, login):
        return cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'SYNTHETIC ' + login, 'login': login, 'company_id': cls.env.company.id,
            'company_ids': [Command.set(cls.env.company.ids)],
            'group_ids': [Command.set([cls.env.ref('base.group_portal').id])],
        })

    def _clock(self, now=None):
        return patch.object(type(self.env['csa.member.action.policy']), '_utc_now', return_value=now or self.now)

    def _policy(self, distribution=None, **changes):
        values = dict(allowed_share_plan_ids=self.plan.ids, skip_enabled=True, donation_intent_enabled=True,
                      skip_cutoff_utc=self.now + timedelta(hours=1), donation_intent_cutoff_utc=self.now + timedelta(hours=1),
                      skip_limit=2, donation_intent_limit=2, manager_cutoff_mode='strict',
                      terms_version='SYNTHETIC no credits or physical donation; lifetime allowance', approval_reference='SYNTHETIC HTTP test only; no H1-H6 farm activation')
        values.update(changes)
        with self._clock():
            return self.env['csa.member.action.policy'].with_user(self.manager).action_configure_member_policy((distribution or self.target.distribution_id).id, values)

    def _login(self, user=None):
        self.authenticate((user or self.member).login, 'test-only-auth-patch')

    def _get(self, path, status=200):
        response = self.url_open(path, allow_redirects=False)
        self.assertEqual(response.status_code, status, response.text[:500])
        if status in (200, 400, 404):
            self.assertEqual(response.headers.get('Cache-Control'), 'private, no-store')
        return response

    def _form(self, target=None, action='skip'):
        response = self._get('/my/csa/entitlements/' + str((target or self.target).id))
        forms = html.fromstring(response.content).xpath("//form[@class='csa-disposition-form']")
        for form in forms:
            fields = dict(zip(form.xpath('.//input/@name'), form.xpath('.//input/@value')))
            if fields['action'] == action:
                return fields
        self.fail('Required action form unavailable')

    def _post(self, fields, target=None, status=303, query='', headers=None, framework_rejection=False):
        path = '/my/csa/entitlements/' + str((target or self.target).id) + '/disposition' + query
        body = fields if isinstance(fields, str) else urlencode(fields)
        response = self.url_open(path, data=body, headers=headers or {'Content-Type': 'application/x-www-form-urlencoded'}, method='POST', allow_redirects=False)
        self.assertEqual(response.status_code, status, response.text[:500])
        if status in (303, 400, 404, 409) and not framework_rejection:
            self.assertEqual(response.headers.get('Cache-Control'), 'private, no-store')
        return response

    def _execution_snapshot(self):
        self.env.flush_all()
        names = ('stock.picking', 'stock.move', 'stock.move.line', 'stock.quant', 'stock.lot', 'stock.picking.batch',
                 'csa.stock.fulfillment', 'csa.stock.custody.event', 'csa.allocation', 'csa.allocation.line',
                 'account.move', 'account.move.line', 'sale.order', 'sale.order.line')
        data = {}
        for name in names:
            model = self.env[name].sudo().with_context(active_test=False)
            fields = [key for key, field in model._fields.items() if field.store and key != 'display_name']
            data[name] = model.search([], order='id').read(fields)
        return json.dumps(data, default=str, sort_keys=True)

    def test_post_acceptance_receipt_replay_no_native_or_financial_effect(self):
        self._policy()
        self._login()
        with self._clock():
            fields = self._form()
            before = self._execution_snapshot()
            response = self._post(fields)
            location = response.headers['Location']
            page = self._get(location)
            self.assertIn('accepted', page.text)
            self.assertIn('Historical decision', page.text)
            self.assertNotIn('recorded_by_id', page.text)
            self.assertEqual(self._post(fields).headers['Location'], location)
            changed = dict(fields, action='donation_intent')
            self._post(changed, status=409)
            self.assertEqual(before, self._execution_snapshot())
        self.assertEqual(self.target.state, 'skipped')
        self.assertEqual(self.env['csa.member.request.receipt'].search_count([('entitlement_id', '=', self.target.id)]), 1)
        self.assertEqual(self.env['csa.entitlement.operator.event'].search_count([('entitlement_id', '=', self.target.id)]), 1)
        self.assertFalse(self.member.has_group('csa_core.group_csa_manager'))
        self.assertFalse(self.member.has_group('stock.group_stock_user'))

    def test_http_equal_after_stale_and_conflict_denials_are_receipts(self):
        policy = self._policy()
        self._login()
        with self._clock():
            original = self._form()
        for delta in (0, 1):
            fields = dict(original, request_id=str(uuid.uuid4()))
            with self._clock(policy.skip_cutoff_utc + timedelta(seconds=delta)):
                location = self._post(fields).headers['Location']
                self.assertIn('cutoff_reached', self._get(location).text)
        self._policy(skip_limit=1)
        with self._clock():
            stale = dict(original, request_id=str(uuid.uuid4()))
            self.assertIn('policy_stale', self._get(self._post(stale).headers['Location']).text)
            accepted = self._form(action='donation_intent')
            self._post(accepted)
            conflict = dict(accepted, request_id=str(uuid.uuid4()), action='skip')
            self.assertIn('conflicting_disposition', self._get(self._post(conflict).headers['Location']).text)
        self.assertEqual(self.target.state, 'donation_intent')

    def test_http_csrf_wrong_session_public_methods_json_and_injection(self):
        self._policy()
        self._login()
        with self._clock():
            fields = self._form()
            before = self.env['csa.member.request.receipt'].search_count([])
            for change in ({'actor_user_id': str(self.manager.id)}, {'company_id': '1'}, {'reason_code': 'farm_decision'}, {'context': '{}'}, {'decision_at_utc': '2000-01-01'}, {'request_id': fields['request_id'].upper()}, {'policy_revision': '01'}, {'action': 'reverse'}):
                self._post(dict(fields, **change), status=400)
            self._post(urlencode(fields) + '&action=skip', status=400)
            self._post(fields, query='?company_id=1', status=400)
            # Odoo rejects dispatcher-type mismatch before controller headers.
            self._post(json.dumps(fields), status=400, headers={'Content-Type': 'application/json'}, framework_rejection=True)
            for token in ('', 'invalid'):
                response = self.url_open('/my/csa/entitlements/' + str(self.target.id) + '/disposition', data=urlencode(dict(fields, csrf_token=token)), headers={'Content-Type': 'application/x-www-form-urlencoded'}, method='POST', allow_redirects=False)
                self.assertNotEqual(response.status_code, 303)
            self._login(self.peer)
            response = self.url_open('/my/csa/entitlements/' + str(self.target.id) + '/disposition', data=urlencode(fields), headers={'Content-Type': 'application/x-www-form-urlencoded'}, method='POST', allow_redirects=False)
            self.assertNotEqual(response.status_code, 303)
            self._login()
            for method in ('GET', 'HEAD', 'OPTIONS', 'PUT'):
                response = self.url_open('/my/csa/entitlements/' + str(self.target.id) + '/disposition', method=method, allow_redirects=False)
                self.assertNotEqual(response.status_code, 303)
            self.assertEqual(before, self.env['csa.member.request.receipt'].search_count([]))
            self.assertEqual(self.target.state, 'scheduled')
            self.authenticate(None, None)
            response = self.url_open('/my/csa/entitlements/' + str(self.target.id) + '/disposition', data=urlencode(fields), method='POST', allow_redirects=False)
            self.assertIn('/web/login', response.headers.get('Location', ''))
            self.assertEqual(before, self.env['csa.member.request.receipt'].search_count([]))

    def test_foreign_post_receipt_ownership_get_has_no_effect(self):
        self._policy()
        self._login()
        with self._clock():
            fields = self._form()
            missing = self._post(fields, target=self.env['csa.entitlement'].browse(2147483647), status=404)
            foreign = self._post(fields, target=self.foreign, status=404)
            self.assertEqual(missing.content, foreign.content)
            location = self._post(fields).headers['Location']
            before = self.env['csa.member.request.receipt'].search_count([])
            gates = self.season.member_gate_revision
            self._get(location)
            self._get(location)
            self.assertEqual(self.season.member_gate_revision, gates)
            self.assertEqual(before, self.env['csa.member.request.receipt'].search_count([]))
            self._login(self.peer)
            missing = self._get('/my/csa/receipts/' + str(uuid.uuid4()), 404)
            self.assertEqual(self._get(location, 404).content, missing.content)
            self._login()
            self.own.write({'partner_id': self.peer.partner_id.id})
            self._get(location, 404)

    def test_http_rollback_fault_returns_no_committed_success(self):
        self._policy()
        self._login()
        with self._clock():
            fields = self._form()
            with patch.object(type(self.env['csa.member.request.receipt']), '_append_decision', side_effect=RuntimeError('SYNTHETIC rollback fault')):
                response = self.url_open('/my/csa/entitlements/' + str(self.target.id) + '/disposition', data=urlencode(fields), method='POST', headers={'Content-Type': 'application/x-www-form-urlencoded'}, allow_redirects=False)
            self.assertEqual(response.status_code, 500)
            self.env.invalidate_all()
            self.assertEqual(self.target.state, 'scheduled')
            self.assertFalse(self.env['csa.member.request.receipt'].search([('entitlement_id', '=', self.target.id)]))
            self.assertFalse(self.env['csa.entitlement.operator.event'].search([('entitlement_id', '=', self.target.id)]))
            self._post(fields)

    def _decision_snapshot(self):
        self.env.flush_all()
        records = (self.season, self.own, self.target.distribution_id, self.target)
        values = [record.read()[0] for record in records]
        domain = [('entitlement_id', '=', self.target.id)]
        for model in ('csa.member.request.receipt', 'csa.entitlement.operator.event'):
            values.append(self.env[model].search(domain, order='id').read())
        values.append(self._execution_snapshot())
        return json.dumps(values, default=str, sort_keys=True)

    def _assert_http_controlled_rollback(self, action, error, status):
        self._policy()
        self._login()
        receipts = self.env['csa.member.request.receipt']
        original_append = type(receipts)._append_decision
        faults = []

        def fail_after_append(service, values):
            receipt = original_append(service, values)
            service.env.flush_all()
            # Prove the fault follows all writes, including receipt insertion.
            faults.append((receipt.result_state, receipt.operator_event_id.id,
                           receipt.entitlement_id.state, receipt.id))
            raise error('SYNTHETIC controlled fault after complete decision')

        with self._clock():
            fields = self._form(action=action)
            before = self._decision_snapshot()
            with patch.object(type(receipts), '_append_decision', fail_after_append):
                self._post(fields, status=status)
            self.env.invalidate_all()
            self.assertEqual(self._decision_snapshot(), before)
            result_state = 'skipped' if action == 'skip' else 'donation_intent'
            self.assertEqual(len(faults), 1)
            self.assertEqual(faults[0][0], result_state)
            self.assertEqual(faults[0][2], result_state)
            self.assertTrue(faults[0][1])
            self.assertTrue(faults[0][3])
            location = self._post(fields).headers['Location']
            receipt = receipts.search([('request_id', '=', fields['request_id'])])
            self.assertEqual(len(receipt), 1)
            self.assertEqual(receipt.outcome, 'accepted')
            self.assertEqual(receipt.result_state, result_state)
            self.assertEqual(self.target.state, result_state)
            self.assertEqual(receipt.actor_user_id, self.member)
            self.assertEqual(receipt.actor_partner_id, self.member.partner_id)
            self.assertEqual(receipt.decision_at_utc, self.now)
            self.assertEqual(receipt.operator_event_id.recorded_by_id, self.member)
            self.assertEqual(receipt.operator_event_id.recorded_at, self.now)
            recovered = self._decision_snapshot()
            self.assertEqual(self._post(fields).headers['Location'], location)
            self.env.invalidate_all()
            self.assertEqual(self._decision_snapshot(), recovered)

    def test_http_skip_validation_fault_atomic_recovery_replay(self):
        self._assert_http_controlled_rollback('skip', ValidationError, 400)

    def _set_synthetic_plan_season(self, season):
        # Test-owned retained corruption, not a supported identity-write API.
        # SQL intentionally leaves the membership's stored season unchanged.
        self.env.flush_all()
        self.env.cr.execute('UPDATE csa_share_plan SET season_id=%s WHERE id=%s', [season.id, self.plan.id])
        self.env.invalidate_all()

    def _assert_http_parent_season_coherence(self, action):
        policy = self._policy()
        alternate = self.env['csa.season'].create({
            'name': 'SYNTHETIC mismatched HTTP season', 'date_start': date.today(),
            'date_end': date.today() + timedelta(days=90), 'state': 'active',
        })
        self._login()
        with self._clock():
            fields = self._form(action=action)
            missing = self._post(fields, target=self.env['csa.entitlement'].browse(2147483647), status=404)
            self._set_synthetic_plan_season(alternate)
            self.assertNotEqual(self.own.season_id, self.plan.season_id)
            self.assertFalse(policy._valid_for(self.target))
            self.assertFalse(self.target._member_action_coherent((self.member.partner_id.id, self.env.company.id)))
            before = self._decision_snapshot()
            self.assertEqual(self._post(fields, status=404).content, missing.content)
            self.assertEqual(self._get('/my/csa/entitlements/' + str(self.target.id), 404).content, missing.content)
            self.env.invalidate_all()
            self.assertEqual(self._decision_snapshot(), before)
            self.assertFalse(self.env['csa.member.request.receipt'].search([('entitlement_id', '=', self.target.id)]))
            self.assertFalse(self.env['csa.entitlement.operator.event'].search([('entitlement_id', '=', self.target.id)]))

            self._set_synthetic_plan_season(self.season)
            self.assertTrue(policy._valid_for(self.target))
            location = self._post(fields).headers['Location']
            result = 'skipped' if action == 'skip' else 'donation_intent'
            self.assertEqual(self.target.state, result)
            self.assertEqual(self.env['csa.member.request.receipt'].search_count([('entitlement_id', '=', self.target.id)]), 1)
            self.assertEqual(self.env['csa.entitlement.operator.event'].search_count([('entitlement_id', '=', self.target.id)]), 1)
            self._get(location)

            self._set_synthetic_plan_season(alternate)
            before = self._decision_snapshot()
            self.assertEqual(self._post(fields, status=404).content, missing.content)
            self.assertEqual(self._post(dict(fields, request_id=str(uuid.uuid4())), status=404).content, missing.content)
            unknown_receipt = self._get('/my/csa/receipts/' + str(uuid.uuid4()), 404)
            self.assertEqual(self._get(location, 404).content, unknown_receipt.content)
            self.env.invalidate_all()
            self.assertEqual(self._decision_snapshot(), before)

            self._set_synthetic_plan_season(self.season)
            before = self._decision_snapshot()
            self.assertEqual(self._post(fields).headers['Location'], location)
            self._get(location)
            self.env.invalidate_all()
            self.assertEqual(self._decision_snapshot(), before)

    def test_http_skip_parent_season_coherence_submission_replay_receipt(self):
        self._assert_http_parent_season_coherence('skip')

    def test_http_donation_parent_season_coherence_submission_replay_receipt(self):
        self._assert_http_parent_season_coherence('donation_intent')

    def _assert_http_site_company_identity(self, action):
        self._policy()
        alternate = self.env['res.company'].create({'name': 'SYNTHETIC HTTP site identity farm'})
        self.manager.write({'company_ids': [Command.link(alternate.id)]})
        extra = self.env['csa.drop.site'].create([
            {'name': 'SYNTHETIC HTTP ' + role} for role in ('plan site', 'membership site', 'override site')
        ])
        self.plan.with_user(self.manager).write({'default_drop_site_id': extra[0].id})
        self.own.with_user(self.manager).write({'drop_site_id': extra[1].id})
        self.target.with_user(self.manager).action_set_drop_site_override(extra[2].id, 'SYNTHETIC test-only pickup override')
        sites = self.site | extra
        manager_sites = sites.with_user(self.manager).with_context(allowed_company_ids=[self.env.company.id, alternate.id])
        self._login()
        with self._clock():
            fields = self._form(action=action)
            before = self._decision_snapshot()
            site_before = sites.read()
            for site in manager_sites:
                with self.assertRaises(ValidationError), self.env.cr.savepoint():
                    site.write({'company_id': alternate.id, 'name': 'SYNTHETIC forbidden company retarget'})
            self.assertEqual(sites.read(), site_before)
            self.assertEqual(self._decision_snapshot(), before)
            location = self._post(fields).headers['Location']
            self.assertEqual(self.target.state, 'skipped' if action == 'skip' else 'donation_intent')
            self.assertEqual(self.env['csa.member.request.receipt'].search_count([('entitlement_id', '=', self.target.id)]), 1)
            self.assertEqual(self.env['csa.entitlement.operator.event'].search_count([('entitlement_id', '=', self.target.id)]), 1)
            accepted = self._decision_snapshot()
            for site in manager_sites:
                with self.assertRaises(ValidationError), self.env.cr.savepoint():
                    site.write({'company_id': alternate.id})
            self.assertEqual(self._post(fields).headers['Location'], location)
            self._get(location)
            self.assertEqual(self._decision_snapshot(), accepted)

            # An unsupported test-owned retained corruption still denies both
            # replay and receipt lookup. Each distinct authorization site is
            # exercised; there is no production repair or bypass endpoint.
            missing = self._post(fields, target=self.env['csa.entitlement'].browse(2147483647), status=404)
            missing_receipt = self._get('/my/csa/receipts/' + str(uuid.uuid4()), 404)
            for site in sites:
                self.env.flush_all()
                self.env.cr.execute('UPDATE csa_drop_site SET company_id=%s WHERE id=%s', [alternate.id, site.id])
                self.env.invalidate_all()
                corrupt = self._decision_snapshot()
                self.assertEqual(self._post(fields, status=404).content, missing.content)
                self.assertEqual(self._post(dict(fields, request_id=str(uuid.uuid4())), status=404).content, missing.content)
                self.assertEqual(self._get(location, 404).content, missing_receipt.content)
                self.env.invalidate_all()
                self.assertEqual(self._decision_snapshot(), corrupt)
                self.env.cr.execute('UPDATE csa_drop_site SET company_id=%s WHERE id=%s', [self.env.company.id, site.id])
                self.env.invalidate_all()
            self.assertEqual(self._post(fields).headers['Location'], location)
            self._get(location)
            self.assertEqual(self._decision_snapshot(), accepted)

    def test_http_skip_site_company_identity_rejection_replay_receipt(self):
        self._assert_http_site_company_identity('skip')

    def test_http_donation_site_company_identity_rejection_replay_receipt(self):
        self._assert_http_site_company_identity('donation_intent')

    def test_http_skip_access_fault_atomic_recovery_replay(self):
        self._assert_http_controlled_rollback('skip', AccessError, 404)

    def test_http_donation_validation_fault_atomic_recovery_replay(self):
        self._assert_http_controlled_rollback('donation_intent', ValidationError, 400)

    def test_http_donation_access_fault_atomic_recovery_replay(self):
        self._assert_http_controlled_rollback('donation_intent', AccessError, 404)

    def test_member_browser_confirm_receipt_exact_retry_and_late(self):
        policy = self._policy()
        self._policy(self.other.distribution_id)
        self._login()
        with self._clock():
            form = self._form()
        with self._clock(policy.skip_cutoff_utc):
            late = self._post(dict(form, request_id=str(uuid.uuid4()))).headers['Location']
        code = '''
(async () => {
    const root = document.querySelector('#csa-confirmation');
    if (!root || !root.textContent.includes('not physical donation') || window.csaInjected) throw Error('unsafe confirmation');
    const form = root.querySelector('form');
    const endpoint = form.getAttribute('action');
    const payload = new URLSearchParams(new FormData(form));
    const first = await fetch(endpoint, {method:'POST', body:payload});
    if (!first.ok || !(await first.text()).includes('accepted')) throw Error('no accepted receipt');
    const retry = await fetch(endpoint, {method:'POST', body:payload});
    if (!retry.ok || retry.url !== first.url) throw Error('retry changed receipt');
    const historical = await fetch(LATE_URL);
    if (!(await historical.text()).includes('cutoff_reached')) throw Error('late denial absent');
    const current = await fetch(endpoint.replace('/disposition',''));
    if ((await current.text()).includes('class="csa-disposition-form"')) throw Error('terminal form visible');
    console.log('CSA_ACTION_BROWSER_OK');
    console.log('test successful');
})().catch(e => { console.error(e); });
'''.replace('LATE_URL', json.dumps(late))
        with self._clock():
            self.browser_js('/my/csa/entitlements/' + str(self.other.id), code, login=self.member.login, ready='!!document.querySelector("#csa-confirmation")', timeout=90, success_signal='CSA_ACTION_BROWSER_OK')
        self.assertEqual(self.other.state, 'skipped')

    def test_native_allocation_eligibility_and_stock_fulfillment_close(self):
        self._policy()
        self._login()
        allocation = self.env['csa.allocation'].create({'distribution_id': self.target.distribution_id.id})
        before = allocation._eligible_entitlements()
        with self._clock():
            self._post(self._form())
        self.assertEqual(set(allocation._eligible_entitlements().ids), set((before - self.target).ids))
        self.assertFalse(allocation.line_ids)
        second = self.env['csa.membership'].create({'partner_id': self.member.partner_id.id, 'share_plan_id': self.plan.id})
        second._generate_entitlements()
        eligible = second.entitlement_ids.filtered(lambda e: e.distribution_id == self.target.distribution_id)
        product = self.env['product.template'].create({'name': 'SYNTHETIC action produce', 'is_storable': True, 'tracking': 'lot'}).product_variant_id
        lot = self.env['stock.lot'].create({'name': 'SYNTHETIC action lot', 'product_id': product.id, 'company_id': self.env.company.id})
        availability = self.env['csa.harvest.availability.line'].create({'allocation_id': allocation.id, 'product_id': product.id,
            'lot_id': lot.id, 'quantity': 100, 'product_uom_id': product.uom_id.id})
        line = self.env['csa.allocation.line'].create({'allocation_id': allocation.id, 'availability_line_id': availability.id,
            'share_plan_id': self.plan.id, 'quantity': 1, 'product_uom_id': product.uom_id.id})
        self.target.distribution_id.with_user(self.manager).action_lock_members()
        allocation.with_user(self.manager).action_propose()
        allocation.with_user(self.manager).action_approve()
        line_snapshot = line.read()[0]
        allocation.with_user(self.manager).action_generate_stock_fulfillment()
        self.assertFalse(self.env['csa.stock.fulfillment'].search([('entitlement_id', '=', self.target.id)]))
        self.assertTrue(self.env['csa.stock.fulfillment'].search([('entitlement_id', '=', eligible.id)]))
        self.assertEqual(line.read()[0], line_snapshot)
        # Test-only corrupt open-state fixture proves fulfillment itself closes
        # eligibility and configuration, not merely an already hidden button.
        self.target.distribution_id._write_authorized({'state': 'open', 'member_locked_by_id': False, 'member_locked_at': False})
        with self._clock():
            fields = dict(action='skip', request_id=str(uuid.uuid4()), policy_revision='1')
            self._login()
            fields['csrf_token'] = self._csrf_token()
            receipt_page = self._get(self._post(fields, target=eligible).headers['Location'])
            self.assertIn('operationally_closed', receipt_page.text)

    def _csrf_token(self):
        # Native session token can be obtained from an actionable unrelated date.
        self._policy(self.other.distribution_id)
        return self._form(self.other)['csrf_token']
