from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.tools.float_utils import float_compare


class CsaAllocation(models.Model):
    _name = "csa.allocation"
    _description = "CSA Distribution Allocation"
    _order = "distribution_date, id"
    _check_company_auto = True

    distribution_id = fields.Many2one(
        "csa.distribution", required=True, ondelete="restrict", check_company=True, index=True
    )
    company_id = fields.Many2one(related="distribution_id.company_id", store=True, index=True)
    distribution_date = fields.Date(related="distribution_id.distribution_date", store=True, index=True)
    state = fields.Selection([
        ("draft", "Draft"),
        ("proposed", "Proposed"),
        ("approved", "Approved"),
        ("fulfilled", "Stock Demand Generated"),
    ], required=True, default="draft", index=True)
    availability_line_ids = fields.One2many("csa.harvest.availability.line", "allocation_id")
    line_ids = fields.One2many("csa.allocation.line", "allocation_id")

    _distribution_uniq = models.Constraint(
        "UNIQUE(distribution_id)", "A distribution can have only one CSA allocation."
    )

    @api.model
    def _reject_state_context_default(self):
        if "default_state" in self.env.context:
            raise AccessError(_("CSA allocation state requires an authorized action."))

    @api.model
    def default_get(self, fields_list):
        self._reject_state_context_default()
        return super().default_get(fields_list)

    @api.model_create_multi
    def create(self, values_list):
        self._reject_state_context_default()
        for values in values_list:
            if "state" in values:
                raise AccessError(_("CSA allocation state requires an authorized action."))
        return super().create(values_list)

    @api.model
    def _ensure_draft_dependent_create(self, values_list, dependent_label):
        default_allocation_id = self.env.context.get("default_allocation_id")
        allocation_ids = {
            values.get("allocation_id") or default_allocation_id
            for values in values_list
            if values.get("allocation_id") or default_allocation_id
        }
        if not allocation_ids:
            return
        allocations = self.sudo().browse(list(allocation_ids)).exists()
        if len(allocations) != len(allocation_ids):
            raise ValidationError(_("CSA allocation dependent lines require a valid allocation."))
        if any(allocation.state != "draft" for allocation in allocations):
            raise ValidationError(
                _("%(dependent_label)s can only be added to a draft allocation.")
                % {"dependent_label": dependent_label}
            )

    def write(self, values):
        if "state" in values:
            raise AccessError(_("CSA allocation state requires an authorized action."))
        if any(allocation.state != "draft" for allocation in self):
            raise ValidationError(_("Only draft allocations can be edited."))
        return super().write(values)

    def _write_authorized(self, values):
        return super().write(values)

    def _require_manager_authority(self):
        if not self.env.user.has_group("csa_core.group_csa_manager"):
            raise AccessError(_("Only CSA managers can approve allocations."))

    def _eligible_entitlements(self):
        self.ensure_one()
        return self.env["csa.entitlement"].search([
            ("distribution_id", "=", self.distribution_id.id),
            ("state", "in", ["scheduled", "ready"]),
        ])

    def _eligible_count_for_plan(self, share_plan):
        self.ensure_one()
        return len(self._eligible_entitlements().filtered(
            lambda entitlement: entitlement.membership_id.share_plan_id == share_plan
        ))

    def _validate_demand_against_availability(self):
        self.ensure_one()
        demanded_quantities = {}
        for line in self.line_ids:
            demand = line.product_uom_id._compute_quantity(
                line.quantity * self._eligible_count_for_plan(line.share_plan_id),
                line.availability_line_id.product_uom_id,
            )
            demanded_quantities[line.availability_line_id] = (
                demanded_quantities.get(line.availability_line_id, 0.0) + demand
            )
        for availability, demand in demanded_quantities.items():
            if float_compare(
                demand, availability.quantity,
                precision_rounding=availability.product_uom_id.rounding,
            ) > 0:
                raise ValidationError(_(
                    "Approved allocation demand exceeds the available quantity for %(product)s."
                ) % {"product": availability.product_id.display_name})

    def action_propose(self):
        self._require_manager_authority()
        for allocation in self:
            if allocation.state != "draft":
                raise ValidationError(_("Only draft allocations can be proposed."))
            if allocation.distribution_id.state != "member_locked":
                raise ValidationError(_("Allocation proposal requires a member-locked distribution."))
            if not allocation.line_ids:
                raise ValidationError(_("An allocation requires at least one per-share output line."))
            allocation._write_authorized({"state": "proposed"})
        return True

    def action_approve(self):
        self._require_manager_authority()
        for allocation in self:
            if allocation.state != "proposed":
                raise ValidationError(_("Only proposed allocations can be approved."))
            allocation._validate_demand_against_availability()
            allocation._write_authorized({"state": "approved"})
        return True


class CsaHarvestAvailabilityLine(models.Model):
    _name = "csa.harvest.availability.line"
    _description = "CSA Harvest Availability Line"
    _order = "allocation_id, id"
    _check_company_auto = True

    allocation_id = fields.Many2one(
        "csa.allocation", required=True, ondelete="cascade", check_company=True, index=True
    )
    company_id = fields.Many2one(related="allocation_id.company_id", store=True, index=True)
    product_id = fields.Many2one("product.product", required=True, ondelete="restrict", check_company=True)
    quantity = fields.Float(required=True)
    product_uom_id = fields.Many2one("uom.uom", required=True, ondelete="restrict")

    @api.constrains("quantity")
    def _check_quantity(self):
        for line in self:
            if line.quantity < 0:
                raise ValidationError(_("Harvest availability cannot be negative."))

    @api.model_create_multi
    def create(self, values_list):
        self.env["csa.allocation"]._ensure_draft_dependent_create(
            values_list, _("Harvest availability")
        )
        return super().create(values_list)

    def write(self, values):
        if any(line.allocation_id.state != "draft" for line in self):
            raise ValidationError(_("Availability is locked once an allocation is proposed."))
        return super().write(values)

    def unlink(self):
        if any(line.allocation_id.state != "draft" for line in self):
            raise ValidationError(_("Availability is locked once an allocation is proposed."))
        return super().unlink()


class CsaAllocationLine(models.Model):
    _name = "csa.allocation.line"
    _description = "CSA Per-share Allocation Output"
    _order = "allocation_id, share_plan_id, id"
    _check_company_auto = True

    allocation_id = fields.Many2one(
        "csa.allocation", required=True, ondelete="cascade", check_company=True, index=True
    )
    company_id = fields.Many2one(related="allocation_id.company_id", store=True, index=True)
    availability_line_id = fields.Many2one(
        "csa.harvest.availability.line", required=True, ondelete="restrict", check_company=True
    )
    share_plan_id = fields.Many2one(
        "csa.share.plan", required=True, ondelete="restrict", check_company=True
    )
    product_id = fields.Many2one(related="availability_line_id.product_id", store=True, index=True)
    quantity = fields.Float(required=True)
    product_uom_id = fields.Many2one("uom.uom", required=True, ondelete="restrict")
    demand_quantity = fields.Float(compute="_compute_demand_quantity")

    _allocation_availability_plan_uniq = models.Constraint(
        "UNIQUE(allocation_id, availability_line_id, share_plan_id)",
        "A share plan can have only one output for an available product lot."
    )

    @api.depends("allocation_id", "share_plan_id", "quantity", "product_uom_id")
    def _compute_demand_quantity(self):
        for line in self:
            if not line.allocation_id or not line.share_plan_id or not line.product_uom_id:
                line.demand_quantity = 0.0
                continue
            line.demand_quantity = line.product_uom_id._compute_quantity(
                line.quantity * line.allocation_id._eligible_count_for_plan(line.share_plan_id),
                line.product_uom_id,
            )

    @api.constrains("quantity")
    def _check_quantity(self):
        for line in self:
            if line.quantity < 0:
                raise ValidationError(_("Per-share allocation quantity cannot be negative."))

    @api.constrains("allocation_id", "availability_line_id", "share_plan_id", "product_uom_id")
    def _check_consistency(self):
        for line in self:
            if line.availability_line_id.allocation_id != line.allocation_id:
                raise ValidationError(_("An allocation output must use availability from the same allocation."))
            if line.share_plan_id.season_id != line.allocation_id.distribution_id.season_id:
                raise ValidationError(_("An allocation output share plan must belong to the distribution season."))

    @api.model_create_multi
    def create(self, values_list):
        self.env["csa.allocation"]._ensure_draft_dependent_create(
            values_list, _("Per-share allocation outputs")
        )
        return super().create(values_list)

    def write(self, values):
        if any(line.allocation_id.state != "draft" for line in self):
            raise ValidationError(_("Per-share allocation outputs are locked once proposed."))
        return super().write(values)

    def unlink(self):
        if any(line.allocation_id.state != "draft" for line in self):
            raise ValidationError(_("Per-share allocation outputs are locked once proposed."))
        return super().unlink()
