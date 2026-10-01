"""Native demand joins CSA gates; no broad native stock API override."""
from odoo import api, models
from odoo.addons.csa_distribution.models.csa_member_gate import member_gate


class CsaAllocation(models.Model):
    _inherit = 'csa.allocation'

    def action_generate_stock_fulfillment(self):
        self._require_stock_operations_authority()
        self.check_access('write')
        with member_gate(self.distribution_id.season_id, distributions=self.distribution_id):
            return super().action_generate_stock_fulfillment()


class CsaStockFulfillment(models.Model):
    _inherit = 'csa.stock.fulfillment'

    @api.model
    def _create_from_stock_generation(self, values):
        entitlement = self.env['csa.entitlement'].browse(values['entitlement_id'])
        with member_gate(entitlement.distribution_id.season_id, entitlement.membership_id,
                         entitlement.distribution_id, entitlement):
            return super()._create_from_stock_generation(values)

    def _write_from_stock_operation(self, values):
        with member_gate(self.entitlement_id.distribution_id.season_id, self.entitlement_id.membership_id,
                         self.entitlement_id.distribution_id, self.entitlement_id):
            return super()._write_from_stock_operation(values)


class CsaEntitlement(models.Model):
    _inherit = 'csa.entitlement'

    def _has_stock_fulfillment(self):
        # Callers have already authorized the domain boundary; an ACL-filtered
        # stock view must never hide execution evidence from member eligibility.
        self.ensure_one()
        return bool(self.env['csa.stock.fulfillment'].sudo().search_count([
            ('entitlement_id', '=', self.id),
        ], limit=1))
