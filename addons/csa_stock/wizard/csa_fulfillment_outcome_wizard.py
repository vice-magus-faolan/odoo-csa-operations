from odoo import _, fields, models
from odoo.exceptions import AccessError, ValidationError


class CsaFulfillmentOutcomeWizard(models.TransientModel):
    _name = 'csa.fulfillment.outcome.wizard'
    _description = 'CSA Fulfillment Outcome'

    fulfillment_id = fields.Many2one('csa.stock.fulfillment', required=True, readonly=True, ondelete='cascade')
    operation = fields.Selection([
        ('missed', 'Record Missed Pickup'),
        ('correct_missed', 'Correct Missed Pickup'),
    ], required=True, readonly=True)
    reason_code = fields.Selection([
        ('member_present', 'Member Present'),
        ('wrong_member', 'Wrong Member'),
        ('operator_error', 'Operator Error'),
        ('other', 'Other'),
    ])
    reason_note = fields.Char()

    def _target_fulfillment(self):
        self.ensure_one()
        fulfillment = self.fulfillment_id.with_user(self.env.user).exists()
        if not fulfillment:
            raise AccessError(_('The selected fulfillment is not accessible.'))
        fulfillment.check_access('read')
        return fulfillment

    def action_confirm(self):
        fulfillment = self._target_fulfillment()
        if self.operation == 'missed':
            fulfillment.action_record_missed()
        elif self.operation == 'correct_missed':
            fulfillment.action_correct_missed(self.reason_code, self.reason_note)
        else:
            raise ValidationError(_('The requested fulfillment operation is invalid.'))
        return {'type': 'ir.actions.act_window_close'}
