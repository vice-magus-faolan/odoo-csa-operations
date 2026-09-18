from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from odoo.tools import float_compare


class ProductTemplate(models.Model):
    _inherit = "product.template"

    csa_share_plan_id = fields.Many2one("csa.share.plan", string="CSA Share Plan", ondelete="restrict", check_company=True)


class CsaMembership(models.Model):
    _inherit = "csa.membership"

    source_sale_line_id = fields.Many2one("sale.order.line", ondelete="restrict", index=True, check_company=True)
    source_sale_order_id = fields.Many2one(related="source_sale_line_id.order_id", store=True, index=True)

    _source_sale_line_uniq = models.Constraint("UNIQUE(source_sale_line_id)", "A sale-order line can create only one CSA membership.")

    @api.model
    def _create_from_sale_line(self, sale_line):
        existing = self.search([("source_sale_line_id", "=", sale_line.id)], limit=1)
        if existing:
            existing._generate_entitlements()
            return existing
        plan = sale_line.product_template_id.csa_share_plan_id
        if not plan:
            return self.browse()
        if plan.company_id != sale_line.company_id:
            raise ValidationError(_("The CSA share plan and sale-order line must belong to the same company."))
        membership = self.create({
            "partner_id": sale_line.order_id.partner_id.id,
            "share_plan_id": plan.id,
            "drop_site_id": plan.default_drop_site_id.id,
            "source_sale_line_id": sale_line.id,
        })
        membership._generate_entitlements()
        return membership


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
