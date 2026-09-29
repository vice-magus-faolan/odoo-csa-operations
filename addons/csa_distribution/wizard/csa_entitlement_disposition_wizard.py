from odoo import _, fields, models
from odoo.exceptions import AccessError, ValidationError


class CsaEntitlementDispositionWizard(models.TransientModel):
    _name = 'csa.entitlement.disposition.wizard'
    _description = 'CSA Entitlement Disposition'

    entitlement_id = fields.Many2one('csa.entitlement', required=True, readonly=True, ondelete='cascade')
    operation = fields.Selection([
        ('skip', 'Accept Skip'),
        ('donation_intent', 'Accept Donation Intent'),
        ('reverse', 'Reverse Disposition'),
    ], required=True, readonly=True)
    reason_code = fields.Selection([
        ('member_request', 'Member Request'),
        ('farm_decision', 'Farm Decision'),
        ('request_withdrawn', 'Request Withdrawn'),
        ('operator_error', 'Operator Error'),
        ('other', 'Other'),
    ], required=True)
    reason_note = fields.Char()

    def _target_entitlement(self):
        self.ensure_one()
        entitlement = self.entitlement_id.with_user(self.env.user).exists()
        if not entitlement:
            raise AccessError(_('The selected entitlement is not accessible.'))
        entitlement.check_access('read')
        return entitlement

    def action_confirm(self):
        entitlement = self._target_entitlement()
        actions = {
            'skip': entitlement.action_accept_skip,
            'donation_intent': entitlement.action_accept_donation_intent,
            'reverse': entitlement.action_reverse_disposition,
        }
        try:
            action = actions[self.operation]
        except KeyError as error:
            raise ValidationError(_('The requested disposition operation is invalid.')) from error
        action(self.reason_code, self.reason_note)
        return {'type': 'ir.actions.act_window_close'}
