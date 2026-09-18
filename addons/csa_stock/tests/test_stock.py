from datetime import date

from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase


class TestCsaStock(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.uom = self.env.ref("uom.product_uom_kgm")
        self.gram = self.env.ref("uom.product_uom_gram")
        self.season = self.env["csa.season"].create({"name": "Stock", "date_start": date.today(), "date_end": date.today()})
        self.site_a = self.env["csa.drop.site"].create({"name": "Site A"})
        self.site_b = self.env["csa.drop.site"].create({"name": "Site B"})
        self.plan_a = self.env["csa.share.plan"].create({"name": "Plan A", "season_id": self.season.id, "default_drop_site_id": self.site_a.id})
        self.plan_b = self.env["csa.share.plan"].create({"name": "Plan B", "season_id": self.season.id, "default_drop_site_id": self.site_b.id})
        self.distribution = self.env["csa.distribution"].create({"season_id": self.season.id, "distribution_date": date.today()})
        self.distribution.action_open()
        self.members = []
        for number, plan in enumerate((self.plan_a, self.plan_a, self.plan_b), start=1):
            partner = self.env["res.partner"].create({"name": f"Member {number}"})
            self.members.append(partner)
            membership = self.env["csa.membership"].create({"partner_id": partner.id, "share_plan_id": plan.id})
            membership._generate_entitlements()
        self.distribution.action_lock_members()
        self.carrot = self.env["product.template"].create({"name": "Carrot", "uom_id": self.uom.id}).product_variant_id
        self.tomato = self.env["product.template"].create({"name": "Tomato", "uom_id": self.uom.id}).product_variant_id
        self.carrot_lot = self.env["stock.lot"].create({"name": "Carrot Lot A", "product_id": self.carrot.id, "company_id": self.company.id})
        self.tomato_lot = self.env["stock.lot"].create({"name": "Tomato Lot B", "product_id": self.tomato.id, "company_id": self.company.id})
        manager_group = self.env.ref("csa_core.group_csa_manager")
        internal_group = self.env.ref("base.group_user")
        stock_group = self.env.ref("stock.group_stock_user")
        self.manager = self.env["res.users"].with_context(no_reset_password=True).create({"name": "Stock Manager", "login": "stock-manager", "company_id": self.company.id, "company_ids": [(6, 0, [self.company.id])], "group_ids": [(6, 0, [internal_group.id, manager_group.id, stock_group.id])]} )

    def _as_manager(self, recordset):
        return recordset.with_user(self.manager).with_context(allowed_company_ids=[self.company.id])

    def test_three_members_two_sites_stock_batches_retries_and_lot_recall(self):
        allocation = self.env["csa.allocation"].create({"distribution_id": self.distribution.id})
        carrot = self.env["csa.harvest.availability.line"].create({"allocation_id": allocation.id, "product_id": self.carrot.id, "lot_id": self.carrot_lot.id, "quantity": 5, "product_uom_id": self.uom.id})
        tomato = self.env["csa.harvest.availability.line"].create({"allocation_id": allocation.id, "product_id": self.tomato.id, "lot_id": self.tomato_lot.id, "quantity": 2, "product_uom_id": self.uom.id})
        lines = self.env["csa.allocation.line"]
        for availability, plan, quantity in ((carrot, self.plan_a, 2), (carrot, self.plan_b, 1), (tomato, self.plan_a, 1)):
            lines |= self.env["csa.allocation.line"].create({"allocation_id": allocation.id, "availability_line_id": availability.id, "share_plan_id": plan.id, "quantity": quantity, "product_uom_id": self.uom.id})
        self._as_manager(allocation).action_propose()
        self._as_manager(allocation).action_approve()
        self._as_manager(allocation).action_generate_stock_fulfillment()
        self._as_manager(allocation).action_generate_stock_fulfillment()

        fulfillments = self.env["csa.stock.fulfillment"].search([("allocation_id", "=", allocation.id)])
        self.assertEqual(len(fulfillments), 3)
        self.assertEqual(len(self.env["csa.drop.site.batch"].search([("allocation_id", "=", allocation.id)])), 2)
        demand = {self.carrot: 0.0, self.tomato: 0.0}
        for move in fulfillments.picking_id.move_ids:
            demand[move.product_id] += move.product_uom_qty
        self.assertEqual(demand, {self.carrot: 5.0, self.tomato: 2.0})
        self.assertEqual(set(fulfillments._recallable_partners_for_lot(self.carrot_lot)), set(self.members))
        self.assertEqual(set(fulfillments._recallable_partners_for_lot(self.tomato_lot)), set(self.members[:2]))
        self.assertEqual(len(self.env["csa.dispatch.roster.line"].search([("allocation_id", "=", allocation.id)])), 3)

    def test_approval_and_stock_moves_convert_grams_to_product_uom(self):
        allocation = self.env["csa.allocation"].create({"distribution_id": self.distribution.id})
        carrot = self.env["csa.harvest.availability.line"].create({
            "allocation_id": allocation.id, "product_id": self.carrot.id,
            "lot_id": self.carrot_lot.id, "quantity": 1, "product_uom_id": self.uom.id,
        })
        self.env["csa.allocation.line"].create({
            "allocation_id": allocation.id, "availability_line_id": carrot.id,
            "share_plan_id": self.plan_a.id, "quantity": 500, "product_uom_id": self.gram.id,
        })

        self._as_manager(allocation).action_propose()
        self._as_manager(allocation).action_approve()
        self._as_manager(allocation).action_generate_stock_fulfillment()

        carrot_moves = self.env["stock.move"].search([
            ("picking_id", "in", self.env["csa.stock.fulfillment"].search([
                ("allocation_id", "=", allocation.id),
            ]).picking_id.ids),
            ("product_id", "=", self.carrot.id),
        ])
        self.assertEqual(len(carrot_moves), 2)
        self.assertTrue(all(move.product_uom == self.uom for move in carrot_moves))
        self.assertEqual(sum(carrot_moves.mapped("product_uom_qty")), 1.0)
        self.assertTrue(all(move.product_uom_qty == 0.5 for move in carrot_moves))

    def test_company_record_rules_hide_other_fulfillment_batch_and_roster(self):
        other_company = self.env["res.company"].create({"name": "Other Farm"})
        other_warehouse = self.env["stock.warehouse"].create({
            "name": "Other Warehouse", "code": "OTHER", "company_id": other_company.id,
        })
        other_site = self.env["csa.drop.site"].create({
            "name": "Other Site", "company_id": other_company.id,
        })
        other_season = self.env["csa.season"].create({
            "name": "Other Season", "company_id": other_company.id,
            "date_start": date.today(), "date_end": date.today(),
        })
        other_plan = self.env["csa.share.plan"].create({
            "name": "Other Plan", "season_id": other_season.id,
            "default_drop_site_id": other_site.id,
        })
        other_distribution = self.env["csa.distribution"].create({
            "season_id": other_season.id, "distribution_date": date.today(),
        })
        other_distribution.action_open()
        other_partner = self.env["res.partner"].create({"name": "Other Member"})
        other_membership = self.env["csa.membership"].create({
            "partner_id": other_partner.id, "share_plan_id": other_plan.id,
        })
        other_membership._generate_entitlements()
        other_distribution.action_lock_members()
        other_allocation = self.env["csa.allocation"].create({
            "distribution_id": other_distribution.id,
        })
        other_entitlement = self.env["csa.entitlement"].search([
            ("membership_id", "=", other_membership.id),
            ("distribution_id", "=", other_distribution.id),
        ])
        other_picking = self.env["stock.picking"].create({
            "picking_type_id": other_warehouse.out_type_id.id,
            "partner_id": other_partner.id,
            "location_id": other_warehouse.lot_stock_id.id,
            "location_dest_id": other_warehouse.wh_output_stock_loc_id.id,
        })
        other_fulfillment = self.env["csa.stock.fulfillment"]._create_from_stock_generation({
            "allocation_id": other_allocation.id, "entitlement_id": other_entitlement.id,
            "drop_site_id": other_site.id, "picking_id": other_picking.id,
        })
        other_batch = self.env["stock.picking.batch"].with_company(other_company).create({
            "picking_type_id": other_warehouse.out_type_id.id,
        })
        other_drop_site_batch = self.env["csa.drop.site.batch"]._create_from_stock_generation({
            "allocation_id": other_allocation.id,
            "drop_site_id": other_site.id, "batch_id": other_batch.id,
        })
        self.env["csa.dispatch.roster.line"]._create_from_stock_generation_for_allocation(other_allocation)

        records = {
            "csa.stock.fulfillment": other_fulfillment,
            "csa.drop.site.batch": other_drop_site_batch,
            "csa.dispatch.roster.line": self.env["csa.dispatch.roster.line"].search([
                ("entitlement_id", "=", other_entitlement.id),
            ]),
        }
        for model_name, record in records.items():
            restricted_model = self._as_manager(self.env[model_name])
            self.assertFalse(restricted_model.search([("id", "=", record.id)]))
            with self.assertRaises(AccessError):
                restricted_model.browse(record.id).read(["id"])
