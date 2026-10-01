"""Eligibility observations join the distribution-owned member gate."""
from odoo import models
from odoo.addons.csa_distribution.models.csa_member_gate import member_gate


class CsaAllocation(models.Model):
    _inherit = 'csa.allocation'

    def action_propose(self):
        self._require_manager_authority()
        self.check_access('write')
        with member_gate(self.distribution_id.season_id, distributions=self.distribution_id):
            return super().action_propose()

    def action_approve(self):
        self._require_manager_authority()
        self.check_access('write')
        with member_gate(self.distribution_id.season_id, distributions=self.distribution_id):
            return super().action_approve()
