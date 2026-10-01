"""Own tokenless member decisions and append-only semantic replay receipts."""
import hashlib
import json
import re
import uuid

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .csa_member_gate import member_gate
from .csa_member_policy import ACTIONS, cutoff_display


class MemberPayloadConflict(ValidationError):
    """A scoped request ID already names a different semantic decision."""


def canonical_uuid(value):
    if not isinstance(value, str):
        raise ValidationError('Invalid CSA request reference.')
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise ValidationError('Invalid CSA request reference.') from exc
    if str(parsed) != value or parsed.version != 4 or parsed.variant != uuid.RFC_4122:
        raise ValidationError('Invalid CSA request reference.')
    return value


class CsaMemberRequestReceipt(models.Model):
    _name = 'csa.member.request.receipt'
    _description = 'CSA Immutable Member Request Receipt'
    _order = 'decision_at_utc, id'
    _check_company_auto = True

    receipt_reference = fields.Char(required=True, readonly=True, index=True)
    actor_user_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    actor_partner_id = fields.Many2one('res.partner', required=True, readonly=True, ondelete='restrict')
    company_id = fields.Many2one('res.company', required=True, readonly=True, ondelete='restrict', index=True)
    membership_id = fields.Many2one('csa.membership', required=True, readonly=True, ondelete='restrict', check_company=True)
    distribution_id = fields.Many2one('csa.distribution', required=True, readonly=True, ondelete='restrict', check_company=True)
    entitlement_id = fields.Many2one('csa.entitlement', required=True, readonly=True, ondelete='restrict', check_company=True)
    request_id = fields.Char(required=True, readonly=True)
    action = fields.Selection([(a, a) for a in ACTIONS], required=True, readonly=True)
    submitted_policy_revision = fields.Integer(required=True, readonly=True)
    policy_id = fields.Many2one('csa.member.action.policy', readonly=True, ondelete='restrict', check_company=True)
    observed_policy_revision = fields.Integer(readonly=True)
    semantic_payload_hash = fields.Char(required=True, readonly=True)
    outcome = fields.Selection([('accepted', 'Accepted'), ('denied', 'Denied')], required=True, readonly=True)
    denial_code = fields.Selection([(c, c) for c in (
        'policy_unavailable', 'policy_stale', 'action_disabled', 'quota_exhausted',
        'cutoff_reached', 'operationally_closed', 'conflicting_disposition',
    )], readonly=True)
    decision_at_utc = fields.Datetime(required=True, readonly=True)
    observed_membership_state = fields.Char(required=True, readonly=True)
    observed_distribution_state = fields.Char(required=True, readonly=True)
    observed_entitlement_state = fields.Char(required=True, readonly=True)
    observed_member_locked_by_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    observed_member_locked_at = fields.Datetime(readonly=True)
    observed_has_fulfillment = fields.Boolean(readonly=True)
    policy_enabled = fields.Boolean(readonly=True)
    policy_limit = fields.Integer(readonly=True)
    cutoff_utc = fields.Datetime(readonly=True)
    business_tz = fields.Char(readonly=True)
    cutoff_local_display = fields.Char(readonly=True)
    cutoff_offset_minutes = fields.Integer(readonly=True)
    reason_code = fields.Char(required=True, readonly=True)
    channel = fields.Char(required=True, readonly=True)
    predecessor_state = fields.Char(required=True, readonly=True)
    result_state = fields.Char(required=True, readonly=True)
    operator_event_id = fields.Many2one('csa.entitlement.operator.event', readonly=True, ondelete='restrict', check_company=True)

    _scoped_request_uniq = models.Constraint('UNIQUE(actor_user_id, actor_partner_id, company_id, request_id)', 'A scoped request ID is immutable.')
    _reference_uniq = models.Constraint('UNIQUE(receipt_reference)', 'A receipt reference is unique.')

    @api.model_create_multi
    def create(self, values_list):
        raise AccessError('Member receipts are append-only service evidence.')

    @api.model
    def default_get(self, fields_list):
        if any(key.startswith('default_') for key in self.env.context):
            raise AccessError('Receipt defaults are not caller-controlled.')
        return super().default_get(fields_list)

    def write(self, values):
        raise AccessError('Member receipts are immutable.')

    def unlink(self):
        raise AccessError('Member receipts are retained.')

    @api.model
    def _append_decision(self, values):
        # Only the guarded service below constructs this envelope.
        return super(CsaMemberRequestReceipt, self.sudo()).create([values])


class CsaEntitlementOperatorEvent(models.Model):
    _inherit = 'csa.entitlement.operator.event'

    member_policy_id = fields.Many2one('csa.member.action.policy', readonly=True, ondelete='restrict', check_company=True)
    member_cutoff_utc = fields.Datetime(readonly=True)
    member_business_tz = fields.Char(readonly=True)
    member_cutoff_local_display = fields.Char(readonly=True)
    member_cutoff_offset_minutes = fields.Integer(readonly=True)
    actor_partner_id = fields.Many2one('res.partner', readonly=True, ondelete='restrict')
    channel = fields.Selection([('backend', 'Backend'), ('member_portal', 'Member portal')], default='backend', required=True, readonly=True)

    @api.model
    def default_get(self, fields_list):
        if any(key.startswith('default_') for key in self.env.context):
            raise AccessError('Operator evidence defaults are not caller-controlled.')
        return super().default_get(fields_list)

    @api.model
    def _create_authorized(self, values):
        entitlement = self.env['csa.entitlement'].browse(values.get('entitlement_id'))
        policy = entitlement.distribution_id.member_policy_id
        if policy and 'member_policy_id' not in values:
            action = 'skip' if values.get('event_type') == 'skip_accepted' else 'donation_intent'
            if values.get('event_type') == 'disposition_reversed':
                original = self.browse(values.get('reverses_event_id'))
                action = 'skip' if original.event_type == 'skip_accepted' else 'donation_intent'
            display, offset = cutoff_display(policy[action + '_cutoff_utc'], policy.business_tz)
            values = dict(values, member_policy_id=policy.id, member_cutoff_utc=policy[action + '_cutoff_utc'],
                          member_business_tz=policy.business_tz, member_cutoff_local_display=display,
                          member_cutoff_offset_minutes=offset, actor_partner_id=self.env.user.partner_id.id,
                          channel='backend', recorded_at=self.env['csa.member.action.policy']._utc_now())
        return super()._create_authorized(values)


class CsaEntitlement(models.Model):
    _inherit = 'csa.entitlement'

    @api.model
    def _member_action_scope(self):
        user = self.env.user
        if not user.active or user._is_public() or not user.has_group('base.group_portal') or user.has_group('base.group_user'):
            raise AccessError('CSA member adapter unavailable.')
        raw = self.env['ir.config_parameter'].sudo().get_param('csa_portal.company_id', '')
        if not re.fullmatch(r'[1-9][0-9]{0,9}', raw):
            return None
        company_id = int(raw)
        if company_id > 2147483647 or company_id not in user.company_ids.ids:
            return None
        if not self.env['res.company'].sudo().browse(company_id).exists():
            return None
        return user.partner_id.id, company_id

    @api.model
    def _member_action_target(self, entitlement_id, scope):
        if type(entitlement_id) is not int or not 0 < entitlement_id <= 2147483647:
            raise ValidationError('Invalid CSA reference.')
        if not scope:
            raise AccessError('CSA member page unavailable.')
        partner_id, company_id = scope
        service = self.with_context({'allowed_company_ids': [company_id], 'active_test': False, 'lang': 'en_US'}).sudo()
        target = service.search([('id', '=', entitlement_id), ('membership_id.partner_id', '=', partner_id), ('company_id', '=', company_id)], limit=1)
        if not target or not target._member_action_coherent(scope):
            raise AccessError('CSA member page unavailable.')
        return target

    def _member_action_coherent(self, scope):
        partner_id, company_id = scope
        membership = self.membership_id
        parents = (self, membership, membership.share_plan_id, membership.season_id,
                   self.distribution_id, self.drop_site_id, self.effective_drop_site_id,
                   membership.drop_site_id, membership.share_plan_id.default_drop_site_id)
        return bool(membership.partner_id.id == partner_id
                    and all(p.company_id.id == company_id for p in parents)
                    and membership.share_plan_id.season_id == membership.season_id
                    and membership.season_id == self.distribution_id.season_id
                    and (not self.drop_site_override_id or self.drop_site_override_id.company_id.id == company_id))

    def _distribution_has_fulfillment(self):
        return any(entitlement._has_stock_fulfillment() for entitlement in self)

    def _member_has_distribution_fulfillment(self):
        return self.sudo().search([('distribution_id', '=', self.distribution_id.id)])._distribution_has_fulfillment()

    def _member_operational_denial(self):
        self.ensure_one()
        distribution = self.distribution_id
        if (self.membership_id.state != 'active' or self.membership_id.season_id.state != 'active'
                or not self.membership_id.share_plan_id.active or distribution.state != 'open'
                or distribution.member_locked_by_id or distribution.member_locked_at
                or self._member_has_distribution_fulfillment()):
            return 'operationally_closed'
        if self.state not in {'scheduled', 'ready'}:
            return 'conflicting_disposition' if self.state in {'skipped', 'donation_intent'} else 'operationally_closed'
        return None

    def _member_action_denial(self, action, revision, now):
        policy = self.distribution_id.member_policy_id
        operational = self._member_operational_denial()
        if operational:
            return operational
        if self.env['csa.entitlement.operator.event'].sudo().search_count([
            ('entitlement_id', '=', self.id), ('event_type', 'in', ['skip_accepted', 'donation_intent_accepted']),
        ], limit=1):
            return 'conflicting_disposition'
        return self._member_policy_denial(action, revision, now)

    def _member_policy_denial(self, action, revision, now, quota=True):
        policy = self.distribution_id.member_policy_id
        if not policy or not policy._valid_for(self):
            return 'policy_unavailable'
        if revision != policy.revision:
            return 'policy_stale'
        if not policy[action + '_enabled']:
            return 'action_disabled'
        cutoff, limit = policy[action + '_cutoff_utc'], policy[action + '_limit']
        if not cutoff or cutoff.microsecond or limit <= 0:
            return 'policy_unavailable'
        if now >= cutoff:
            return 'cutoff_reached'
        if quota and self.env['csa.entitlement.operator.event'].sudo().search_count([
            ('entitlement_id.membership_id', '=', self.membership_id.id),
            ('entitlement_id.membership_id.season_id', '=', self.membership_id.season_id.id),
            ('event_type', '=', action + '_accepted'),
        ]) >= limit:
            return 'quota_exhausted'
        return None

    def _member_semantic_hash(self, action, revision):
        payload = [self.id, self.membership_id.id, self.distribution_id.id, action, revision, 'member_request']
        return hashlib.sha256(json.dumps(payload, separators=(',', ':')).encode()).hexdigest()

    @api.model
    def _submit_member_disposition(self, entitlement_id, action, request_id, policy_revision):
        canonical_uuid(request_id)
        if action not in ACTIONS or type(policy_revision) is not int or policy_revision <= 0:
            raise ValidationError('Invalid CSA action confirmation.')
        scope = self._member_action_scope()
        target = self._member_action_target(entitlement_id, scope)
        actor_id = self.env.uid
        receipts = target.env['csa.member.request.receipt']
        domain = [('actor_user_id', '=', actor_id), ('actor_partner_id', '=', scope[0]),
                  ('company_id', '=', scope[1]), ('request_id', '=', request_id)]
        # Lock even for replay WITHOUT touching revisions. A prior competing
        # writer's committed season update rejects stale RR authorization.
        target.distribution_id.season_id.lock_for_update(allow_referencing=True)
        target.env.invalidate_all()
        target = self._member_action_target(entitlement_id, self._member_action_scope())
        semantic = target._member_semantic_hash(action, policy_revision)
        prior = receipts.search(domain, limit=1)
        if prior:
            if prior.semantic_payload_hash != semantic:
                raise MemberPayloadConflict('receipt_payload_conflict')
            return prior.receipt_reference
        with member_gate(target.distribution_id.season_id, target.membership_id, target.distribution_id, target):
            target = self._member_action_target(entitlement_id, self._member_action_scope())
            now = target.env['csa.member.action.policy']._utc_now()
            denial = target._member_action_denial(action, policy_revision, now)
            values = target._member_decision_values(action, request_id, policy_revision, semantic, now, denial, actor_id, scope)
            return target._finish_member_decision(values, denial).receipt_reference

    def _member_decision_values(self, action, request_id, revision, semantic, now, denial, actor_id, scope):
        policy = self.distribution_id.member_policy_id
        cutoff = policy[action + '_cutoff_utc'] if policy else None
        zone = policy.business_tz if policy else None
        try:
            display, offset = cutoff_display(cutoff, zone)
        except (ValueError, KeyError):
            display, offset = None, None
        return dict(
            receipt_reference=str(uuid.uuid4()), actor_user_id=actor_id, actor_partner_id=scope[0], company_id=scope[1],
            membership_id=self.membership_id.id, distribution_id=self.distribution_id.id, entitlement_id=self.id,
            request_id=request_id, action=action, submitted_policy_revision=revision,
            policy_id=policy.id or False, observed_policy_revision=policy.revision if policy else None,
            semantic_payload_hash=semantic, outcome='denied' if denial else 'accepted', denial_code=denial,
            decision_at_utc=now, observed_membership_state=self.membership_id.state,
            observed_distribution_state=self.distribution_id.state, observed_entitlement_state=self.state,
            observed_member_locked_by_id=self.distribution_id.member_locked_by_id.id,
            observed_member_locked_at=self.distribution_id.member_locked_at,
            observed_has_fulfillment=self._member_has_distribution_fulfillment(),
            policy_enabled=policy[action + '_enabled'] if policy else None,
            policy_limit=policy[action + '_limit'] if policy else None, cutoff_utc=cutoff,
            business_tz=zone, cutoff_local_display=display, cutoff_offset_minutes=offset,
            reason_code='member_request', channel='member_portal', predecessor_state=self.state, result_state=self.state,
        )

    def _finish_member_decision(self, values, denial):
        if not denial:
            action = values['action']
            result = 'skipped' if action == 'skip' else 'donation_intent'
            event = self.env['csa.entitlement.operator.event']._create_authorized({
                'entitlement_id': self.id, 'event_type': action + '_accepted', 'predecessor_state': self.state,
                'result_state': result, 'reason_code': 'member_request', 'reason_note': '',
                'distribution_state': self.distribution_id.state, 'operation_key': f'entitlement:{self.id}:{result}',
                'payload_hash': self._disposition_payload_hash(action + '_accepted', self.state, result, 'member_request', ''),
                'recorded_by_id': values['actor_user_id'], 'recorded_at': values['decision_at_utc'],
                'member_policy_id': values['policy_id'], 'member_cutoff_utc': values['cutoff_utc'],
                'member_business_tz': values['business_tz'], 'member_cutoff_local_display': values['cutoff_local_display'],
                'member_cutoff_offset_minutes': values['cutoff_offset_minutes'],
                'actor_partner_id': values['actor_partner_id'], 'channel': 'member_portal',
            })
            self._write_authorized({'state': result})
            values.update(result_state=result, operator_event_id=event.id)
        return self.env['csa.member.request.receipt']._append_decision(values)

    @api.model
    def _get_member_receipt(self, receipt_reference):
        canonical_uuid(receipt_reference)
        scope = self._member_action_scope()
        if not scope:
            raise AccessError('CSA member page unavailable.')
        service = self.with_context({'allowed_company_ids': [scope[1]], 'active_test': False, 'lang': 'en_US'}).sudo()
        receipt = service.env['csa.member.request.receipt'].search([
            ('receipt_reference', '=', receipt_reference), ('actor_user_id', '=', self.env.uid),
            ('actor_partner_id', '=', scope[0]), ('company_id', '=', scope[1]),
        ], limit=1)
        if not receipt:
            raise AccessError('CSA member page unavailable.')
        target = self._member_action_target(receipt.entitlement_id.id, scope)
        return dict(receipt_reference=receipt.receipt_reference, action=receipt.action, outcome=receipt.outcome,
                    denial_code=receipt.denial_code or '', decision_at_display=str(receipt.decision_at_utc) + ' UTC',
                    distribution_date=str(target.distribution_date), effective_site_name=str(target.effective_drop_site_id.name),
                    cutoff_display=receipt.cutoff_local_display or 'Unavailable', business_tz=receipt.business_tz or 'Unavailable',
                    historical=True, reversed=bool(receipt.operator_event_id.reversed_by_id))

    def _accept_disposition(self, event_type, result_state, reason_code, note):
        self._require_manager_authority()
        self.check_access('write')
        with member_gate(self.distribution_id.season_id, self.membership_id, self.distribution_id, self):
            policy = self.distribution_id.member_policy_id
            existing = self.env['csa.entitlement.operator.event'].sudo().search_count([('operation_key', '=', f'entitlement:{self.id}:{result_state}')], limit=1)
            if policy and not existing:
                action = 'skip' if result_state == 'skipped' else 'donation_intent'
                denial = self._member_policy_denial(action, policy.revision, self.env['csa.member.action.policy']._utc_now())
                if denial:
                    raise ValidationError('Governed backend disposition unavailable: ' + denial)
            return super()._accept_disposition(event_type, result_state, reason_code, note)

    def action_reverse_disposition(self, reason_code, note=False):
        self._require_manager_authority()
        self.check_access('write')
        with member_gate(self.distribution_id.season_id, self.membership_id, self.distribution_id, self):
            policy = self.distribution_id.member_policy_id
            if policy and self.state in {'skipped', 'donation_intent'}:
                action = 'skip' if self.state == 'skipped' else 'donation_intent'
                denial = self._member_policy_denial(action, policy.revision, self.env['csa.member.action.policy']._utc_now(), quota=False)
                if denial:
                    raise ValidationError('Governed backend reversal unavailable: ' + denial)
            return super().action_reverse_disposition(reason_code, note)
