from collections import defaultdict

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError


class CsaHarvestAvailabilityLine(models.Model):
    _inherit = "csa.harvest.availability.line"

    lot_id = fields.Many2one("stock.lot", required=True, ondelete="restrict", check_company=True)

    @api.constrains("lot_id", "product_id")
    def _check_lot_product(self):
        for line in self:
            if line.lot_id.product_id != line.product_id:
                raise ValidationError(_("Harvest availability lot must match its product."))


class CsaAllocation(models.Model):
    _inherit = "csa.allocation"

    def action_generate_stock_fulfillment(self):
        self._require_manager_authority()
        for allocation in self:
            if allocation.state == "fulfilled":
                continue
            if allocation.state != "approved":
                raise ValidationError(_("Only approved allocations can generate stock fulfillment."))
            allocation._generate_stock_fulfillment()
            allocation._write_authorized({"state": "fulfilled"})
            allocation.distribution_id.action_freeze_operations()
        return True

    def _generate_stock_fulfillment(self):
        self.ensure_one()
        fulfillment_model = self.env["csa.stock.fulfillment"]
        pickings_by_site = defaultdict(lambda: self.env["stock.picking"])
        for entitlement in self._eligible_entitlements():
            fulfillment = fulfillment_model.search([("entitlement_id", "=", entitlement.id)], limit=1)
            if fulfillment:
                pickings_by_site[entitlement.effective_drop_site_id] |= fulfillment.picking_id
                continue
            picking_type = self.env["stock.picking.type"].search([
                ("company_id", "=", self.company_id.id), ("code", "=", "outgoing"),
            ], limit=1)
            if not picking_type:
                raise ValidationError(_("A native outgoing picking type is required for CSA fulfillment."))
            picking = self.env["stock.picking"].create({
                "picking_type_id": picking_type.id,
                "partner_id": entitlement.membership_id.partner_id.id,
                "location_id": picking_type.default_location_src_id.id,
                "location_dest_id": picking_type.default_location_dest_id.id,
                "scheduled_date": self.distribution_date,
                "origin": f"CSA allocation {self.id}",
            })
            for line in self.line_ids.filtered(lambda item: item.share_plan_id == entitlement.membership_id.share_plan_id):
                quantity = line.product_uom_id._compute_quantity(line.quantity, line.product_id.uom_id)
                move = self.env["stock.move"].create({
                    "picking_id": picking.id,
                    "product_id": line.product_id.id,
                    "product_uom_qty": quantity,
                    "product_uom": line.product_id.uom_id.id,
                    "location_id": picking.location_id.id,
                    "location_dest_id": picking.location_dest_id.id,
                })
                self.env["stock.move.line"].create({
                    "move_id": move.id,
                    "picking_id": picking.id,
                    "product_id": line.product_id.id,
                    "product_uom_id": line.product_id.uom_id.id,
                    "location_id": picking.location_id.id,
                    "location_dest_id": picking.location_dest_id.id,
                    "lot_id": line.availability_line_id.lot_id.id,
                    "quantity": quantity,
                })
            fulfillment_model._create_from_stock_generation({
                "allocation_id": self.id,
                "entitlement_id": entitlement.id,
                "drop_site_id": entitlement.effective_drop_site_id.id,
                "picking_id": picking.id,
            })
            pickings_by_site[entitlement.effective_drop_site_id] |= picking
        for site, pickings in pickings_by_site.items():
            batch = self.env["csa.drop.site.batch"].search([
                ("allocation_id", "=", self.id), ("drop_site_id", "=", site.id),
            ], limit=1)
            if not batch:
                native_batch = self.env["stock.picking.batch"].create({
                    "picking_type_id": pickings[:1].picking_type_id.id,
                    "picking_ids": [fields.Command.set(pickings.ids)],
                })
                self.env["csa.drop.site.batch"]._create_from_stock_generation({
                    "allocation_id": self.id, "drop_site_id": site.id,
                    "batch_id": native_batch.id,
                })
        self.env["csa.dispatch.roster.line"]._create_from_stock_generation_for_allocation(self)


class CsaStockFulfillment(models.Model):
    _name = "csa.stock.fulfillment"
    _description = "CSA Entitlement Stock Fulfillment"
    _check_company_auto = True

    allocation_id = fields.Many2one("csa.allocation", required=True, ondelete="restrict", check_company=True)
    entitlement_id = fields.Many2one("csa.entitlement", required=True, ondelete="restrict", check_company=True)
    drop_site_id = fields.Many2one("csa.drop.site", required=True, ondelete="restrict", check_company=True)
    picking_id = fields.Many2one("stock.picking", required=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="allocation_id.company_id", store=True, index=True)
    _entitlement_uniq = models.Constraint("UNIQUE(entitlement_id)", "An entitlement can have only one stock fulfillment.")

    @api.model_create_multi
    def create(self, values_list):
        raise AccessError(_("CSA stock fulfillment is generated from an approved allocation."))

    @api.model
    def _create_from_stock_generation(self, values):
        return super(CsaStockFulfillment, self).create([values])

    @api.model
    def _recallable_partners_for_lot(self, lot):
        if isinstance(lot, int):
            lot = self.env["stock.lot"].browse(lot)
        pickings = self.search([]).picking_id
        move_lines = self.env["stock.move.line"].search([("lot_id", "=", lot.id), ("picking_id", "in", pickings.ids)])
        return move_lines.picking_id.partner_id


class CsaDropSiteBatch(models.Model):
    _name = "csa.drop.site.batch"
    _description = "CSA Drop-site Batch"
    _check_company_auto = True

    allocation_id = fields.Many2one("csa.allocation", required=True, ondelete="restrict", check_company=True)
    drop_site_id = fields.Many2one("csa.drop.site", required=True, ondelete="restrict", check_company=True)
    batch_id = fields.Many2one("stock.picking.batch", required=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="allocation_id.company_id", store=True, index=True)
    _allocation_site_uniq = models.Constraint("UNIQUE(allocation_id, drop_site_id)", "A site has one batch per allocation.")

    @api.model_create_multi
    def create(self, values_list):
        raise AccessError(_("CSA drop-site batches are generated from an approved allocation."))

    @api.model
    def _create_from_stock_generation(self, values):
        return super(CsaDropSiteBatch, self).create([values])


class CsaDispatchRosterLine(models.Model):
    _name = "csa.dispatch.roster.line"
    _description = "CSA Dispatch Roster Line"
    _check_company_auto = True

    allocation_id = fields.Many2one("csa.allocation", required=True, ondelete="restrict", check_company=True, groups="csa_core.group_csa_manager")
    entitlement_id = fields.Many2one("csa.entitlement", required=True, ondelete="restrict", check_company=True, groups="csa_core.group_csa_manager")
    drop_site_id = fields.Many2one("csa.drop.site", required=True, ondelete="restrict", check_company=True)
    distribution_date = fields.Date(related="allocation_id.distribution_date", store=True)
    member_name = fields.Char(required=True)
    picking_name = fields.Char(required=True)
    company_id = fields.Many2one(related="allocation_id.company_id", store=True, index=True)
    _entitlement_uniq = models.Constraint("UNIQUE(entitlement_id)", "An entitlement has one dispatch roster line.")

    @api.model_create_multi
    def create(self, values_list):
        raise AccessError(_("Dispatch rosters are generated from stock fulfillment."))

    @api.model
    def _create_from_stock_generation_for_allocation(self, allocation):
        for fulfillment in self.env["csa.stock.fulfillment"].search([("allocation_id", "=", allocation.id)]):
            if not self.search([("entitlement_id", "=", fulfillment.entitlement_id.id)], limit=1):
                super(CsaDispatchRosterLine, self).create([{
                    "allocation_id": allocation.id,
                    "entitlement_id": fulfillment.entitlement_id.id,
                    "drop_site_id": fulfillment.drop_site_id.id,
                    "member_name": fulfillment.entitlement_id.membership_id.partner_id.name,
                    "picking_name": fulfillment.picking_id.name,
                }])
