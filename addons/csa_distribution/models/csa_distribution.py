from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class CsaDistribution(models.Model):
    _name = "csa.distribution"
    _description = "CSA Distribution"
    _order = "distribution_date, id"
    _check_company_auto = True

    season_id = fields.Many2one("csa.season", required=True, ondelete="restrict", check_company=True, index=True)
    company_id = fields.Many2one(related="season_id.company_id", store=True, index=True)
    distribution_date = fields.Date(required=True, index=True)
    state = fields.Selection([
        ("draft", "Draft"),
        ("open", "Open"),
        ("member_locked", "Member Locked"),
        ("operations_frozen", "Operations Frozen"),
        ("in_progress", "In Progress"),
        ("completed", "Completed"),
        ("cancelled", "Cancelled"),
    ], required=True, default="draft", index=True)

    _season_date_uniq = models.Constraint("UNIQUE(season_id, distribution_date)", "A season can have only one distribution on a date.")

    def _transition(self, expected_state, next_state):
        for distribution in self:
            if distribution.state != expected_state:
                raise ValidationError(_("This distribution is not in the required state for that transition."))
            distribution.state = next_state
        return True

    def action_open(self):
        return self._transition("draft", "open")

    def action_lock_members(self):
        return self._transition("open", "member_locked")

    def action_freeze_operations(self):
        return self._transition("member_locked", "operations_frozen")

    def action_start(self):
        return self._transition("operations_frozen", "in_progress")

    def action_complete(self):
        return self._transition("in_progress", "completed")

    def action_cancel(self):
        eligible_states = {"draft", "open", "member_locked", "operations_frozen"}
        for distribution in self:
            if distribution.state == "cancelled":
                continue
            if distribution.state not in eligible_states:
                raise ValidationError(_("Only a not-yet-started distribution can be cancelled."))
            self.env["csa.entitlement"].search([
                ("distribution_id", "=", distribution.id),
                ("state", "in", ["scheduled", "ready"]),
            ]).write({"state": "cancelled"})
            distribution.state = "cancelled"
        return True


class CsaMembership(models.Model):
    _inherit = "csa.membership"

    entitlement_ids = fields.One2many("csa.entitlement", "membership_id")
    entitlement_count = fields.Integer(compute="_compute_entitlement_count")

    def _compute_entitlement_count(self):
        for membership in self:
            membership.entitlement_count = len(membership.entitlement_ids)

    def _generate_entitlements(self):
        entitlement_model = self.env["csa.entitlement"]
        for membership in self.filtered(lambda record: record.state == "active"):
            distributions = self.env["csa.distribution"].search([
                ("season_id", "=", membership.season_id.id),
                ("distribution_date", ">=", membership.start_date),
                ("state", "in", ["draft", "open"]),
            ], order="distribution_date, id")
            existing_distribution_ids = set(entitlement_model.search([
                ("membership_id", "=", membership.id),
                ("distribution_id", "in", distributions.ids),
            ]).mapped("distribution_id").ids)
            values = [{
                "membership_id": membership.id,
                "distribution_id": distribution.id,
                "drop_site_id": membership.drop_site_id.id,
            } for distribution in distributions if distribution.id not in existing_distribution_ids]
            if values:
                entitlement_model.create(values)
        return True

    def action_cancel(self):
        result = super().action_cancel()
        self.env["csa.entitlement"].search([
            ("membership_id", "in", self.ids),
            ("state", "in", ["scheduled", "ready"]),
        ]).write({"state": "cancelled"})
        return result


class CsaEntitlement(models.Model):
    _name = "csa.entitlement"
    _description = "CSA Dated Entitlement"
    _order = "distribution_date, id"
    _check_company_auto = True

    membership_id = fields.Many2one("csa.membership", required=True, ondelete="restrict", check_company=True, index=True)
    distribution_id = fields.Many2one("csa.distribution", required=True, ondelete="restrict", check_company=True, index=True)
    company_id = fields.Many2one(related="distribution_id.company_id", store=True, index=True)
    distribution_date = fields.Date(related="distribution_id.distribution_date", store=True, index=True)
    drop_site_id = fields.Many2one("csa.drop.site", required=True, ondelete="restrict", check_company=True)
    drop_site_override_id = fields.Many2one("csa.drop.site", ondelete="restrict", check_company=True)
    effective_drop_site_id = fields.Many2one("csa.drop.site", compute="_compute_effective_drop_site", store=True, check_company=True)
    drop_site_override_reason = fields.Char(readonly=True)
    drop_site_override_by_id = fields.Many2one("res.users", readonly=True)
    drop_site_override_at = fields.Datetime(readonly=True)
    state = fields.Selection([
        ("scheduled", "Scheduled"),
        ("ready", "Ready"),
        ("delivered", "Delivered"),
        ("missed", "Missed"),
        ("cancelled", "Cancelled"),
    ], required=True, default="scheduled", index=True)

    _membership_distribution_uniq = models.Constraint("UNIQUE(membership_id, distribution_id)", "A membership can have only one primary entitlement for a distribution.")

    @api.depends("drop_site_id", "drop_site_override_id")
    def _compute_effective_drop_site(self):
        for entitlement in self:
            entitlement.effective_drop_site_id = entitlement.drop_site_override_id or entitlement.drop_site_id

    @api.constrains("membership_id", "distribution_id")
    def _check_membership_distribution_company(self):
        for entitlement in self:
            if entitlement.membership_id.company_id != entitlement.distribution_id.company_id:
                raise ValidationError(_("An entitlement membership and distribution must belong to the same company."))
            if entitlement.membership_id.season_id != entitlement.distribution_id.season_id:
                raise ValidationError(_("An entitlement membership and distribution must belong to the same season."))

    def action_set_drop_site_override(self, drop_site, reason):
        for entitlement in self:
            if entitlement.state not in {"scheduled", "ready"} or entitlement.distribution_id.state not in {"draft", "open"}:
                raise ValidationError(_("Drop-site overrides are only allowed before member lock."))
            if not reason:
                raise ValidationError(_("A drop-site override requires a recorded reason."))
            if drop_site.company_id != entitlement.company_id:
                raise ValidationError(_("A drop-site override must belong to the entitlement company."))
            entitlement.write({
                "drop_site_override_id": drop_site.id,
                "drop_site_override_reason": reason,
                "drop_site_override_by_id": self.env.user.id,
                "drop_site_override_at": fields.Datetime.now(),
            })
        return True

    def action_mark_ready(self):
        for entitlement in self:
            if entitlement.state != "scheduled":
                raise ValidationError(_("Only scheduled entitlements can become ready."))
            entitlement.state = "ready"
        return True

    def action_mark_delivered(self):
        for entitlement in self:
            if entitlement.state != "ready":
                raise ValidationError(_("Only ready entitlements can be delivered."))
            entitlement.state = "delivered"
        return True
