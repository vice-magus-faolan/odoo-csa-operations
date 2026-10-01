"""Explicit immutable policy revisions; no installed customer policy."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from odoo import api, Command, fields, models
from odoo.exceptions import AccessError, ValidationError

from .csa_member_gate import member_gate

ACTIONS = ('skip', 'donation_intent')
POLICY_INPUTS = frozenset({
    'allowed_share_plan_ids', 'skip_enabled', 'donation_intent_enabled',
    'skip_cutoff_utc', 'donation_intent_cutoff_utc', 'skip_limit',
    'donation_intent_limit', 'manager_cutoff_mode', 'terms_version', 'approval_reference',
})


def utc_seconds(value):
    if isinstance(value, str):
        try:
            parsed = datetime.strptime(value, '%Y-%m-%d %H:%M:%S')
        except ValueError as exc:
            raise ValidationError('An explicit UTC datetime with seconds is required.') from exc
        if parsed.strftime('%Y-%m-%d %H:%M:%S') != value:
            raise ValidationError('UTC datetime must be canonical.')
        return parsed
    if type(value) is not datetime or value.tzinfo is not None or value.microsecond:
        raise ValidationError('An explicit UTC-naive datetime with seconds is required.')
    return value


def local_cutoff(value, zone, fold=None):
    """Administrative conversion seam: reject gaps and unresolved folds."""
    local = utc_seconds(value)
    try:
        tz = ZoneInfo(zone)
    except (ZoneInfoNotFoundError, TypeError, ValueError) as exc:
        raise ValidationError('Invalid IANA business timezone.') from exc
    candidates = {}
    for choice in (0, 1):
        aware = local.replace(tzinfo=tz, fold=choice)
        utc = aware.astimezone(timezone.utc)
        if utc.astimezone(tz).replace(tzinfo=None) == local:
            candidates[choice] = utc.replace(tzinfo=None)
    if not candidates or (len(set(candidates.values())) > 1 and fold is None):
        raise ValidationError('Nonexistent or unresolved ambiguous local cutoff.')
    if fold is not None and (type(fold) is not int or fold not in candidates):
        raise ValidationError('Invalid local cutoff fold.')
    return candidates[0 if fold is None else fold]


def cutoff_display(cutoff, zone):
    if not cutoff or not zone:
        return None, None
    aware = cutoff.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone))
    return aware.strftime('%Y-%m-%d %H:%M:%S %z') + ' ' + zone, int(aware.utcoffset().total_seconds() // 60)


class CsaMemberActionPolicy(models.Model):
    _name = 'csa.member.action.policy'
    _description = 'CSA Immutable Member Action Policy'
    _order = 'distribution_id, revision desc'
    _check_company_auto = True

    distribution_id = fields.Many2one('csa.distribution', required=True, readonly=True, ondelete='restrict', check_company=True, index=True)
    season_id = fields.Many2one('csa.season', required=True, readonly=True, ondelete='restrict', check_company=True, index=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True, ondelete='restrict', index=True)
    revision = fields.Integer(required=True, readonly=True)
    allowed_share_plan_ids = fields.Many2many('csa.share.plan', readonly=True, check_company=True)
    business_tz = fields.Char(required=True, readonly=True)
    skip_enabled = fields.Boolean(default=False, readonly=True)
    donation_intent_enabled = fields.Boolean(default=False, readonly=True)
    skip_cutoff_utc = fields.Datetime(readonly=True)
    donation_intent_cutoff_utc = fields.Datetime(readonly=True)
    skip_limit = fields.Integer(readonly=True)
    donation_intent_limit = fields.Integer(readonly=True)
    manager_cutoff_mode = fields.Selection([('strict', 'Strict staff and member cutoffs')], required=True, readonly=True)
    terms_version = fields.Char(required=True, readonly=True)
    approval_reference = fields.Char(required=True, readonly=True)
    approved_by_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    approved_at_utc = fields.Datetime(required=True, readonly=True)

    _distribution_revision_uniq = models.Constraint('UNIQUE(distribution_id, revision)', 'Policy revisions are unique per distribution.')

    @api.model_create_multi
    def create(self, values_list):
        raise AccessError('Policies require the explicit authorized configuration action.')

    @api.model
    def default_get(self, fields_list):
        if any(key.startswith('default_') for key in self.env.context):
            raise AccessError('Policy evidence defaults are not caller-controlled.')
        return super().default_get(fields_list)

    def write(self, values):
        raise AccessError('Policy revisions are immutable.')

    def unlink(self):
        raise AccessError('Policy revisions are retained.')

    @api.model
    def _validate_zone(self, zone):
        if not isinstance(zone, str) or not zone or len(zone) > 80:
            raise ValidationError('An explicit IANA business timezone is required.')
        try:
            return ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValidationError('Invalid IANA business timezone.') from exc

    @api.model
    def _utc_now(self):
        return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)

    @api.model
    def _validated_values(self, distribution, values, now):
        if not isinstance(values, dict) or set(values) != POLICY_INPUTS:
            raise ValidationError('Policy configuration requires exactly the supported fields.')
        result = dict(values)
        self._validate_zone(distribution.season_id.member_business_tz)
        result['allowed_share_plan_ids'] = self._validated_plans(distribution, result['allowed_share_plan_ids'])
        if result['manager_cutoff_mode'] != 'strict':
            raise ValidationError('Only strict staff/member cutoff mode is supported.')
        self._validate_terms(result)
        for action in ACTIONS:
            self._validate_action_input(result, action, now)
        return result

    @api.model
    def _validated_plans(self, distribution, ids):
        if not isinstance(ids, list) or not ids or any(type(i) is not int or i <= 0 for i in ids) or ids != sorted(set(ids)):
            raise ValidationError('Policy plans must be a nonempty sorted unique list of IDs.')
        plans = self.env['csa.share.plan'].browse(ids).exists()
        if len(plans) != len(ids) or any(p.season_id != distribution.season_id for p in plans):
            raise ValidationError('Policy plans must belong to the dated season.')
        return [Command.set(ids)]

    @api.model
    def _validate_terms(self, values):
        for key, bound in (('terms_version', 80), ('approval_reference', 200)):
            text = values[key]
            if not isinstance(text, str) or not text.strip() or len(text) > bound or any(ord(c) < 32 for c in text):
                raise ValidationError('Policy terms and approval reference must be bounded plain text.')

    @api.model
    def _validate_action_input(self, result, action, now):
        enabled, limit, cutoff = (result[action + suffix] for suffix in ('_enabled', '_limit', '_cutoff_utc'))
        if type(enabled) is not bool or type(limit) is not int or limit < 0:
            raise ValidationError('Policy action flags and allowances must be explicit and typed.')
        if cutoff:
            result[action + '_cutoff_utc'] = utc_seconds(cutoff)
        if enabled and (limit <= 0 or not cutoff or result[action + '_cutoff_utc'] <= now):
            raise ValidationError('Enabled actions need positive lifetime allowances and future UTC cutoffs.')

    def _check_narrowing(self, values, now):
        new_plans = set(values['allowed_share_plan_ids'][0][2])
        for prior in self:
            if not new_plans.issubset(set(prior.allowed_share_plan_ids.ids)):
                raise ValidationError('A dated policy may not widen its allowed plans.')
            for action in ACTIONS:
                if prior[action + '_enabled'] and values[action + '_enabled']:
                    if (values[action + '_cutoff_utc'] > prior[action + '_cutoff_utc']
                            or values[action + '_limit'] > prior[action + '_limit']
                            or now >= prior[action + '_cutoff_utc']):
                        raise ValidationError('Enabled deadlines/allowances may not extend or reopen.')
                if not prior[action + '_enabled'] and values[action + '_enabled']:
                    raise ValidationError('A disabled dated policy action may not be reopened.')

    @api.model
    def action_configure_member_policy(self, distribution_id, values):
        user = self.env.user
        if not user.active or not user.has_group('csa_core.group_csa_manager'):
            raise AccessError('Only CSA managers may configure member policy.')
        if type(distribution_id) is not int or distribution_id <= 0:
            raise ValidationError('Invalid distribution reference.')
        distribution = self.env['csa.distribution'].browse(distribution_id).exists()
        distribution.check_access('write')
        if not distribution or distribution.company_id.id not in user.company_ids.ids:
            raise AccessError('CSA policy configuration unavailable.')
        service = self.with_context({'allowed_company_ids': distribution.company_id.ids, 'lang': 'en_US'}).sudo()
        distribution = service.env['csa.distribution'].browse(distribution_id)
        with member_gate(distribution.season_id, distributions=distribution):
            return service._configure_guarded(distribution, values, user.id)

    @api.model
    def _configure_guarded(self, distribution, values, actor_id):
        if distribution.state not in {'draft', 'open'} or distribution.member_locked_at or distribution.member_locked_by_id:
            raise ValidationError('Policies close at operational lock.')
        if self.env['csa.entitlement'].sudo().search([('distribution_id', '=', distribution.id)])._distribution_has_fulfillment():
            raise ValidationError('Policies cannot change after any stock fulfillment.')
        now = self._utc_now()
        validated = self._validated_values(distribution, values, now)
        previous = self.search([('distribution_id', '=', distribution.id)], order='revision')
        previous._check_narrowing(validated, now)
        validated.update(distribution_id=distribution.id, season_id=distribution.season_id.id,
                         company_id=distribution.company_id.id, revision=(previous[-1].revision + 1 if previous else 1),
                         business_tz=distribution.season_id.member_business_tz,
                         approved_by_id=actor_id, approved_at_utc=now)
        policy = super(CsaMemberActionPolicy, self).create([validated])
        distribution._set_member_policy(policy)
        return policy

    def _valid_for(self, entitlement):
        self.ensure_one()
        try:
            self._validate_zone(self.business_tz)
        except ValidationError:
            return False
        return bool(
            self.distribution_id == entitlement.distribution_id
            and self.season_id == entitlement.membership_id.season_id
            and self.season_id == entitlement.membership_id.share_plan_id.season_id
            and self.season_id == entitlement.distribution_id.season_id
            and self.company_id == entitlement.company_id
            and self.business_tz == self.season_id.member_business_tz
            and entitlement.membership_id.share_plan_id in self.allowed_share_plan_ids
            and self.manager_cutoff_mode == 'strict' and self.terms_version and self.approval_reference
            and self.approved_by_id and self.approved_at_utc and self.revision > 0
        )
