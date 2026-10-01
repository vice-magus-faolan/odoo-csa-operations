"""Policy/time/audit tests run with and without the optional portal/stock."""
from datetime import datetime, timedelta, timezone
import uuid
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from ..models.csa_member_policy import cutoff_display, local_cutoff, utc_seconds
from ..models.csa_member_request import MemberPayloadConflict, canonical_uuid


@tagged('post_install', '-at_install', 'csa_distribution', 'csa_member_actions')
class TestCsaMemberActions(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        cls.company = cls.env.company
        cls.manager = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'SYNTHETIC action manager', 'login': 'csa-action-manager',
            'company_id': cls.company.id, 'company_ids': [Command.set(cls.company.ids)],
            'group_ids': [Command.set([cls.env.ref('base.group_user').id, cls.env.ref('csa_core.group_csa_manager').id])],
        })
        stock_user = cls.env.ref('stock.group_stock_user', raise_if_not_found=False)
        if stock_user:
            cls.manager.write({'group_ids': [Command.link(stock_user.id)]})
        cls.member = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'SYNTHETIC action member', 'login': 'csa-action-member',
            'company_id': cls.company.id, 'company_ids': [Command.set(cls.company.ids)],
            'group_ids': [Command.set([cls.env.ref('base.group_portal').id])],
        })
        cls.season = cls.env['csa.season'].create({
            'name': 'SYNTHETIC strict policy season', 'date_start': cls.now.date(),
            'date_end': cls.now.date() + timedelta(days=100), 'state': 'active',
        })
        cls.season.with_user(cls.manager).write({'member_business_tz': 'America/Chicago'})
        cls.site = cls.env['csa.drop.site'].create({'name': 'SYNTHETIC action site'})
        cls.plan = cls.env['csa.share.plan'].create({'name': 'SYNTHETIC plan', 'season_id': cls.season.id, 'default_drop_site_id': cls.site.id})
        cls.dates = cls.env['csa.distribution'].create([{'season_id': cls.season.id, 'distribution_date': cls.now.date() + timedelta(days=i)} for i in (7, 14, 21)])
        cls.dates.with_user(cls.manager).action_open()
        cls.membership = cls.env['csa.membership'].create({'partner_id': cls.member.partner_id.id, 'share_plan_id': cls.plan.id})
        cls.membership._generate_entitlements()
        cls.target = cls.membership.entitlement_ids.sorted('id')[0]
        cls.env['ir.config_parameter'].sudo().set_param('csa_portal.company_id', cls.company.id)

    def _clock(self, value=None):
        return patch.object(type(self.env['csa.member.action.policy']), '_utc_now', return_value=value or self.now)

    def _values(self, **changes):
        values = dict(allowed_share_plan_ids=self.plan.ids, skip_enabled=True, donation_intent_enabled=True,
                      skip_cutoff_utc=self.now + timedelta(hours=1), donation_intent_cutoff_utc=self.now + timedelta(hours=1),
                      skip_limit=2, donation_intent_limit=2, manager_cutoff_mode='strict',
                      terms_version='SYNTHETIC lifetime quota; no refund, credit, makeup or physical donation',
                      approval_reference='SYNTHETIC isolated test only, H1-H6 unset')
        values.update(changes)
        return values

    def _policy(self, distribution=None, **changes):
        with self._clock():
            return self.env['csa.member.action.policy'].with_user(self.manager).action_configure_member_policy((distribution or self.target.distribution_id).id, self._values(**changes))

    def _submit(self, action='skip', request_id=None, revision=1, target=None):
        reference = self.env['csa.entitlement'].with_user(self.member)._submit_member_disposition((target or self.target).id, action, request_id or str(uuid.uuid4()), revision)
        return self.env['csa.member.request.receipt'].sudo().search([('receipt_reference', '=', reference)])

    def test_cutoff_before_equality_after_and_immutable_actor(self):
        policy = self._policy()
        with self._clock(policy.skip_cutoff_utc - timedelta(seconds=1)):
            receipt = self._submit()
        self.assertEqual(receipt.outcome, 'accepted')
        self.assertEqual(self.target.state, 'skipped')
        self.assertEqual(receipt.actor_user_id, self.member)
        self.assertEqual(receipt.actor_partner_id, self.member.partner_id)
        self.assertEqual(receipt.operator_event_id.recorded_by_id, self.member)
        self.assertEqual(receipt.operator_event_id.recorded_at, receipt.decision_at_utc)
        self.assertEqual(receipt.operator_event_id.channel, 'member_portal')
        for seconds, target in zip((0, 1), (self.membership.entitlement_ids - self.target).sorted('id')):
            self._policy(target.distribution_id)
            with self._clock(policy.skip_cutoff_utc + timedelta(seconds=seconds)):
                denial = self._submit(target=target)
            self.assertEqual(denial.denial_code, 'cutoff_reached')
            self.assertEqual(target.state, 'scheduled')
        for record in (receipt, receipt.operator_event_id, policy):
            with self.assertRaises(AccessError):
                record.sudo().write({'company_id': self.company.id})
            with self.assertRaises(AccessError):
                record.sudo().unlink()
            with self.assertRaises(AccessError):
                record.sudo().copy()

    def test_timezone_dst_gap_fold_and_strict_utc(self):
        examples = [
            ('2026-09-29 18:00:00', 'America/Chicago', '2026-09-29 23:00:00'),
            ('2026-11-03 18:00:00', 'America/Chicago', '2026-11-04 00:00:00'),
            ('2026-11-03 18:00:00', 'America/Phoenix', '2026-11-04 01:00:00'),
        ]
        for local, zone, expected in examples:
            self.assertEqual(local_cutoff(local, zone), utc_seconds(expected))
            self.assertIn(zone, cutoff_display(utc_seconds(expected), zone)[0])
        with self.assertRaises(ValidationError):
            local_cutoff('2026-03-08 02:30:00', 'America/Chicago')
        with self.assertRaises(ValidationError):
            local_cutoff('2026-11-01 01:30:00', 'America/Chicago')
        for fold, utc in ((0, '2026-11-01 06:30:00'), (1, '2026-11-01 07:30:00')):
            self.assertEqual(local_cutoff('2026-11-01 01:30:00', 'America/Chicago', fold), utc_seconds(utc))
        with self.assertRaises(ValidationError):
            local_cutoff('2026-09-29 18:00:00', 'Invalid/Zone')
        for value in ('2026-9-29 18:00:00', '2026-09-29T18:00:00Z', self.now.replace(tzinfo=timezone.utc), self.now.replace(microsecond=1)):
            with self.assertRaises(ValidationError):
                utc_seconds(value)
        # A business date remains unchanged; deadline is explicit, not a shifted midnight.
        policy = self._policy()
        self.assertEqual(self.target.distribution_date, self.dates[0].distribution_date)
        self.assertEqual(policy.skip_cutoff_utc, self.now + timedelta(hours=1))

    def test_missing_disabled_stale_policy_and_narrowing(self):
        with self._clock():
            missing = self._submit()
        self.assertEqual(missing.denial_code, 'policy_unavailable')
        self.assertFalse(missing.policy_id)
        self.assertFalse(missing.cutoff_utc)
        policy = self._policy()
        replacement = self._policy(skip_enabled=False, skip_limit=1)
        self.assertEqual(replacement.revision, 2)
        with self._clock():
            self.assertEqual(self._submit(revision=1).denial_code, 'policy_stale')
            self.assertEqual(self._submit(revision=2).denial_code, 'action_disabled')
        self.assertEqual(policy.skip_limit, 2)
        for changes in ({'skip_enabled': True}, {'donation_intent_cutoff_utc': self.now + timedelta(hours=2)}, {'skip_limit': 0, 'donation_intent_limit': 0}, {'manager_cutoff_mode': 'late'}, {'terms_version': ''}, {'approval_reference': ''}, {'allowed_share_plan_ids': []}):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self._policy(**changes)
        with self.assertRaises(ValidationError):
            self.season.with_user(self.manager).write({'member_business_tz': 'America/Phoenix'})
        with self.assertRaises(AccessError):
            self.env['csa.member.action.policy'].with_user(self.member).action_configure_member_policy(self.target.distribution_id.id, self._values())

    def test_identical_and_conflicting_replay_across_lock_cancellation(self):
        policy = self._policy()
        key = str(uuid.uuid4())
        with self._clock():
            receipt = self._submit(request_id=key)
        before = (self.season.member_gate_revision, self.membership.member_gate_revision, self.target.distribution_id.member_gate_revision)
        with self._clock(policy.skip_cutoff_utc + timedelta(days=1)):
            self.assertEqual(self._submit(request_id=key), receipt)
        self.assertEqual(before, (self.season.member_gate_revision, self.membership.member_gate_revision, self.target.distribution_id.member_gate_revision))
        self.target.distribution_id.with_user(self.manager).action_lock_members()
        self.target.distribution_id.with_user(self.manager).action_cancel()
        with self._clock():
            self.assertEqual(self._submit(request_id=key), receipt)
            with self.assertRaises(MemberPayloadConflict):
                self._submit(action='donation_intent', request_id=key)
            with self.assertRaises(MemberPayloadConflict):
                self._submit(request_id=key, revision=2)
            other = (self.membership.entitlement_ids - self.target)[0]
            with self.assertRaises(MemberPayloadConflict):
                self._submit(request_id=key, target=other)
        self.assertEqual(self.env['csa.entitlement.operator.event'].search_count([('entitlement_id', '=', self.target.id)]), 1)
        denied_key = str(uuid.uuid4())
        with self._clock():
            denied = self._submit(request_id=denied_key)
            gates = self.season.member_gate_revision
            self.assertEqual(self._submit(request_id=denied_key), denied)
            self.assertEqual(self.season.member_gate_revision, gates)

    def test_operational_and_terminal_state_matrix(self):
        self._policy()
        with self._clock():
            self.target.distribution_id.with_user(self.manager).action_lock_members()
            for step, state in ((None, 'member_locked'), ('action_freeze_operations', 'operations_locked'), ('action_start', 'in_progress'), ('action_complete', 'completed')):
                if step:
                    if 'csa.stock.fulfillment' in self.env.registry and step in {'action_start', 'action_complete'}:
                        # Retained-state denial fixture only. Native dispatch/handoff
                        # prerequisites are separately exercised by stock tests.
                        self.target.distribution_id._write_authorized({'state': state})
                    else:
                        getattr(self.target.distribution_id.with_user(self.manager), step)()
                denial = self._submit()
                self.assertEqual(denial.denial_code, 'operationally_closed')
                self.assertEqual(self.target.state, 'scheduled')
            # Cancellation of a different date is exercised through the business action.
            other = (self.membership.entitlement_ids - self.target)[0]
            self._policy(other.distribution_id)
            other.distribution_id.with_user(self.manager).action_cancel()
            self.assertEqual(self._submit(target=other).denial_code, 'operationally_closed')

    def test_inactive_membership_season_draft_and_lock_evidence(self):
        self._policy()
        cases = [('season', {'state': 'closed'}), ('membership', {'state': 'cancelled'}),
                 ('distribution', {'state': 'draft'}), ('distribution', {'member_locked_at': self.now}),
                 ('entitlement', {'state': 'delivered'})]
        for kind, values in cases:
            with self.cr.savepoint():
                record = {'season': self.season, 'membership': self.membership, 'distribution': self.target.distribution_id, 'entitlement': self.target}[kind]
                if kind == 'season':
                    record.write(values)
                else:
                    record._write_authorized(values)
                with self._clock():
                    self.assertEqual(self._submit().denial_code, 'operationally_closed')
                # Restore via explicit test-only seam, no business reset API.
                original = {'season': {'state': 'active'}, 'membership': {'state': 'active'},
                            'distribution': {'state': 'open', 'member_locked_at': False}, 'entitlement': {'state': 'scheduled'}}[kind]
                record.write(original) if kind == 'season' else record._write_authorized(original)

    def test_quota_legacy_backend_history_reversal_not_refunded(self):
        self.target.with_user(self.manager).action_accept_skip('farm_decision')
        self.target.with_user(self.manager).action_reverse_disposition('operator_error')
        self._policy(skip_limit=1)
        other = (self.membership.entitlement_ids - self.target)[0]
        self._policy(other.distribution_id, skip_limit=1)
        with self._clock():
            self.assertEqual(self._submit().denial_code, 'conflicting_disposition')
            self.assertEqual(self._submit(target=other).denial_code, 'quota_exhausted')
            receipt = self._submit(action='donation_intent', target=other)
            self.assertEqual(receipt.outcome, 'accepted')
        self.assertEqual(self.target.state, 'scheduled')

    def test_backend_governed_strict_clock_and_linked_reversal(self):
        policy = self._policy()
        with self._clock():
            event = self.target.with_user(self.manager).action_accept_skip('farm_decision')
            self.assertEqual(event.member_policy_id, policy)
            self.assertEqual(event.channel, 'backend')
            reverse = self.target.with_user(self.manager).action_reverse_disposition('operator_error')
            self.assertEqual(reverse.reverses_event_id, event)
        other = (self.membership.entitlement_ids - self.target)[0]
        self._policy(other.distribution_id)
        with self._clock(policy.skip_cutoff_utc):
            with self.assertRaises(ValidationError):
                other.with_user(self.manager).action_accept_skip('farm_decision')
        with self._clock():
            other.with_user(self.manager).action_accept_skip('farm_decision')
        with self._clock(policy.skip_cutoff_utc):
            with self.assertRaises(ValidationError):
                other.with_user(self.manager).action_reverse_disposition('operator_error')

    def test_generic_gate_policy_receipt_defaults_and_identity_protection(self):
        self._policy()
        for record in (self.season, self.membership, self.target.distribution_id):
            for caller in (record, record.sudo()):
                with self.assertRaises(AccessError):
                    caller.write({'member_gate_revision': 999})
                with self.assertRaises(AccessError):
                    caller.with_context(default_member_gate_revision=999).default_get(['member_gate_revision'])
        with self.assertRaises(AccessError):
            self.target.distribution_id.write({'member_policy_id': False})
        for name in ('csa.member.action.policy', 'csa.member.request.receipt'):
            for user in (self.member, self.manager):
                with self.assertRaises(AccessError):
                    self.env[name].with_user(user).create({})
                with self.assertRaises(AccessError):
                    self.env[name].with_user(user).with_context(default_company_id=self.company.id).default_get(['company_id'])
            with self.assertRaises(AccessError):
                self.env[name].with_user(self.member).search([])
        with self.assertRaises(ValidationError):
            self.target.distribution_id.write({'distribution_date': self.now.date() + timedelta(days=8)})
        for raw in (' '+str(uuid.uuid4()), str(uuid.uuid4()).upper(), 'invalid', str(uuid.uuid1())):
            with self.assertRaises(ValidationError):
                canonical_uuid(raw)

    def test_owned_authority_foreign_forgery_and_receipt_transfer(self):
        self._policy()
        partner = self.env['res.partner'].create({'name': 'SYNTHETIC foreign'})
        foreign = self.env['csa.membership'].create({'partner_id': partner.id, 'share_plan_id': self.plan.id})
        foreign._generate_entitlements()
        member = self.env['csa.entitlement'].with_user(self.member).with_context(uid=self.manager.id, sudo=True, tz='Invalid/Zone', allowed_company_ids=[2147483647], reason_code='farm_decision')
        with self._clock():
            reference = member._submit_member_disposition(self.target.id, 'skip', str(uuid.uuid4()), 1)
        receipt = self.env['csa.member.request.receipt'].search([('receipt_reference', '=', reference)])
        self.assertEqual(receipt.actor_user_id, self.member)
        self.assertEqual(receipt.reason_code, 'member_request')
        for target in (foreign.entitlement_ids[0].id, 2147483647):
            with self.assertRaises(AccessError):
                member._submit_member_disposition(target, 'skip', str(uuid.uuid4()), 1)
        self.membership.write({'partner_id': partner.id})
        with self.assertRaises(AccessError):
            member._get_member_receipt(reference)
        with self.assertRaises(AccessError):
            self._submit()

    def test_fault_rollback_no_partial_receipt_event_state_gate(self):
        self._policy()
        before = self.season.member_gate_revision
        with self.assertRaises(RuntimeError), self.cr.savepoint():
            with self._clock(), patch.object(type(self.env['csa.member.request.receipt']), '_append_decision', side_effect=RuntimeError('SYNTHETIC fault after event/state')):
                self._submit()
        self.env.invalidate_all()
        self.assertEqual(self.target.state, 'scheduled')
        self.assertEqual(self.season.member_gate_revision, before)
        self.assertFalse(self.env['csa.member.request.receipt'].search([('entitlement_id', '=', self.target.id)]))
        self.assertFalse(self.env['csa.entitlement.operator.event'].search([('entitlement_id', '=', self.target.id)]))

    def test_parent_season_coherence_before_submission_replay_and_receipt(self):
        policy = self._policy()
        alternate = self.env['csa.season'].create({
            'name': 'SYNTHETIC mismatched action season', 'date_start': self.now.date(),
            'date_end': self.now.date() + timedelta(days=100), 'state': 'active',
        })
        scope = (self.member.partner_id.id, self.company.id)
        self.assertTrue(self.target._member_action_coherent(scope))
        self.assertTrue(policy._valid_for(self.target))
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.plan.write({'season_id': alternate.id})
        self.env.flush_all()
        # Test-owned SQL preserves mismatched stored parents without changing
        # the production ORM's identity protections or adding a repair path.
        self.cr.execute('UPDATE csa_share_plan SET season_id=%s WHERE id=%s', [alternate.id, self.plan.id])
        self.env.invalidate_all()
        self.assertNotEqual(self.membership.season_id, self.plan.season_id)
        self.assertFalse(self.target._member_action_coherent(scope))
        self.assertFalse(policy._valid_for(self.target))
        before = (self.season.read(), self.membership.read(), self.target.distribution_id.read(), self.target.read())
        key = str(uuid.uuid4())
        for action in ('skip', 'donation_intent'):
            with self.assertRaises(AccessError):
                self._submit(action=action, request_id=key)
        self.assertEqual(before, (self.season.read(), self.membership.read(), self.target.distribution_id.read(), self.target.read()))
        self.assertFalse(self.env['csa.member.request.receipt'].search([('entitlement_id', '=', self.target.id)]))
        self.assertFalse(self.env['csa.entitlement.operator.event'].search([('entitlement_id', '=', self.target.id)]))
        self.cr.execute('UPDATE csa_share_plan SET season_id=%s WHERE id=%s', [self.season.id, self.plan.id])
        self.env.invalidate_all()
        with self._clock():
            receipt = self._submit(request_id=key)
        self.cr.execute('UPDATE csa_share_plan SET season_id=%s WHERE id=%s', [alternate.id, self.plan.id])
        self.env.invalidate_all()
        before = (self.season.read(), self.membership.read(), self.target.distribution_id.read(), self.target.read(), receipt.read())
        with self.assertRaises(AccessError):
            self._submit(request_id=key)
        with self.assertRaises(AccessError):
            self.env['csa.entitlement'].with_user(self.member)._get_member_receipt(receipt.receipt_reference)
        self.assertEqual(before, (self.season.read(), self.membership.read(), self.target.distribution_id.read(), self.target.read(), receipt.read()))
