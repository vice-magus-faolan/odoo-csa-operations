"""Domain serialization independent of the optional member adapter (ADR 0006)."""
from contextlib import contextmanager

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


@contextmanager
def member_gate(seasons, memberships=None, distributions=None, entitlements=None):
    """Native all-or-error locks, then actual shared-row writes for RR retry.

    Cursor-local nesting is private Python state, never a context capability.
    Every nested operation must already be covered by the outer season set.
    The season is the conservative authoritative eligibility/policy/quota gate.
    Acquire all rows before writing ANY revision: busy leaves no partial effect.
    """
    env = seasons.env
    seasons = seasons.sudo().sorted('id')
    held = getattr(env.cr, '_csa_member_gate_seasons', frozenset())
    if held:
        if not set(seasons.ids).issubset(held):
            raise ValidationError('CSA gate parent set changed during the operation.')
        yield
        return
    rows = [seasons]
    for records in (memberships, distributions, entitlements):
        if records is not None:
            rows.append(records.sudo().sorted('id'))
    for records in rows:
        for record in records:
            record.lock_for_update(allow_referencing=True)
    # Native lock_for_update may raise serialization failure on a stale RR
    # snapshot. The writes also protect against stale child-only observations.
    for records in rows:
        if 'member_gate_revision' in records._fields:
            for record in records:
                record.invalidate_recordset(['member_gate_revision'])
                record._advance_member_gate()
                record.flush_recordset(['member_gate_revision'])
    env.invalidate_all()
    env.cr._csa_member_gate_seasons = frozenset(seasons.ids)
    try:
        yield
    finally:
        env.cr._csa_member_gate_seasons = held


def reject_gate_defaults(model):
    protected = {'default_member_gate_revision', 'default_member_policy_id'}
    if protected.intersection(model.env.context):
        raise AccessError('CSA member gates and policy pointers are server-owned.')


def reject_gate_values(values):
    if {'member_gate_revision', 'member_policy_id'}.intersection(values):
        raise AccessError('CSA member gates and policy pointers are server-owned.')


class CsaSeason(models.Model):
    _inherit = 'csa.season'

    member_business_tz = fields.Char(copy=False)
    member_gate_revision = fields.Integer(default=0, readonly=True, copy=False)

    def _advance_member_gate(self):
        return super().write({'member_gate_revision': self.member_gate_revision + 1})

    @api.model
    def default_get(self, fields_list):
        reject_gate_defaults(self)
        return super().default_get(fields_list)

    @api.model_create_multi
    def create(self, values_list):
        reject_gate_defaults(self)
        for values in values_list:
            reject_gate_values(values)
            if values.get('member_business_tz'):
                self.env['csa.member.action.policy']._validate_zone(values['member_business_tz'])
        return super().create(values_list)

    def write(self, values):
        reject_gate_values(values)
        self.check_access('write')
        with member_gate(self):
            self._check_member_identity_edit(values)
            return super().write(values)

    def _check_member_identity_edit(self, values):
        policies = self.env['csa.member.action.policy'].sudo()
        for season in self:
            referenced = policies.search_count([('season_id', '=', season.id)], limit=1)
            if 'member_business_tz' in values:
                if not self.env.user.has_group('csa_core.group_csa_manager'):
                    raise AccessError('Only CSA managers may configure a business timezone.')
                if referenced and values['member_business_tz'] != season.member_business_tz:
                    raise ValidationError('A policy season timezone is immutable.')
                if values['member_business_tz']:
                    policies._validate_zone(values['member_business_tz'])
            if 'company_id' in values and values['company_id'] != season.company_id.id:
                if referenced or self.env['csa.distribution'].sudo().search_count([('season_id', '=', season.id)], limit=1):
                    raise ValidationError('A referenced CSA season company is immutable.')


class CsaSharePlan(models.Model):
    _inherit = 'csa.share.plan'

    def write(self, values):
        self.check_access('write')
        with member_gate(self.season_id):
            if 'season_id' in values:
                for plan in self:
                    if values['season_id'] != plan.season_id.id and (
                        self.env['csa.membership'].sudo().search_count([('share_plan_id', '=', plan.id)], limit=1)
                        or self.env['csa.member.action.policy'].sudo().search_count([('allowed_share_plan_ids', 'in', plan.ids)], limit=1)
                    ):
                        raise ValidationError('A referenced CSA plan season is immutable.')
            return super().write(values)


class CsaMembership(models.Model):
    _inherit = 'csa.membership'

    member_gate_revision = fields.Integer(default=0, readonly=True, copy=False)

    def _advance_member_gate(self):
        return super().write({'member_gate_revision': self.member_gate_revision + 1})

    @api.model
    def default_get(self, fields_list):
        reject_gate_defaults(self)
        return super().default_get(fields_list)

    @api.model_create_multi
    def create(self, values_list):
        reject_gate_defaults(self)
        for values in values_list:
            reject_gate_values(values)
        plans = self.env['csa.share.plan'].browse([v.get('share_plan_id') or self.env.context.get('default_share_plan_id') for v in values_list])
        with member_gate(plans.season_id):
            return super().create(values_list)

    def write(self, values):
        reject_gate_values(values)
        self.check_access('write')
        with member_gate(self.season_id, self):
            if 'share_plan_id' in values:
                plan = self.env['csa.share.plan'].browse(values['share_plan_id'])
                for membership in self:
                    if membership.entitlement_ids and plan.season_id != membership.season_id:
                        raise ValidationError('A membership with dated history cannot change season.')
            return super().write(values)

    def _generate_entitlements(self):
        with member_gate(self.season_id, self):
            return super()._generate_entitlements()

    def action_cancel(self):
        self._require_manager_authority()
        self.check_access('write')
        with member_gate(self.season_id, self):
            return super().action_cancel()


class CsaDistribution(models.Model):
    _inherit = 'csa.distribution'

    member_gate_revision = fields.Integer(default=0, readonly=True, copy=False)
    member_policy_id = fields.Many2one('csa.member.action.policy', readonly=True, copy=False, ondelete='restrict', check_company=True)

    def _advance_member_gate(self):
        return super().write({'member_gate_revision': self.member_gate_revision + 1})

    def _set_member_policy(self, policy):
        return super().write({'member_policy_id': policy.id})

    @api.model
    def default_get(self, fields_list):
        reject_gate_defaults(self)
        return super().default_get(fields_list)

    @api.model_create_multi
    def create(self, values_list):
        reject_gate_defaults(self)
        for values in values_list:
            reject_gate_values(values)
        seasons = self.env['csa.season'].browse([v.get('season_id') or self.env.context.get('default_season_id') for v in values_list])
        with member_gate(seasons):
            return super().create(values_list)

    def write(self, values):
        reject_gate_values(values)
        self.check_access('write')
        with member_gate(self.season_id, distributions=self):
            for distribution in self:
                if {'season_id', 'distribution_date'}.intersection(values) and (
                    distribution.member_policy_id
                    or self.env['csa.entitlement'].sudo().search_count([('distribution_id', '=', distribution.id)], limit=1)
                ):
                    if any(values[key] != distribution[key].id if key == 'season_id' else fields.Date.to_date(values[key]) != distribution[key] for key in {'season_id', 'distribution_date'}.intersection(values)):
                        raise ValidationError('A referenced dated distribution identity is immutable.')
            return super().write(values)

    def _transition(self, expected_state, next_state):
        self._require_manager_authority()
        self.check_access('write')
        with member_gate(self.season_id, distributions=self):
            return super()._transition(expected_state, next_state)

    def action_cancel(self):
        self._require_manager_authority()
        self.check_access('write')
        with member_gate(self.season_id, distributions=self):
            return super().action_cancel()


class CsaEntitlement(models.Model):
    _inherit = 'csa.entitlement'

    def _write_authorized(self, values):
        # Private services have already checked their production authority.
        # This also covers native handoff and existing ready/site/cancel paths.
        with member_gate(self.distribution_id.season_id, self.membership_id, self.distribution_id, self):
            return super()._write_authorized(values)

    @api.model
    def _create_from_membership_generation(self, values_list):
        memberships = self.env['csa.membership'].browse([v['membership_id'] for v in values_list])
        distributions = self.env['csa.distribution'].browse([v['distribution_id'] for v in values_list])
        with member_gate(memberships.season_id | distributions.season_id, memberships, distributions):
            return super()._create_from_membership_generation(values_list)
