from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import float_compare


class ProductTemplate(models.Model):
    _inherit = "product.template"

    csa_share_plan_id = fields.Many2one("csa.share.plan", string="CSA Share Plan", ondelete="restrict", check_company=True)


class CsaMembership(models.Model):
    _inherit = "csa.membership"

    _SOURCE_SALE_LINE_FIELD = "source_sale_line_id"
    _SOURCE_SALE_LINE_CONTEXT_KEY = "_csa_sale_authorized_source_assignment"

    source_sale_line_id = fields.Many2one("sale.order.line", ondelete="restrict", index=True, check_company=True)
    source_sale_order_id = fields.Many2one(related="source_sale_line_id.order_id", store=True, index=True)

    _source_sale_line_uniq = models.Constraint("UNIQUE(source_sale_line_id)", "A sale-order line can create only one CSA membership.")

    @api.model
    def _source_sale_line_assignment_is_authorized(self):
        return self.env.is_superuser() and self.env.context.get(
            self._SOURCE_SALE_LINE_CONTEXT_KEY
        ) is True

    @api.model
    def _reject_protected_context_defaults(self):
        super()._reject_protected_context_defaults()
        if (
            f"default_{self._SOURCE_SALE_LINE_FIELD}" in self.env.context
            and not self._source_sale_line_assignment_is_authorized()
        ):
            raise AccessError(_("CSA sale-line origin defaults require sale confirmation."))

    @api.model
    def _reject_generic_write_protected_fields(self, values):
        super()._reject_generic_write_protected_fields(values)
        if (
            self._SOURCE_SALE_LINE_FIELD in values
            and not self._source_sale_line_assignment_is_authorized()
        ):
            raise AccessError(_("CSA sale-line origin requires sale confirmation."))

    def write(self, values):
        if self._SOURCE_SALE_LINE_FIELD in values:
            raise AccessError(_("A CSA sale-line origin is immutable."))
        return super().write(values)

    @api.model
    def _source_membership_values_from_sale_line(self, sale_line):
        if not sale_line or len(sale_line) != 1:
            raise ValidationError(_("A single confirmed CSA sale-order line is required."))
        sale_line.ensure_one()
        plan = sale_line.product_template_id.csa_share_plan_id
        if sale_line.order_id.state != "sale" or not plan:
            raise ValidationError(_("Membership origin must be a confirmed CSA sale-order line."))
        if plan.company_id != sale_line.company_id:
            raise ValidationError(_("The CSA share plan and sale-order line must belong to the same company."))
        return {
            "partner_id": sale_line.order_id.partner_id.id,
            "share_plan_id": plan.id,
            "drop_site_id": plan.default_drop_site_id.id,
            self._SOURCE_SALE_LINE_FIELD: sale_line.id,
        }

    @api.model
    def _validate_existing_sale_line_membership(self, membership, sale_line, values):
        mismatched_fields = {
            "source": membership.source_sale_line_id != sale_line,
            "company": membership.company_id != sale_line.company_id,
            "partner": membership.partner_id.id != values["partner_id"],
            "share plan": membership.share_plan_id.id != values["share_plan_id"],
            "drop site": membership.drop_site_id.id != values["drop_site_id"],
        }
        if any(mismatched_fields.values()):
            raise ValidationError(_("The existing CSA membership does not match its sale-line origin."))

    @api.model
    def _create_from_sale_line(self, sale_line):
        values = self._source_membership_values_from_sale_line(sale_line)
        existing = self.sudo().search([
            (self._SOURCE_SALE_LINE_FIELD, "=", sale_line.id),
        ], limit=1)
        if existing:
            self._validate_existing_sale_line_membership(existing, sale_line, values)
            existing._generate_entitlements()
            return self.browse(existing.ids)
        authorized_context = {
            key: value for key, value in self.env.context.items()
            if key != f"default_{self._SOURCE_SALE_LINE_FIELD}"
        }
        membership = self.with_user(SUPERUSER_ID).with_context(
            authorized_context,
            **{self._SOURCE_SALE_LINE_CONTEXT_KEY: True},
        ).create(values)
        membership._generate_entitlements()
        return self.browse(membership.ids)


class SaleOrder(models.Model):
    _inherit = "sale.order"

    def action_confirm(self):
        result = super().action_confirm()
        membership_model = self.env["csa.membership"]
        for order in self.filtered(lambda record: record.state == "sale"):
            csa_lines = order.order_line.filtered(lambda line: line.product_template_id.csa_share_plan_id)
            for line in csa_lines:
                if float_compare(line.product_uom_qty, 1.0, precision_rounding=line.product_uom_id.rounding):
                    raise ValidationError(_("Cycle 1 requires quantity 1 for each CSA share line."))
                membership_model._create_from_sale_line(line)
        return result
